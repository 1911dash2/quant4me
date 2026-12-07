"""
大宗商品与化工品领域存储 Mixin 模块 / Commodity and chemical domain storage mixin module.

提供商品元数据、现货/期货日线序列、同步水位线、股商联动映射及加工费价差配方的持久化和基线初始化 /
Provides persistence and baseline seeding for commodity metadata, daily price series, sync states, stock linkages, and spread recipes.
"""

from __future__ import annotations

import datetime as dt
import json
import threading
from pathlib import Path
from typing import TYPE_CHECKING, Any

import duckdb
import polars as pl
import yaml

from quant4me.core.models import (
    CommodityStockLink,
    SpreadLeg,
    SpreadRecipe,
    normalize_commodity_symbol,
    normalize_symbol,
)
from quant4me.storage.schemas import COMMODITIES_SCHEMA, COMMODITY_BARS_SCHEMA


class CommodityStorageMixin:
    """大宗商品与化工品数据仓库 Mixin / Storage mixin for commodities, spread recipes, and stock linkages."""

    if TYPE_CHECKING:
        # 静态类型检查占位声明，运行期由 StorageBase 提供 / Static type stubs provided by StorageBase at runtime
        _lock: threading.RLock
        data_dir: Path
        commodities_path: Path
        commodity_bars_path: Path
        duckdb_path: Path

        @staticmethod
        def _atomic_write_parquet(df: pl.DataFrame, target: Path) -> None: ...

    def _resolve_commodity_config_path(self, config_path: Path | None = None) -> Path | None:
        """定位内置商品与价差配方 YAML 配置文件路径 / Resolve path to the commodities.yaml configuration file."""
        if config_path is not None:
            return config_path if config_path.exists() else None
        local_cfg = self.data_dir.parent / "configs" / "commodities.yaml"
        if local_cfg.exists():
            return local_cfg
        repo_cfg = Path(__file__).resolve().parent.parent.parent.parent / "configs" / "commodities.yaml"
        return repo_cfg if repo_cfg.exists() else None

    @staticmethod
    def _cast_commodities_df(df: pl.DataFrame) -> pl.DataFrame:
        """将大宗商品元数据表规范化为 COMMODITIES_SCHEMA / Cast commodity metadata DataFrame to COMMODITIES_SCHEMA."""
        if df.is_empty():
            return pl.DataFrame(schema=COMMODITIES_SCHEMA)
        now_iso = dt.datetime.now().isoformat(timespec="seconds")
        exprs: list[pl.Expr] = []
        for col, dtype in COMMODITIES_SCHEMA.items():
            if col in df.columns:
                exprs.append(pl.col(col).cast(dtype))
            elif col == "updated_at":
                exprs.append(pl.lit(now_iso).cast(dtype).alias(col))
            elif col == "category":
                exprs.append(pl.lit("化工").cast(dtype).alias(col))
            elif col == "asset_type":
                exprs.append(pl.lit("spot").cast(dtype).alias(col))
            elif col == "unit":
                exprs.append(pl.lit("元/吨").cast(dtype).alias(col))
            elif col == "freq":
                exprs.append(pl.lit("D").cast(dtype).alias(col))
            else:
                exprs.append(pl.lit("").cast(dtype).alias(col))
        return df.select(exprs)

    @staticmethod
    def _cast_commodity_bars_df(df: pl.DataFrame) -> pl.DataFrame:
        """将大宗商品行情表规范化为 COMMODITY_BARS_SCHEMA 并自动推导基差 / Cast commodity bars DataFrame to COMMODITY_BARS_SCHEMA and auto-derive basis."""
        if df.is_empty():
            return pl.DataFrame(schema=COMMODITY_BARS_SCHEMA)
        exprs: list[pl.Expr] = []
        for col, dtype in COMMODITY_BARS_SCHEMA.items():
            if col in df.columns:
                if col == "trade_date" and df.schema[col] != pl.Date:
                    exprs.append(
                        pl.col(col)
                        .cast(pl.Utf8)
                        .str.slice(0, 10)
                        .str.replace_all("/", "-")
                        .str.to_date("%Y-%m-%d", strict=False)
                        .alias(col)
                    )
                else:
                    exprs.append(pl.col(col).cast(dtype))
            elif col == "source":
                exprs.append(pl.lit("unknown").cast(dtype).alias(col))
            else:
                exprs.append(pl.lit(None).cast(dtype).alias(col))

        casted = df.select(exprs).filter(
            pl.col("trade_date").is_not_null()
            & pl.col("price").is_not_null()
            & pl.col("price").is_finite()
        )
        if casted.is_empty():
            return casted
        # 当存在参考期货价时自动推导基差与基差率 / Auto-derive basis & basis_rate when ref_futures_price is present
        casted = casted.with_columns(
            pl.when(
                pl.col("basis").is_null()
                & pl.col("ref_futures_price").is_not_null()
                & (pl.col("ref_futures_price") > 0)
            )
            .then((pl.col("price") - pl.col("ref_futures_price")).round(2))
            .otherwise(pl.col("basis"))
            .alias("basis")
        ).with_columns(
            pl.when(
                pl.col("basis_rate").is_null()
                & pl.col("basis").is_not_null()
                & (pl.col("price").abs() > 1e-9)
            )
            .then((pl.col("basis") / pl.col("price") * 100.0).round(2))
            .otherwise(pl.col("basis_rate"))
            .alias("basis_rate")
        )
        return casted

    def _rebuild_commodity_sync_state(
        self,
        df: pl.DataFrame,
        source_map: dict[str, str] | None = None,
    ) -> None:
        """根据商品行情 DataFrame 全量重建 DuckDB commodity_sync_state 表 / Rebuild DuckDB commodity_sync_state table from the commodity bars DataFrame."""
        with self._lock:
            with duckdb.connect(str(self.duckdb_path)) as con:
                con.execute("DELETE FROM commodity_sync_state")
                if df.is_empty():
                    return
                stats = (
                    df.group_by("symbol")
                    .agg(
                        pl.col("trade_date").min().alias("min_date"),
                        pl.col("trade_date").max().alias("max_date"),
                        pl.len().cast(pl.Int32).alias("bar_count"),
                        pl.col("source").last().alias("last_source"),
                    )
                )
                now_iso = dt.datetime.now().isoformat(timespec="seconds")
                src_lookup = source_map or {}
                rows = [
                    (
                        r["symbol"],
                        r["min_date"],
                        r["max_date"],
                        int(r["bar_count"]),
                        src_lookup.get(r["symbol"], r["last_source"] or "local"),
                        now_iso,
                    )
                    for r in stats.iter_rows(named=True)
                ]
                con.executemany(
                    """
                    INSERT INTO commodity_sync_state
                    (symbol, min_date, max_date, bar_count, source, updated_at)
                    VALUES (?, ?, ?, ?, ?, ?)
                    """,
                    rows,
                )

    def ensure_commodity_baseline(self, config_path: Path | None = None) -> None:
        """从 YAML 种子化内置大宗商品目录、价差配方与股票映射，不覆盖用户自定义修改 / Seed builtin commodity catalog, spread recipes, and stock mappings from YAML without overwriting custom edits."""
        cfg_file = self._resolve_commodity_config_path(config_path)
        if cfg_file is None:
            return
        with cfg_file.open("r", encoding="utf-8") as f:
            raw = yaml.safe_load(f) or {}

        now_iso = dt.datetime.now().isoformat(timespec="seconds")
        with self._lock:
            # 1. 商品元数据：仅插入尚不存在的品种 / 1. Commodities metadata: insert only missing symbols
            comm_items = raw.get("commodities") or []
            if comm_items:
                existing_df = self.load_commodities()
                existing_syms = set(existing_df["symbol"].to_list()) if not existing_df.is_empty() else set()
                new_rows = []
                for item in comm_items:
                    sym = normalize_commodity_symbol(item["symbol"])
                    if sym not in existing_syms:
                        new_rows.append(
                            {
                                "symbol": sym,
                                "code": item.get("code") or sym.split(".")[1],
                                "name": item.get("name") or sym,
                                "category": item.get("category") or "化工",
                                "asset_type": item.get("asset_type") or "spot",
                                "unit": item.get("unit") or "元/吨",
                                "freq": item.get("freq") or "D",
                                "em_code": item.get("em_code") or "",
                                "sina_fut": item.get("sina_fut") or "",
                                "sunsirs_code": item.get("sunsirs_code") or "",
                                "updated_at": now_iso,
                            }
                        )
                if new_rows:
                    self.upsert_commodities(pl.DataFrame(new_rows))

            # 2. DuckDB 价差配方与股商映射：仅插入缺失项 / 2. Spread recipes & stock mappings in DuckDB: insert if missing
            recipes = raw.get("spread_recipes") or []
            mappings = raw.get("stock_mappings") or []
            with duckdb.connect(str(self.duckdb_path)) as con:
                existing_recipes = {
                    r[0] for r in con.execute("SELECT symbol FROM commodity_spread_recipes").fetchall()
                }
                for rec in recipes:
                    sym = normalize_commodity_symbol(rec["symbol"], default_kind="SPREAD")
                    if sym in existing_recipes:
                        continue
                    con.execute(
                        """
                        INSERT INTO commodity_spread_recipes
                        (symbol, name, category, unit, legs_json, constant_offset, max_stale_days, description, is_builtin, updated_at)
                        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        [
                            sym,
                            rec.get("name") or sym,
                            rec.get("category") or "化工价差",
                            rec.get("unit") or "元/吨",
                            json.dumps(rec.get("legs") or [], ensure_ascii=False),
                            float(rec.get("constant_offset") or 0.0),
                            int(rec.get("max_stale_days") or 10),
                            rec.get("description") or "",
                            True,
                            now_iso,
                        ],
                    )

                existing_links = {
                    (r[0], r[1])
                    for r in con.execute(
                        "SELECT commodity_symbol, stock_symbol FROM commodity_stock_map"
                    ).fetchall()
                }
                for m in mappings:
                    csym = normalize_commodity_symbol(m["commodity_symbol"])
                    ssym = normalize_symbol(m["stock_symbol"])
                    if (csym, ssym) in existing_links:
                        continue
                    con.execute(
                        """
                        INSERT INTO commodity_stock_map
                        (commodity_symbol, stock_symbol, stock_name, role, direction, weight, note, is_builtin, updated_at)
                        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        [
                            csym,
                            ssym,
                            m.get("stock_name") or "",
                            m.get("role") or "product",
                            m.get("direction") or "positive",
                            float(m.get("weight") if m.get("weight") is not None else 1.0),
                            m.get("note") or "",
                            True,
                            now_iso,
                        ],
                    )

    def upsert_commodities(self, df: pl.DataFrame) -> int:
        """合并写入大宗商品元数据表 / Upsert commodity metadata into Parquet."""
        if df.is_empty():
            return 0
        incoming = self._cast_commodities_df(df)
        with self._lock:
            if self.commodities_path.exists():
                existing = pl.read_parquet(self.commodities_path)
                merged = pl.concat([existing, incoming], how="vertical")
            else:
                merged = incoming
            merged = merged.unique(subset=["symbol"], keep="last").sort("symbol")
            self._atomic_write_parquet(merged, self.commodities_path)
            return merged.height

    def load_commodities(self) -> pl.DataFrame:
        """读取全量大宗商品元数据表 / Load the commodity metadata DataFrame."""
        with self._lock:
            if not self.commodities_path.exists():
                return pl.DataFrame(schema=COMMODITIES_SCHEMA)
            return pl.read_parquet(self.commodities_path)

    def upsert_commodity_bars(
        self,
        df: pl.DataFrame,
        source: str | dict[str, str] = "unknown",
    ) -> int:
        """合并写入大宗商品日线序列并更新 DuckDB commodity_sync_state / Upsert commodity daily bars into Parquet and update DuckDB commodity_sync_state."""
        if df.is_empty():
            return 0
        if "source" not in df.columns and isinstance(source, str):
            df = df.with_columns(pl.lit(source).alias("source"))
        incoming = self._cast_commodity_bars_df(df)
        if incoming.is_empty():
            return 0
        if isinstance(source, dict):
            incoming = incoming.with_columns(
                pl.col("symbol")
                .replace_strict(source, default="unknown")
                .alias("source")
            )
        elif source != "unknown":
            incoming = incoming.with_columns(
                pl.when(pl.col("source").is_null() | (pl.col("source") == "unknown"))
                .then(pl.lit(source))
                .otherwise(pl.col("source"))
                .alias("source")
            )

        with self._lock:
            if self.commodity_bars_path.exists():
                existing = pl.read_parquet(self.commodity_bars_path)
                merged = pl.concat([existing, incoming], how="vertical_relaxed")
            else:
                merged = incoming
            merged = (
                merged.unique(subset=["symbol", "trade_date"], keep="last")
                .sort(["symbol", "trade_date"])
                .with_columns(
                    pl.when(
                        pl.col("pct_chg").is_null()
                        & (pl.col("price").shift(1).over("symbol") > 0)
                    )
                    .then(
                        (
                            (pl.col("price") / pl.col("price").shift(1).over("symbol") - 1.0)
                            * 100.0
                        ).round(2)
                    )
                    .otherwise(pl.col("pct_chg"))
                    .alias("pct_chg")
                )
            )
            self._atomic_write_parquet(merged, self.commodity_bars_path)

            touched = incoming.select("symbol").unique().to_series().to_list()
            stats = (
                merged.filter(pl.col("symbol").is_in(touched))
                .group_by("symbol")
                .agg(
                    pl.col("trade_date").min().alias("min_date"),
                    pl.col("trade_date").max().alias("max_date"),
                    pl.len().cast(pl.Int32).alias("bar_count"),
                    pl.col("source").last().alias("last_source"),
                )
            )
            now_iso = dt.datetime.now().isoformat(timespec="seconds")
            rows = [
                (
                    r["symbol"],
                    r["min_date"],
                    r["max_date"],
                    int(r["bar_count"]),
                    source.get(r["symbol"], r["last_source"] or "unknown")
                    if isinstance(source, dict)
                    else (r["last_source"] or source),
                    now_iso,
                )
                for r in stats.iter_rows(named=True)
            ]
            with duckdb.connect(str(self.duckdb_path)) as con:
                con.executemany(
                    """
                    INSERT OR REPLACE INTO commodity_sync_state
                    (symbol, min_date, max_date, bar_count, source, updated_at)
                    VALUES (?, ?, ?, ?, ?, ?)
                    """,
                    rows,
                )
            return incoming.height

    def load_commodity_bars(
        self,
        start_date: str | dt.date | None = None,
        end_date: str | dt.date | None = None,
        symbols: list[str] | None = None,
    ) -> pl.DataFrame:
        """按日期区间与品种代码读取大宗商品行情序列 / Load commodity bars filtered by date range and symbols."""
        with self._lock:
            if not self.commodity_bars_path.exists():
                return pl.DataFrame(schema=COMMODITY_BARS_SCHEMA)
            lf = pl.scan_parquet(self.commodity_bars_path)
            if start_date is not None:
                sd = dt.date.fromisoformat(start_date) if isinstance(start_date, str) else start_date
                lf = lf.filter(pl.col("trade_date") >= pl.lit(sd))
            if end_date is not None:
                ed = dt.date.fromisoformat(end_date) if isinstance(end_date, str) else end_date
                lf = lf.filter(pl.col("trade_date") <= pl.lit(ed))
            if symbols:
                norm_syms = [normalize_commodity_symbol(s) for s in symbols]
                lf = lf.filter(pl.col("symbol").is_in(norm_syms))
            return lf.sort(["symbol", "trade_date"]).collect()

    def get_commodity_sync_state_map(self) -> dict[str, dict[str, Any]]:
        """获取所有大宗商品品种的同步状态映射 / Return sync state mapping for all commodities."""
        with self._lock:
            with duckdb.connect(str(self.duckdb_path)) as con:
                rows = con.execute(
                    "SELECT symbol, min_date, max_date, bar_count, source, updated_at FROM commodity_sync_state"
                ).fetchall()
            return {
                r[0]: {
                    "min_date": str(r[1]) if r[1] else None,
                    "max_date": str(r[2]) if r[2] else None,
                    "bar_count": r[3],
                    "source": r[4],
                    "updated_at": r[5],
                }
                for r in rows
            }

    def get_commodity_storage_summary(self) -> dict[str, Any]:
        """统计大宗商品元数据、已同步品种数与总行情条数 / Summarize commodity metadata, synced count, and total bars."""
        meta_df = self.load_commodities()
        with self._lock:
            if not self.commodity_bars_path.exists():
                return {
                    "total_meta_commodities": meta_df.height,
                    "synced_commodities": 0,
                    "total_bars": 0,
                    "min_date": None,
                    "max_date": None,
                    "bars_file_mb": 0.0,
                }
            agg = (
                pl.scan_parquet(self.commodity_bars_path)
                .select(
                    pl.col("symbol").n_unique().alias("synced_commodities"),
                    pl.len().alias("total_bars"),
                    pl.col("trade_date").min().alias("min_date"),
                    pl.col("trade_date").max().alias("max_date"),
                )
                .collect()
                .row(0, named=True)
            )
            return {
                "total_meta_commodities": meta_df.height,
                "synced_commodities": int(agg["synced_commodities"] or 0),
                "total_bars": int(agg["total_bars"] or 0),
                "min_date": agg["min_date"].isoformat() if agg["min_date"] else None,
                "max_date": agg["max_date"].isoformat() if agg["max_date"] else None,
                "bars_file_mb": round(self.commodity_bars_path.stat().st_size / (1024 * 1024), 2),
            }

    def list_commodity_stock_links(
        self,
        commodity_symbol: str | None = None,
        stock_symbol: str | None = None,
    ) -> list[CommodityStockLink]:
        """查询大宗商品与 A 股上市公司的映射关系列表 / List commodity-to-stock mapping links filtered by commodity or stock symbol."""
        with self._lock:
            with duckdb.connect(str(self.duckdb_path)) as con:
                query = (
                    "SELECT commodity_symbol, stock_symbol, stock_name, role, direction, weight, note "
                    "FROM commodity_stock_map WHERE 1=1"
                )
                params: list[Any] = []
                if commodity_symbol:
                    query += " AND commodity_symbol = ?"
                    params.append(normalize_commodity_symbol(commodity_symbol))
                if stock_symbol:
                    query += " AND stock_symbol = ?"
                    params.append(normalize_symbol(stock_symbol))
                query += " ORDER BY weight DESC, commodity_symbol, stock_symbol"
                rows = con.execute(query, params).fetchall()
        return [
            CommodityStockLink(
                commodity_symbol=r[0],
                stock_symbol=r[1],
                stock_name=r[2] or "",
                role=r[3] or "product",
                direction=r[4] or "positive",
                weight=float(r[5] if r[5] is not None else 1.0),
                note=r[6] or "",
            )
            for r in rows
        ]

    def load_commodity_stock_map_df(self) -> pl.DataFrame:
        """将全部商品-股票映射关系加载为 Polars DataFrame / Load all commodity-stock mappings as a Polars DataFrame."""
        links = self.list_commodity_stock_links()
        if not links:
            return pl.DataFrame(
                schema={
                    "commodity_symbol": pl.Utf8,
                    "stock_symbol": pl.Utf8,
                    "stock_name": pl.Utf8,
                    "role": pl.Utf8,
                    "direction": pl.Utf8,
                    "weight": pl.Float64,
                    "note": pl.Utf8,
                }
            )
        return pl.DataFrame([l.model_dump() for l in links])

    def upsert_commodity_stock_link(self, link: CommodityStockLink) -> CommodityStockLink:
        """新增或更新单条商品-股票映射关系 / Insert or update a commodity-stock mapping link."""
        csym = normalize_commodity_symbol(link.commodity_symbol)
        ssym = normalize_symbol(link.stock_symbol)
        now_iso = dt.datetime.now().isoformat(timespec="seconds")
        with self._lock:
            with duckdb.connect(str(self.duckdb_path)) as con:
                con.execute(
                    """
                    INSERT OR REPLACE INTO commodity_stock_map
                    (commodity_symbol, stock_symbol, stock_name, role, direction, weight, note, is_builtin, updated_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    [
                        csym,
                        ssym,
                        link.stock_name,
                        link.role,
                        link.direction,
                        float(link.weight),
                        link.note,
                        False,
                        now_iso,
                    ],
                )
        return link.model_copy(update={"commodity_symbol": csym, "stock_symbol": ssym})

    def delete_commodity_stock_link(self, commodity_symbol: str, stock_symbol: str) -> bool:
        """删除指定的商品-股票映射关系 / Delete a specific commodity-stock mapping link."""
        csym = normalize_commodity_symbol(commodity_symbol)
        ssym = normalize_symbol(stock_symbol)
        with self._lock:
            with duckdb.connect(str(self.duckdb_path)) as con:
                exists = con.execute(
                    "SELECT 1 FROM commodity_stock_map WHERE commodity_symbol = ? AND stock_symbol = ?",
                    [csym, ssym],
                ).fetchone()
                if exists is None:
                    return False
                con.execute(
                    "DELETE FROM commodity_stock_map WHERE commodity_symbol = ? AND stock_symbol = ?",
                    [csym, ssym],
                )
                return True

    def list_spread_recipes(self) -> list[SpreadRecipe]:
        """列出所有已配置的大宗商品价差配方 / List all configured commodity spread recipes."""
        with self._lock:
            with duckdb.connect(str(self.duckdb_path)) as con:
                rows = con.execute(
                    """
                    SELECT symbol, name, category, unit, legs_json, constant_offset, max_stale_days, description
                    FROM commodity_spread_recipes
                    ORDER BY symbol
                    """
                ).fetchall()
        out: list[SpreadRecipe] = []
        for r in rows:
            legs_raw = json.loads(r[4] or "[]")
            out.append(
                SpreadRecipe(
                    symbol=r[0],
                    name=r[1],
                    category=r[2] or "化工价差",
                    unit=r[3] or "元/吨",
                    legs=[SpreadLeg.model_validate(leg) for leg in legs_raw],
                    constant_offset=float(r[5] or 0.0),
                    max_stale_days=int(r[6] or 10),
                    description=r[7] or "",
                )
            )
        return out

    def upsert_spread_recipe(self, recipe: SpreadRecipe) -> SpreadRecipe:
        """新增或更新大宗商品价差配方 / Insert or update a commodity spread recipe."""
        sym = normalize_commodity_symbol(recipe.symbol, default_kind="SPREAD")
        legs = [
            SpreadLeg(
                symbol=normalize_commodity_symbol(l.symbol),
                coef=float(l.coef),
            )
            for l in recipe.legs
        ]
        now_iso = dt.datetime.now().isoformat(timespec="seconds")
        with self._lock:
            with duckdb.connect(str(self.duckdb_path)) as con:
                con.execute(
                    """
                    INSERT OR REPLACE INTO commodity_spread_recipes
                    (symbol, name, category, unit, legs_json, constant_offset, max_stale_days, description, is_builtin, updated_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    [
                        sym,
                        recipe.name,
                        recipe.category,
                        recipe.unit,
                        json.dumps([l.model_dump() for l in legs], ensure_ascii=False),
                        float(recipe.constant_offset),
                        int(recipe.max_stale_days),
                        recipe.description,
                        False,
                        now_iso,
                    ],
                )
        return recipe.model_copy(update={"symbol": sym, "legs": legs})

    def delete_spread_recipe(self, symbol: str) -> bool:
        """按价差代码删除价差配方 / Delete a commodity spread recipe by symbol."""
        sym = normalize_commodity_symbol(symbol, default_kind="SPREAD")
        with self._lock:
            with duckdb.connect(str(self.duckdb_path)) as con:
                exists = con.execute(
                    "SELECT 1 FROM commodity_spread_recipes WHERE symbol = ?",
                    [sym],
                ).fetchone()
                if exists is None:
                    return False
                con.execute(
                    "DELETE FROM commodity_spread_recipes WHERE symbol = ?",
                    [sym],
                )
                return True
