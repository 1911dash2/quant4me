"""
大宗/化工品行情同步与景气雷达服务 / Commodity sync and cycle radar service.

负责大宗商品数据同步、CSV 导入、价差/雷达指标计算及股票联动查询 /
Orchestrates commodity sync, CSV import, spread/radar computation, and stock linkage queries.
"""

from __future__ import annotations

import asyncio
import datetime as dt
from pathlib import Path
from typing import Any

import polars as pl

from quant4me.core.models import (
    CommodityMeta,
    CommoditySyncStatus,
    KlinePeriod,
    normalize_commodity_symbol,
    normalize_symbol,
)
from quant4me.core.resample import resample_commodity_bars_df
from quant4me.factors.commodity import (
    compute_commodity_radar,
    compute_spread_series,
)
from quant4me.providers.commodity_base import CommodityProvider
from quant4me.providers.commodity_csv import CsvCommodityImporter
from quant4me.providers.commodity_eastmoney import EastmoneyCommodityProvider
from quant4me.providers.commodity_seed import SeedCommodityProvider
from quant4me.providers.commodity_sunsirs import SunsirsCommodityProvider
from quant4me.storage.repository import MarketRepository


def _percentile_val(sorted_vals: list[float], q: float) -> float | None:
    """计算已排序数值列表的分位数 / Compute the quantile value from a sorted list of floats."""
    if not sorted_vals:
        return None
    if len(sorted_vals) == 1:
        return round(sorted_vals[0], 2)
    pos = (len(sorted_vals) - 1) * q
    lo = int(pos)
    hi = min(lo + 1, len(sorted_vals) - 1)
    frac = pos - lo
    return round(sorted_vals[lo] * (1.0 - frac) + sorted_vals[hi] * frac, 2)


