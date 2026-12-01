from __future__ import annotations

import asyncio
import datetime as dt
from pathlib import Path
from typing import Any

import polars as pl

from quant4me.core.models import SyncStatus, normalize_symbol
from quant4me.pipelines.snapshot_service import (
    download_and_import_snapshot,
    import_snapshot_archive,
)
from quant4me.providers.base import DataProvider
from quant4me.providers.composite import CompositeProvider
from quant4me.providers.seed import SeedDataProvider
from quant4me.storage.repository import MarketRepository


def _roll_forward_weekday(d: dt.date) -> dt.date:
    while d.weekday() >= 5:
        d += dt.timedelta(days=1)
    return d


def _roll_backward_weekday(d: dt.date) -> dt.date:
    while d.weekday() >= 5:
        d -= dt.timedelta(days=1)
    return d


def _parse_optional_date(val: str | dt.date | None) -> dt.date | None:
    if val is None or val == "":
        return None
    if isinstance(val, dt.date):
        return val
    try:
        return dt.date.fromisoformat(str(val).strip()[:10])
    except ValueError:
        return None


def resolve_sync_window(
    years: float = 1.0,
    start_date: str | dt.date | None = None,
    end_date: str | dt.date | None = None,
    reference_today: dt.date | None = None,
) -> tuple[dt.date, dt.date]:
    """Resolve [start_date, end_date] sync window, defaulting to recent 1 year."""
    end_dt = _parse_optional_date(end_date) or reference_today or dt.date.today()
    start_dt = _parse_optional_date(start_date)
    if start_dt is None:
        start_dt = end_dt - dt.timedelta(days=max(1, round(365 * years)))
    if start_dt > end_dt:
        raise ValueError("窗口起始日不能晚于截止日")
    return start_dt, end_dt


def plan_symbol_fetch_ranges(
    symbol: str,
    state_info: dict[str, Any] | None,
    list_date: str | None,
    window_start: dt.date,
    window_end: dt.date,
) -> list[tuple[dt.date, dt.date]]:
    """Compute minimal backward (min_date) and forward (max_date) missing date ranges for a stock."""
    _ = symbol
    eff_end = _roll_backward_weekday(window_end)
    eff_start = _roll_forward_weekday(window_start)
    if eff_start > eff_end:
        return []

    ipo_dt = _parse_optional_date(list_date)
    if ipo_dt is not None:
        if ipo_dt > eff_end:
            return []
        if ipo_dt > eff_start:
            eff_start = _roll_forward_weekday(ipo_dt)
            if eff_start > eff_end:
                return []

    bar_count = int((state_info or {}).get("bar_count") or 0)
    min_dt = _parse_optional_date((state_info or {}).get("min_date"))
    max_dt = _parse_optional_date((state_info or {}).get("max_date"))
    is_recent_ipo = ipo_dt is not None and ipo_dt >= (eff_end - dt.timedelta(days=20))

    if not state_info or bar_count == 0 or min_dt is None or max_dt is None or (bar_count <= 5 and not is_recent_ipo):
        return [(eff_start, eff_end)]

    ranges: list[tuple[dt.date, dt.date]] = []

    # Backward fill when target window reaches earlier than existing min_date
    if not (ipo_dt is not None and min_dt <= ipo_dt + dt.timedelta(days=5)):
        back_end = _roll_backward_weekday(min_dt - dt.timedelta(days=1))
        if eff_start <= back_end:
            ranges.append((eff_start, back_end))

    # Forward fill when target window extends past existing max_date
    fwd_start = _roll_forward_weekday(max_dt + dt.timedelta(days=1))
    if fwd_start <= eff_end:
        ranges.append((fwd_start, eff_end))

    return ranges


