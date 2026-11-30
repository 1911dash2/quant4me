from __future__ import annotations

import asyncio
import datetime as dt

import polars as pl

from quant4me.core.models import SyncStatus, normalize_symbol
from quant4me.providers.base import DataProvider
from quant4me.providers.composite import CompositeProvider
from quant4me.providers.seed import SeedDataProvider
from quant4me.storage.repository import MarketRepository


class DataSyncService:
    """Progressive async data ingestion coordinator supporting seed, symbol, sample, and full-market backfill."""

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
        self.status = SyncStatus(
            running=False,
            mode="seed",
            completed=len(symbols),
            total=len(symbols),
            current_symbol="",
            message=f"演示数据初始化完成：{len(symbols)} 只股票，共 {inserted} 条3年日线记录。",
        )
        return self.get_status()

    def _purge_seed_before_live_sync(self) -> None:
        self.repo.clean_invalid_and_seed_data(purge_seed=True, purge_truncated_max_bars=0)

    async def _ensure_live_stock_list(self) -> pl.DataFrame:
        stocks_df = self.repo.load_stocks()
        needs_refresh = stocks_df.height < 500
        if not needs_refresh and "list_date" in stocks_df.columns:
            needs_refresh = stocks_df.filter(pl.col("list_date").is_not_null()).height == 0
        if needs_refresh:
            live_stocks = await self.provider.fetch_stock_list()
            self.repo.upsert_stocks(live_stocks)
            stocks_df = self.repo.load_stocks()
        return stocks_df

    async def sync_symbols(self, symbols: list[str], years: int = 3) -> SyncStatus:
        norm_symbols = []
        for s in symbols:
            s = s.strip()
            if s:
                norm_symbols.append(normalize_symbol(s))
        norm_symbols = list(dict.fromkeys(norm_symbols))
        if not norm_symbols:
            raise ValueError("请至少提供 1 个股票代码")

        self._purge_seed_before_live_sync()
        end_date = dt.date.today()
        start_date = end_date - dt.timedelta(days=365 * years + 15)

        self.status = SyncStatus(
            running=True,
            mode="symbols",
            completed=0,
            total=len(norm_symbols),
            message=f"正在同步 {len(norm_symbols)} 只指定标的近 {years} 年行情...",
            errors=[],
        )

        try:
            meta_df = await self.provider.fetch_quotes_meta(norm_symbols)
            if not meta_df.is_empty():
                self.repo.upsert_stocks(meta_df)
        except Exception as exc:
            self.status.errors.append(f"行情名称元信息获取警告: {exc}")

        await self._sync_symbol_list(norm_symbols, start_date, end_date, mode="symbols")
        return self.get_status()

    async def sync_sample(self, sample_size: int = 30, years: int = 3) -> SyncStatus:
        self._purge_seed_before_live_sync()
        end_date = dt.date.today()
        start_date = end_date - dt.timedelta(days=365 * years + 15)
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
        self.status.total = len(target_syms)
        self.status.message = f"正在并发同步 {len(target_syms)} 只真实A股近 {years} 年日线..."
        await self._sync_symbol_list(target_syms, start_date, end_date, mode="sample")
        return self.get_status()

    async def start_background_sync(
        self,
        mode: str,
        symbols: list[str] | None = None,
        sample_size: int = 30,
        years: int = 3,
    ) -> SyncStatus:
        if self._task and not self._task.done():
            raise RuntimeError("已有同步任务正在运行，请等待完成或先停止当前任务")

        self._cancel_requested = False

        async def _runner() -> None:
            try:
                if mode == "symbols":
                    await self.sync_symbols(symbols or [], years=years)
                elif mode == "sample":
                    await self.sync_sample(sample_size=sample_size, years=years)
                elif mode == "progressive":
                    await self._run_progressive_sync(years=years)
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

    def stop_sync(self) -> SyncStatus:
        self._cancel_requested = True
        if self.status.running:
            self.status.message = "正在等待当前批次写入完成后暂停..."
        return self.get_status()

    async def _run_progressive_sync(self, years: int = 3) -> None:
        self._purge_seed_before_live_sync()
        end_date = dt.date.today()
        start_date = end_date - dt.timedelta(days=365 * years + 15)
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
        state_map = self.repo.get_sync_state_map()
        stale_cutoff = (end_date - dt.timedelta(days=3)).isoformat()
        pending = [
            s
            for s in all_syms
            if s not in state_map
            or (state_map[s]["max_date"] or "") < stale_cutoff
            or int(state_map[s]["bar_count"] or 0) <= 5
        ]
        if not pending:
            self.status = SyncStatus(
                running=False,
                mode="progressive",
                completed=len(all_syms),
                total=len(all_syms),
                message="全市场标的已是最新状态，无需补数。",
            )
            return

        await self._sync_symbol_list(pending, start_date, end_date, mode="progressive")

    async def _sync_symbol_list(
        self,
        symbols: list[str],
        start_date: dt.date,
        end_date: dt.date,
        mode: str,
    ) -> None:
        total = len(symbols)
        self.status.total = total
        self.status.completed = 0
        sem = asyncio.Semaphore(self.concurrency)
        completed_count = 0

        for start_idx in range(0, total, self.chunk_size):
            if self._cancel_requested:
                self.status.running = False
                self.status.message = f"已手动暂停：已完成 {completed_count}/{total} 只（断点已保存）。"
                return

            chunk = symbols[start_idx : start_idx + self.chunk_size]

            async def _fetch_one(sym: str) -> tuple[str, pl.DataFrame | None, str]:
                async with sem:
                    if self._cancel_requested:
                        return sym, None, "cancelled"
                    try:
                        df, src = await self.provider.fetch_daily_bars_with_source(
                            sym, start_date, end_date
                        )
                        return sym, df, src
                    except Exception as exc:
                        return sym, None, f"error:{exc}"

            results = await asyncio.gather(*(_fetch_one(s) for s in chunk))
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
        err_note = f"（{len(self.status.errors)} 只失败）" if self.status.errors else ""
        self.status.message = f"同步完成：成功处理 {completed_count}/{total} 只标的{err_note}。"