class CommodityService:
    """协调大宗商品同步、CSV 导入、价差与雷达计算及股票联动查询 / Orchestrates commodity sync, CSV import, spread/radar computation, and stock linkage queries."""

    def __init__(
        self,
        repo: MarketRepository,
        providers: list[CommodityProvider] | None = None,
        seed_provider: CommodityProvider | None = None,
        concurrency: int = 6,
    ) -> None:
        """初始化商品服务实例与数据源 / Initialize commodity service with repository and providers."""
        self.repo = repo
        self.providers: list[CommodityProvider] = (
            providers
            if providers is not None
            else [EastmoneyCommodityProvider(), SunsirsCommodityProvider()]
        )
        self._seed_provider = seed_provider
        self.concurrency = max(1, concurrency)
        self.status = CommoditySyncStatus()
        self._task: asyncio.Task | None = None

    def get_sync_status(self) -> CommoditySyncStatus:
        """获取当前商品同步任务状态副本 / Return a copy of the current commodity sync status."""
        return self.status.model_copy()

    def _load_meta_objects(self, symbols: list[str] | None = None) -> list[CommodityMeta]:
        """加载商品元数据对象列表并支持按代码过滤 / Load commodity metadata objects optionally filtered by symbols."""
        self.repo.ensure_commodity_baseline()
        df = self.repo.load_commodities()
        if df.is_empty():
            return []
        if symbols:
            norm_set = {normalize_commodity_symbol(s) for s in symbols}
            df = df.filter(pl.col("symbol").is_in(list(norm_set)))
        return [
            CommodityMeta(
                symbol=r["symbol"],
                code=r["code"] or "",
                name=r["name"] or r["symbol"],
                category=r["category"] or "化工",
                asset_type=r["asset_type"] or "spot",
                unit=r["unit"] or "元/吨",
                freq=r["freq"] or "D",
                em_code=r["em_code"] or "",
                sina_fut=r["sina_fut"] or "",
                sunsirs_code=r["sunsirs_code"] or "",
            )
            for r in df.iter_rows(named=True)
        ]

    async def load_seed_commodities(self, years: int = 3) -> CommoditySyncStatus:
        """生成并加载内置大宗/化工品演示行情数据 / Generate and load built-in seed commodity bar series."""
        seed = self._seed_provider or SeedCommodityProvider()
        end_date = getattr(seed, "end_date", dt.date.today())
        start_date = end_date - dt.timedelta(days=365 * years + 15)

        metas = self._load_meta_objects()
        self.status = CommoditySyncStatus(
            running=True,
            mode="seed",
            completed=0,
            total=len(metas),
            message="正在生成内置化工/大宗商品演示序列...",
        )
        frames: list[pl.DataFrame] = []
        for idx, meta in enumerate(metas, start=1):
            df = await seed.fetch_commodity_bars(meta, start_date, end_date)
            if not df.is_empty():
                frames.append(df)
            self.status.completed = idx
            self.status.current_symbol = meta.symbol

        inserted = 0
        if frames:
            merged = pl.concat(frames, how="vertical_relaxed")
            inserted = self.repo.upsert_commodity_bars(merged, source="seed")

        self.status = CommoditySyncStatus(
            running=False,
            mode="seed",
            completed=len(metas),
            total=len(metas),
            current_symbol="",
            message=f"商品演示数据加载完成：{len(metas)} 个品种，共 {inserted} 条行情记录。",
        )
        return self.get_sync_status()

    async def sync_commodities(
        self,
        symbols: list[str] | None = None,
        years: float = 3.0,
        start_date: str | None = None,
        end_date: str | None = None,
    ) -> CommoditySyncStatus:
        """从在线数据源同步指定或全部大宗商品历史行情 / Sync historical commodity bars for specified or all symbols from online providers."""
        end_dt = dt.date.fromisoformat(end_date) if end_date else dt.date.today()
        start_dt = (
            dt.date.fromisoformat(start_date)
            if start_date
            else end_dt - dt.timedelta(days=max(30, round(365 * years)))
        )
        if start_dt > end_dt:
            raise ValueError("起始日不能晚于截止日")

        # 同步真实行情前清除合成演示数据 / Purge synthetic seed commodity data before syncing real quotes
        self.repo.clean_invalid_and_seed_data(purge_seed=True, purge_truncated_max_bars=0)
        metas = self._load_meta_objects(symbols=symbols)
        if not metas:
            self.status = CommoditySyncStatus(
                running=False,
                mode="symbols" if symbols else "all",
                completed=0,
                total=0,
                message="未找到可同步的商品配置。",
            )
            return self.get_sync_status()

        self.status = CommoditySyncStatus(
            running=True,
            mode="symbols" if symbols else "all",
            completed=0,
            total=len(metas),
            message=f"正在同步 {len(metas)} 个大宗/化工品行情 ({start_dt} ~ {end_dt})...",
        )

        sem = asyncio.Semaphore(self.concurrency)
        errors: list[str] = []
        frames: list[pl.DataFrame] = []

        async def _sync_one(meta: CommodityMeta) -> None:
            """并发拉取单个商品品种的行情序列 / Concurrently fetch bar series for a single commodity symbol."""
            async with sem:
                self.status.current_symbol = meta.symbol
                fetched = False
                for prov in self.providers:
                    try:
                        df = await prov.fetch_commodity_bars(meta, start_dt, end_dt)
                        if not df.is_empty():
                            frames.append(df)
                            fetched = True
                            break
                    except Exception as exc:
                        errors.append(f"{meta.symbol} ({prov.name}): {type(exc).__name__}: {exc}")
                if not fetched and not (meta.em_code or meta.sina_fut or meta.sunsirs_code):
                    errors.append(f"{meta.symbol}: 无在线数据源编码，请通过 CSV 导入")
                self.status.completed += 1

        await asyncio.gather(*(_sync_one(m) for m in metas))

        inserted = 0
        if frames:
            merged = pl.concat(frames, how="vertical_relaxed")
            inserted = self.repo.upsert_commodity_bars(merged)

        self.status = CommoditySyncStatus(
            running=False,
            mode="symbols" if symbols else "all",
            completed=len(metas),
            total=len(metas),
            current_symbol="",
            message=(
                f"商品同步完成：处理 {len(metas)} 个品种，写入 {inserted} 条记录"
                + (f"（{len(errors)} 条提示）" if errors else "。")
            ),
            errors=errors[:20],
        )
        return self.get_sync_status()

    async def start_sync_task(
        self,
        mode: str = "all",
        symbols: list[str] | None = None,
        years: float = 3.0,
        start_date: str | None = None,
        end_date: str | None = None,
    ) -> CommoditySyncStatus:
        """启动后台异步商品行情同步任务 / Start a background asynchronous commodity sync task."""
        if self._task is not None and not self._task.done():
            raise RuntimeError("已有商品数据同步任务正在运行")

        async def _runner() -> None:
            """后台同步任务执行协程 / Background sync task runner coroutine."""
            try:
                if mode == "seed":
                    await self.load_seed_commodities(years=max(1, int(round(years))))
                else:
                    await self.sync_commodities(
                        symbols=symbols or None,
                        years=years,
                        start_date=start_date,
                        end_date=end_date,
                    )
            except Exception as exc:
                self.status.running = False
                self.status.message = f"商品同步失败: {exc}"
                self.status.errors.append(str(exc))

        self._task = asyncio.create_task(_runner())
        await asyncio.sleep(0)
        return self.get_sync_status()

    def import_csv_bytes(
        self,
        raw_bytes: bytes,
        filename: str = "import.csv",
        default_symbol: str | None = None,
        encoding: str | None = None,
    ) -> dict[str, Any]:
        """解析并导入 CSV 字节流中的商品行情数据 / Parse and import commodity bars from raw CSV bytes."""
        self.repo.ensure_commodity_baseline()
        meta_df = self.repo.load_commodities()
        bars_df, new_meta_rows = CsvCommodityImporter.parse_csv_bytes(
            raw_bytes=raw_bytes,
            meta_df=meta_df,
            default_symbol=default_symbol,
            encoding=encoding,
            source=f"csv:{filename}",
        )
        if new_meta_rows:
            self.repo.upsert_commodities(pl.DataFrame(new_meta_rows))
        if bars_df.is_empty():
            raise ValueError("CSV 中未解析到有效的商品价格记录（需含日期列与价格列）")

        inserted = self.repo.upsert_commodity_bars(bars_df, source=f"csv:{filename}")
        imported_symbols = sorted(bars_df["symbol"].unique().to_list())
        return {
            "imported_rows": int(inserted),
            "symbols": imported_symbols,
            "new_commodities": len(new_meta_rows),
            "filename": filename,
        }

    def import_csv_file(
        self,
        file_path: str | Path,
        default_symbol: str | None = None,
        encoding: str | None = None,
    ) -> dict[str, Any]:
        """从本地 CSV 文件路径读取并导入商品行情 / Read and import commodity bars from a local CSV file path."""
        path = Path(file_path)
        if not path.exists():
            raise FileNotFoundError(f"CSV 文件不存在: {path}")
        return self.import_csv_bytes(
            raw_bytes=path.read_bytes(),
            filename=path.name,
            default_symbol=default_symbol,
            encoding=encoding,
        )

    def get_overview(
        self,
        category: str | None = None,
        signal_tag: str | None = None,
        search: str | None = None,
    ) -> dict[str, Any]:
        """获取大宗商品景气雷达总览并支持分类、信号和关键词筛选 / Get commodity cycle radar overview with category, signal, and keyword filters."""
        self.repo.ensure_commodity_baseline()
        meta_df = self.repo.load_commodities()
        bars_df = self.repo.load_commodity_bars()
        recipes = self.repo.list_spread_recipes()
        links = self.repo.list_commodity_stock_links()

        items = compute_commodity_radar(
            bars_df=bars_df,
            meta_df=meta_df,
            recipes=recipes,
            links=links,
        )
        categories = sorted({it["category"] for it in items if it.get("category")})
        available_signals = sorted({sig for it in items for sig in it.get("signals", [])})

        filtered = items
        if category and category != "全部":
            filtered = [it for it in filtered if it["category"] == category]
        if signal_tag and signal_tag != "全部":
            filtered = [it for it in filtered if signal_tag in (it.get("signals") or [])]
        if search and search.strip():
            kw = search.strip().lower()
            filtered = [
                it
                for it in filtered
                if kw in it["symbol"].lower()
                or kw in it["name"].lower()
                or kw in it["code"].lower()
                or kw in it["category"].lower()
            ]

        summary = self.repo.get_commodity_storage_summary()
        summary["spread_count"] = len(recipes)
        summary["mapping_count"] = len(links)
        return {
            "summary": summary,
            "categories": categories,
            "available_signals": available_signals,
            "items": filtered,
        }

    def get_commodity_series(
        self,
        symbol: str,
        start_date: str | None = None,
        end_date: str | None = None,
        limit: int = 1500,
        period: KlinePeriod = "day",
    ) -> dict[str, Any]:
        """查询单个商品或价差组合的历史序列、分位数及联动股票 / Query historical bar series, percentiles, and linked stocks for a commodity or spread."""
        self.repo.ensure_commodity_baseline()
        norm = normalize_commodity_symbol(symbol)
        recipes = self.repo.list_spread_recipes()
        recipe_map = {r.symbol: r for r in recipes}
        meta_df = self.repo.load_commodities()
        meta_lookup = (
            {r["symbol"]: r for r in meta_df.iter_rows(named=True)}
            if not meta_df.is_empty()
            else {}
        )

        if norm in recipe_map:
            rec = recipe_map[norm]
            leg_syms = [l.symbol for l in rec.legs]
            raw_df = self.repo.load_commodity_bars(symbols=leg_syms)
            series_df = compute_spread_series(raw_df, rec)
            meta_info: dict[str, Any] = {
                "symbol": rec.symbol,
                "code": rec.symbol.split(".")[1] if "." in rec.symbol else rec.symbol,
                "name": rec.name,
                "category": rec.category,
                "asset_type": "spread",
                "unit": rec.unit,
                "description": rec.description,
                "legs": [l.model_dump() for l in rec.legs],
                "constant_offset": rec.constant_offset,
                "max_stale_days": rec.max_stale_days,
            }
            links = []
            for leg in rec.legs:
                links.extend(self.repo.list_commodity_stock_links(commodity_symbol=leg.symbol))
        else:
            series_df = self.repo.load_commodity_bars(symbols=[norm])
            m = meta_lookup.get(norm, {})
            meta_info = {
                "symbol": norm,
                "code": m.get("code") or (norm.split(".")[1] if "." in norm else norm),
                "name": m.get("name") or norm,
                "category": m.get("category") or "化工",
                "asset_type": m.get("asset_type") or "spot",
                "unit": m.get("unit") or "元/吨",
                "description": "",
            }
            links = self.repo.list_commodity_stock_links(commodity_symbol=norm)

        # 按最高权重保留顺序去重联动股票 / Deduplicate linked stocks preserving highest weight
        seen_stocks: dict[str, dict[str, Any]] = {}
        for ln in links:
            if ln.stock_symbol not in seen_stocks:
                seen_stocks[ln.stock_symbol] = ln.model_dump()

        if series_df.is_empty():
            return {
                "commodity": meta_info,
                "period": period,
                "percentiles": {"p20": None, "p50": None, "p80": None},
                "bars": [],
                "linked_stocks": list(seen_stocks.values()),
            }

        if period != "day":
            series_df = resample_commodity_bars_df(series_df, period=period)

        sorted_all = sorted(float(p) for p in series_df["price"].to_list())
        percentiles = {
            "p20": _percentile_val(sorted_all, 0.20),
            "p50": _percentile_val(sorted_all, 0.50),
            "p80": _percentile_val(sorted_all, 0.80),
        }

        scoped = series_df.sort("trade_date")
        if start_date:
            scoped = scoped.filter(pl.col("trade_date") >= pl.lit(dt.date.fromisoformat(start_date)))
        if end_date:
            scoped = scoped.filter(pl.col("trade_date") <= pl.lit(dt.date.fromisoformat(end_date)))
        if limit > 0 and scoped.height > limit:
            scoped = scoped.tail(limit)

        bars = [
            {
                "trade_date": r["trade_date"].isoformat(),
                "price": round(float(r["price"]), 2),
                "open": round(float(r["open"]), 2) if r.get("open") is not None else None,
                "high": round(float(r["high"]), 2) if r.get("high") is not None else None,
                "low": round(float(r["low"]), 2) if r.get("low") is not None else None,
                "ref_futures_price": (
                    round(float(r["ref_futures_price"]), 2)
                    if r.get("ref_futures_price") is not None
                    else None
                ),
                "basis": round(float(r["basis"]), 2) if r.get("basis") is not None else None,
                "basis_rate": (
                    round(float(r["basis_rate"]), 2)
                    if r.get("basis_rate") is not None
                    else None
                ),
                "pct_chg": round(float(r["pct_chg"]), 2) if r.get("pct_chg") is not None else 0.0,
                "source": r.get("source") or "",
            }
            for r in scoped.iter_rows(named=True)
        ]
        return {
            "commodity": meta_info,
            "period": period,
            "percentiles": percentiles,
            "bars": bars,
            "linked_stocks": list(seen_stocks.values()),
        }

    def get_stock_linked_commodities(
        self,
        stock_symbol: str,
        limit: int = 90,
    ) -> dict[str, Any]:
        """查询指定个股关联的大宗商品景气指标与近期价格序列 / Query linked commodities, cycle radar metrics, and recent price series for a stock."""
        self.repo.ensure_commodity_baseline()
        norm_stock = normalize_symbol(stock_symbol)
        links = self.repo.list_commodity_stock_links(stock_symbol=norm_stock)
        if not links:
            return {"stock_symbol": norm_stock, "commodities": []}

        meta_df = self.repo.load_commodities()
        comm_syms = [ln.commodity_symbol for ln in links]
        bars_df = self.repo.load_commodity_bars(symbols=comm_syms)
        radar_items = compute_commodity_radar(
            bars_df=bars_df,
            meta_df=meta_df.filter(pl.col("symbol").is_in(comm_syms)) if not meta_df.is_empty() else meta_df,
            recipes=[],
            links=links,
        )
        radar_map = {it["symbol"]: it for it in radar_items}

        out: list[dict[str, Any]] = []
        for ln in links:
            rad = radar_map.get(ln.commodity_symbol, {})
            sub_df = (
                bars_df.filter(pl.col("symbol") == ln.commodity_symbol)
                .sort("trade_date")
                .tail(limit)
                if not bars_df.is_empty()
                else pl.DataFrame()
            )
            series = [
                {
                    "trade_date": r["trade_date"].isoformat(),
                    "price": round(float(r["price"]), 2),
                    "pct_chg": round(float(r["pct_chg"]), 2) if r.get("pct_chg") is not None else 0.0,
                }
                for r in sub_df.iter_rows(named=True)
            ]
            out.append(
                {
                    "commodity_symbol": ln.commodity_symbol,
                    "name": rad.get("name") or ln.commodity_symbol,
                    "category": rad.get("category") or "化工",
                    "unit": rad.get("unit") or "元/吨",
                    "role": ln.role,
                    "direction": ln.direction,
                    "weight": ln.weight,
                    "note": ln.note,
                    "latest_date": rad.get("latest_date"),
                    "latest_price": rad.get("latest_price"),
                    "pct_5d": rad.get("pct_5d"),
                    "pct_20d": rad.get("pct_20d"),
                    "pctile_1y": rad.get("pctile_1y"),
                    "pctile_3y": rad.get("pctile_3y"),
                    "signals": rad.get("signals") or [],
                    "series": series,
                }
            )
        return {"stock_symbol": norm_stock, "commodities": out}