class DataSyncService:
    """Progressive async data ingestion coordinator supporting seed, symbol, sample, backfill, and full-market sync."""

    def __init__(
        self,
        repo: MarketRepository,
        concurrency: int = 10,
        chunk_size: int = 50,
        provider: DataProvider | None = None,
        seed_provider: DataProvider | None = None,
        provider_priority: list[str] | None = None,
    ) -> None:
        self.repo = repo
        self.concurrency = concurrency
        self.chunk_size = chunk_size
        self.provider: DataProvider = provider or CompositeProvider(
            provider_priority=provider_priority
        )
        self._seed_provider = seed_provider
        self.status = SyncStatus()
        self._cancel_requested = False
        self._task: asyncio.Task | None = None

    def get_status(self) -> SyncStatus:
        return self.status.model_copy()

    async def load_seed_data(self, years: int = 3) -> SyncStatus:
        seed = self._seed_provider or SeedDataProvider()
        end_date = getattr(seed, "end_date", dt.date.today())
        start_date = end_date - dt.timedelta(days=365 * years + 15)

        stocks_df = await seed.fetch_stock_list()
        self.repo.upsert_stocks(stocks_df)
        symbols = stocks_df["symbol"].to_list()

        self.status = SyncStatus(
            running=True,
            mode="seed",
            completed=0,
            total=len(symbols),
            message="正在生成内置A股演示行情数据...",
        )
        frames: list[pl.DataFrame] = []
        for i, sym in enumerate(symbols, start=1):
            df = await seed.fetch_daily_bars(sym, start_date, end_date)
            frames.append(df)
            self.status.completed = i
            self.status.current_symbol = sym

        merged = pl.concat(frames, how="vertical")
        inserted = self.repo.upsert_daily_bars(merged, source=seed.name)
        from quant4me.pipelines.commodity_service import CommodityService

        comm_status = await CommodityService(self.repo).load_seed_commodities(years=years)
        self.status = SyncStatus(
            running=False,
            mode="seed",
            completed=len(symbols),
            total=len(symbols),
            current_symbol="",
            message=(
                f"演示数据初始化完成：{len(symbols)} 只股票，共 {inserted} 条3年日线记录；"
                f"{comm_status.message}"
            ),
        )
        return self.get_status()

    def _purge_seed_before_live_sync(self) -> None:
        self.repo.clean_invalid_and_seed_data(purge_seed=True, purge_truncated_max_bars=0)

    async def _ensure_live_stock_list(self) -> pl.DataFrame:
        stocks_df = self.repo.load_stocks()
        if stocks_df.height < 500:
            live_stocks = await self.provider.fetch_stock_list()
            self.repo.upsert_stocks(live_stocks)
            return self.repo.load_stocks()
        if (
            "list_date" in stocks_df.columns
            and stocks_df.filter(pl.col("list_date").is_not_null()).height == 0
        ):
            try:
                live_stocks = await self.provider.fetch_stock_list()
                if not live_stocks.is_empty():
                    self.repo.upsert_stocks(live_stocks)
                    stocks_df = self.repo.load_stocks()
            except Exception:
                # Existing >=500 stocks metadata is sufficient to proceed even if list_date refresh fails
                pass
        return stocks_df

    def _build_plans_for_symbols(
        self,
        symbols: list[str],
        window_start: dt.date,
        window_end: dt.date,
    ) -> tuple[list[tuple[str, list[tuple[dt.date, dt.date]]]], int]:
        state_map = self.repo.get_sync_state_map()
        stocks_df = self.repo.load_stocks()
        list_date_map: dict[str, str | None] = {}
        if not stocks_df.is_empty():
            for r in stocks_df.select(["symbol", "list_date"]).iter_rows(named=True):
                list_date_map[r["symbol"]] = r["list_date"]

        plans: list[tuple[str, list[tuple[dt.date, dt.date]]]] = []
        skipped_count = 0
        for sym in symbols:
            ranges = plan_symbol_fetch_ranges(
                symbol=sym,
                state_info=state_map.get(sym),
                list_date=list_date_map.get(sym),
                window_start=window_start,
                window_end=window_end,
            )
            if ranges:
                plans.append((sym, ranges))
            else:
                skipped_count += 1
        return plans, skipped_count

    async def sync_backfill(
        self,
        years: float = 1.0,
        start_date: str | dt.date | None = None,
        end_date: str | dt.date | None = None,
    ) -> SyncStatus:
        """Smartly backfill existing local stocks for [min_date backward, max_date forward] gaps."""
        self._purge_seed_before_live_sync()
        w_start, w_end = resolve_sync_window(years=years, start_date=start_date, end_date=end_date)
        existing_syms = sorted(self.repo.get_synced_symbols())
        if not existing_syms:
            self.status = SyncStatus(
                running=False,
                mode="backfill",
                completed=0,
                total=0,
                message="本地暂无已入库真实股票，请先通过「指定代码 / 抽样 / 全市场渐进补数」拉取基础标的。",
            )
            return self.get_status()

        plans, skipped = self._build_plans_for_symbols(existing_syms, w_start, w_end)
        if not plans:
            self.status = SyncStatus(
                running=False,
                mode="backfill",
                completed=len(existing_syms),
                total=len(existing_syms),
                message=f"已有 {len(existing_syms)} 只标的均已覆盖目标窗口 [{w_start} ~ {w_end}]，无需补数。",
            )
            return self.get_status()

        self.status = SyncStatus(
            running=True,
            mode="backfill",
            completed=0,
            total=len(plans),
            message=f"正在按已有水位线补齐 {len(plans)}/{len(existing_syms)} 只标的 [{w_start} ~ {w_end}]（跳过已覆盖 {skipped} 只）...",
            errors=[],
        )
        await self._sync_symbol_plans(
            plans,
            mode="backfill",
            skipped_count=skipped,
            window_label=f"{w_start}~{w_end}",
        )
        return self.get_status()

    async def sync_symbols(
        self,
        symbols: list[str],
        years: float = 1.0,
        start_date: str | dt.date | None = None,
        end_date: str | dt.date | None = None,
    ) -> SyncStatus:
        norm_symbols = []
        for s in symbols:
            s = s.strip()
            if s:
                norm_symbols.append(normalize_symbol(s))
        norm_symbols = list(dict.fromkeys(norm_symbols))
        if not norm_symbols:
            raise ValueError("请至少提供 1 个股票代码")

        self._purge_seed_before_live_sync()
        w_start, w_end = resolve_sync_window(years=years, start_date=start_date, end_date=end_date)

        self.status = SyncStatus(
            running=True,
            mode="symbols",
            completed=0,
            total=len(norm_symbols),
            message=f"正在检查并同步 {len(norm_symbols)} 只指定标的 [{w_start} ~ {w_end}]...",
            errors=[],
        )

        try:
            meta_df = await self.provider.fetch_quotes_meta(norm_symbols)
            if not meta_df.is_empty():
                self.repo.upsert_stocks(meta_df)
        except Exception as exc:
            self.status.errors.append(f"行情名称元信息获取警告: {exc}")

        plans, skipped = self._build_plans_for_symbols(norm_symbols, w_start, w_end)
        if not plans:
            self.status = SyncStatus(
                running=False,
                mode="symbols",
                completed=len(norm_symbols),
                total=len(norm_symbols),
                message=f"指定的 {len(norm_symbols)} 只标的均已覆盖 [{w_start} ~ {w_end}]，无需补数。",
                errors=self.status.errors,
            )
            return self.get_status()

        await self._sync_symbol_plans(
            plans,
            mode="symbols",
            skipped_count=skipped,
            window_label=f"{w_start}~{w_end}",
        )
        return self.get_status()

    async def sync_sample(
        self,
        sample_size: int = 30,
        years: float = 1.0,
        start_date: str | dt.date | None = None,
        end_date: str | dt.date | None = None,
    ) -> SyncStatus:
        self._purge_seed_before_live_sync()
        w_start, w_end = resolve_sync_window(years=years, start_date=start_date, end_date=end_date)
        self.status = SyncStatus(
            running=True,
            mode="sample",
            completed=0,
            total=sample_size,
            message="正在获取A股全市场股票清单...",
            errors=[],
        )
        stocks_df = await self._ensure_live_stock_list()

        synced = self.repo.get_synced_symbols()
        all_syms = stocks_df["symbol"].to_list()
        pending = [s for s in all_syms if s not in synced]
        target_syms = (pending or all_syms)[:sample_size]
        plans, skipped = self._build_plans_for_symbols(target_syms, w_start, w_end)
        if not plans:
            self.status = SyncStatus(
                running=False,
                mode="sample",
                completed=len(target_syms),
                total=len(target_syms),
                message=f"抽样 {len(target_syms)} 只标的均已覆盖 [{w_start} ~ {w_end}]，无需补数。",
            )
            return self.get_status()

        self.status.total = len(plans)
        self.status.message = f"正在并发同步 {len(plans)} 只真实A股 [{w_start} ~ {w_end}]..."
        await self._sync_symbol_plans(
            plans,
            mode="sample",
            skipped_count=skipped,
            window_label=f"{w_start}~{w_end}",
        )
        return self.get_status()

    async def start_background_sync(
        self,
        mode: str,
        symbols: list[str] | None = None,
        sample_size: int = 30,
        years: float = 1.0,
        start_date: str | None = None,
        end_date: str | None = None,
    ) -> SyncStatus:
        if self._task and not self._task.done():
            raise RuntimeError("已有同步任务正在运行，请等待完成或先停止当前任务")

        self._cancel_requested = False

        async def _runner() -> None:
            try:
                if mode == "symbols":
                    await self.sync_symbols(
                        symbols or [], years=years, start_date=start_date, end_date=end_date
                    )
                elif mode == "sample":
                    await self.sync_sample(
                        sample_size=sample_size,
                        years=years,
                        start_date=start_date,
                        end_date=end_date,
                    )
                elif mode == "backfill":
                    await self.sync_backfill(
                        years=years, start_date=start_date, end_date=end_date
                    )
                elif mode == "progressive":
                    await self._run_progressive_sync(
                        years=years, start_date=start_date, end_date=end_date
                    )
                else:
                    raise ValueError(f"Unsupported sync mode: {mode}")
            except Exception as exc:
                self.status.running = False
                self.status.message = f"同步中断: {exc}"
                self.status.errors.append(str(exc))

        self._task = asyncio.create_task(_runner())
        # Give event loop a tick so initial status reflects running state
        await asyncio.sleep(0.05)
        return self.get_status()

    async def import_snapshot(
        self,
        url: str | None = None,
        file_path: str | Path | None = None,
        auto_startup: bool = False,
    ) -> SyncStatus:
        """Load baseline stocks + bars Parquet snapshot from local file or remote release URL."""
        self.status = SyncStatus(
            running=True,
            mode="snapshot",
            completed=0,
            total=100,
            message="正在加载历史基线数据包...",
            errors=[],
        )
        try:
            if file_path is not None:
                res = await asyncio.to_thread(import_snapshot_archive, self.repo, Path(file_path))
            elif url:
                def _on_prog(done_b: int, total_b: int) -> None:
                    self.status.completed = max(1, done_b // 1024)
                    self.status.total = max(1, total_b // 1024) if total_b > 0 else 0
                    done_mb = done_b / 1048576.0
                    if total_b > 0:
                        total_mb = total_b / 1048576.0
                        self.status.message = (
                            f"正在自动下载全市场历史基线快照 ({done_mb:.1f} / {total_mb:.1f} MB)..."
                        )
                    else:
                        self.status.message = (
                            f"正在自动下载全市场历史基线快照 ({done_mb:.1f} MB)..."
                        )

                res = await download_and_import_snapshot(self.repo, url, on_progress=_on_prog)
            else:
                raise ValueError("未指定快照路径或下载地址")

            self.status = SyncStatus(
                running=False,
                mode="snapshot",
                completed=res["synced_stocks"],
                total=res["synced_stocks"],
                current_symbol="",
                message=(
                    f"历史基线数据包加载完成：{res['synced_stocks']} 只标的，"
                    f"共 {res['total_bars']} 条日线 [{res['min_date']} ~ {res['max_date']}]"
                    "（如需追平最新交易日可点击差量补齐）。"
                ),
                errors=[],
            )
            return self.get_status()
        except Exception as exc:
            if auto_startup:
                self.status = SyncStatus(
                    running=False,
                    mode="idle",
                    completed=0,
                    total=0,
                    current_symbol="",
                    message=(
                        "本地暂无历史行情（未检测到已发布远程快照包，"
                        "可在数据中心拉取真实行情或加载演示数据）"
                    ),
                    errors=[],
                )
                return self.get_status()
            self.status.running = False
            self.status.message = f"快照导入失败: {exc}"
            self.status.errors.append(str(exc))
            raise

    async def start_snapshot_import(
        self,
        url: str | None = None,
        file_path: str | Path | None = None,
        auto_startup: bool = False,
    ) -> SyncStatus:
        if self._task and not self._task.done():
            raise RuntimeError("已有同步任务正在运行，请等待完成或先停止当前任务")

        async def _runner() -> None:
            try:
                await self.import_snapshot(url=url, file_path=file_path, auto_startup=auto_startup)
            except Exception as exc:
                self.status.running = False
                self.status.message = f"快照导入失败: {exc}"
                if str(exc) not in self.status.errors:
                    self.status.errors.append(str(exc))

        self._task = asyncio.create_task(_runner())
        await asyncio.sleep(0.05)
        return self.get_status()

    def stop_sync(self) -> SyncStatus:
        self._cancel_requested = True
        if self.status.running:
            self.status.message = "正在等待当前批次写入完成后暂停..."
        return self.get_status()

    async def _run_progressive_sync(
        self,
        years: float = 1.0,
        start_date: str | dt.date | None = None,
        end_date: str | dt.date | None = None,
    ) -> None:
        self._purge_seed_before_live_sync()
        w_start, w_end = resolve_sync_window(years=years, start_date=start_date, end_date=end_date)
        self.status = SyncStatus(
            running=True,
            mode="progressive",
            completed=0,
            total=0,
            message="正在检查全市场股票清单与本地同步水位线...",
            errors=[],
        )
        stocks_df = await self._ensure_live_stock_list()

        all_syms = stocks_df["symbol"].to_list()
        plans, skipped = self._build_plans_for_symbols(all_syms, w_start, w_end)
        if not plans:
            self.status = SyncStatus(
                running=False,
                mode="progressive",
                completed=len(all_syms),
                total=len(all_syms),
                message=f"全市场 {len(all_syms)} 只标的均已覆盖目标窗口 [{w_start} ~ {w_end}]，无需补数。",
            )
            return

        await self._sync_symbol_plans(
            plans,
            mode="progressive",
            skipped_count=skipped,
            window_label=f"{w_start}~{w_end}",
        )

    async def _sync_symbol_plans(
        self,
        plans: list[tuple[str, list[tuple[dt.date, dt.date]]]],
        mode: str,
        skipped_count: int = 0,
        window_label: str = "",
    ) -> None:
        total = len(plans)
        self.status.mode = mode  # type: ignore[assignment]
        self.status.total = total
        self.status.completed = 0
        sem = asyncio.Semaphore(self.concurrency)
        completed_count = 0

        for start_idx in range(0, total, self.chunk_size):
            if self._cancel_requested:
                self.status.running = False
                self.status.message = f"已手动暂停：已完成 {completed_count}/{total} 只（断点已保存）。"
                return

            chunk = plans[start_idx : start_idx + self.chunk_size]

            async def _fetch_plan(
                sym: str, ranges: list[tuple[dt.date, dt.date]]
            ) -> tuple[str, pl.DataFrame | None, str]:
                async with sem:
                    if self._cancel_requested:
                        return sym, None, "cancelled"
                    sym_frames: list[pl.DataFrame] = []
                    hit_source = ""
                    last_err: str | None = None
                    for r_start, r_end in ranges:
                        try:
                            df, src = await self.provider.fetch_daily_bars_with_source(
                                sym, r_start, r_end
                            )
                            if df is not None and not df.is_empty():
                                sym_frames.append(df)
                                hit_source = src
                        except Exception as exc:
                            last_err = str(exc)
                    if sym_frames:
                        combined = (
                            pl.concat(sym_frames, how="vertical")
                            if len(sym_frames) > 1
                            else sym_frames[0]
                        )
                        return sym, combined, hit_source or "unknown"
                    if last_err is not None:
                        return sym, None, f"error:{last_err}"
                    return sym, None, "empty"

            results = await asyncio.gather(*(_fetch_plan(sym, ranges) for sym, ranges in chunk))
            frames: list[pl.DataFrame] = []
            source_by_symbol: dict[str, str] = {}
            for sym, df, src in results:
                completed_count += 1
                self.status.completed = completed_count
                self.status.current_symbol = sym
                if df is not None and not df.is_empty():
                    frames.append(df)
                    source_by_symbol[sym] = src
                elif src.startswith("error:"):
                    if len(self.status.errors) < 30:
                        self.status.errors.append(f"{sym}: {src[6:]}")

            if frames:
                merged = pl.concat(frames, how="vertical")
                self.repo.upsert_daily_bars(merged, source=source_by_symbol)

            self.status.message = f"同步中：已完成 {completed_count}/{total} 只标的..."

        self.status.running = False
        self.status.current_symbol = ""
        skip_note = f"，跳过已覆盖 {skipped_count} 只" if skipped_count else ""
        win_note = f" [{window_label}]" if window_label else ""
        err_note = f"（{len(self.status.errors)} 只失败）" if self.status.errors else ""
        self.status.message = (
            f"补数完成{win_note}：处理 {completed_count}/{total} 只标的{skip_note}{err_note}。"
        )
