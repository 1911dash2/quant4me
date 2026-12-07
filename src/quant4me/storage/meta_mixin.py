"""
元数据、同步状态、调参预设与跨表运维 Mixin 模块 / Metadata, sync state, strategy preset, and cross-table maintenance mixin module.

提供交易日历查询、同步水位线读取、选股运行历史、调参预设 CRUD、数据质量清理、快照原子替换及策略上下文组装 /
Provides trade calendar queries, sync watermark lookups, screening history, preset CRUD, data cleanup, snapshot replacement, and StrategyContext assembly.
"""

from __future__ import annotations

import datetime as dt
import json
import threading
from pathlib import Path
from typing import TYPE_CHECKING, Any

import duckdb
import polars as pl

from quant4me.core.models import SpreadRecipe, StrategyContext
from quant4me.core.resample import sanitize_bars_adj_factor


class MetaStorageMixin:
    """元数据、同步状态、调参预设与跨表运维 Mixin / Storage mixin for sync metadata, presets, history, cleanup, snapshots, and context building."""

    if TYPE_CHECKING:
        # 静态类型检查占位声明，运行期由 StorageBase 及兄弟 Mixin 提供 / Static type stubs provided by StorageBase & sibling mixins at runtime
        _lock: threading.RLock
        stocks_path: Path
        bars_path: Path
        valuation_path: Path
        index_bars_path: Path
        commodities_path: Path
        commodity_bars_path: Path
        duckdb_path: Path

        @staticmethod
        def _atomic_write_parquet(df: pl.DataFrame, target: Path) -> None: ...
        @staticmethod
        def _cast_stocks_df(df: pl.DataFrame) -> pl.DataFrame: ...
        @staticmethod
        def _cast_bars_df(df: pl.DataFrame) -> pl.DataFrame: ...
        @staticmethod
        def _cast_commodities_df(df: pl.DataFrame) -> pl.DataFrame: ...
        @staticmethod
        def _cast_commodity_bars_df(df: pl.DataFrame) -> pl.DataFrame: ...
        def _rebuild_commodity_sync_state(
            self, df: pl.DataFrame, source_map: dict[str, str] | None = None
        ) -> None: ...
        def ensure_commodity_baseline(self, config_path: Path | None = None) -> None: ...
        def load_stocks(self) -> pl.DataFrame: ...
        def load_valuation_bars(
            self,
            start_date: str | dt.date | None = None,
            end_date: str | dt.date | None = None,
            symbols: list[str] | None = None,
        ) -> pl.DataFrame: ...
        def load_index_bars(
            self,
            symbol: str | None = None,
            start_date: str | dt.date | None = None,
            end_date: str | dt.date | None = None,
        ) -> pl.DataFrame: ...
        def load_commodities(self) -> pl.DataFrame: ...
        def load_commodity_bars(
            self,
            start_date: str | dt.date | None = None,
            end_date: str | dt.date | None = None,
            symbols: list[str] | None = None,
        ) -> pl.DataFrame: ...
        def load_commodity_stock_map_df(self) -> pl.DataFrame: ...
        def list_spread_recipes(self) -> list[SpreadRecipe]: ...

    def clean_invalid_and_seed_data(
        self,
        purge_seed: bool = True,
        purge_truncated_max_bars: int = 5,
        max_eod_date: dt.date | None = None,
    ) -> dict[str, int]:
        """从 Parquet 与 DuckDB 中清理模拟演示数据及截断残缺标的 / Remove synthetic seed stocks and truncated/incomplete symbols from Parquet & DuckDB."""
        with self._lock:
            state_map = self.get_sync_state_map()
            stocks_df = self.load_stocks()
            recent_ipo_cutoff = (dt.date.today() - dt.timedelta(days=20)).isoformat()
            list_date_map: dict[str, str | None] = {}
            if not stocks_df.is_empty():
                for r in stocks_df.select(["symbol", "list_date"]).iter_rows(named=True):
                    list_date_map[r["symbol"]] = r["list_date"]

            seed_remove: set[str] = set()
            truncated_remove: set[str] = set()

            for sym, info in state_map.items():
                src = str(info.get("source") or "")
                bc = int(info.get("bar_count") or 0)
                if purge_seed and (src == "seed" or sym.startswith("999") or sym == "830799.BJ"):
                    seed_remove.add(sym)
                elif purge_truncated_max_bars > 0 and bc <= purge_truncated_max_bars:
                    ld = list_date_map.get(sym)
                    if not ld or ld < recent_ipo_cutoff:
                        truncated_remove.add(sym)

            if purge_seed and not stocks_df.is_empty():
                for sym in stocks_df["symbol"].to_list():
                    if sym.startswith("999") or sym == "830799.BJ":
                        seed_remove.add(sym)

            to_remove_bars = seed_remove | truncated_remove
            removed_bars = 0

            if to_remove_bars and self.bars_path.exists():
                existing_bars = pl.read_parquet(self.bars_path)
                before_h = existing_bars.height
                kept_bars = existing_bars.filter(~pl.col("symbol").is_in(list(to_remove_bars)))
                removed_bars = before_h - kept_bars.height
                self._atomic_write_parquet(kept_bars, self.bars_path)

            if seed_remove and not stocks_df.is_empty():
                kept_stocks = stocks_df.filter(~pl.col("symbol").is_in(list(seed_remove)))
                self._atomic_write_parquet(kept_stocks, self.stocks_path)

            if to_remove_bars:
                with duckdb.connect(str(self.duckdb_path)) as con:
                    placeholders = ",".join("?" for _ in to_remove_bars)
                    con.execute(
                        f"DELETE FROM sync_state WHERE symbol IN ({placeholders})",
                        list(to_remove_bars),
                    )

            removed_seed_commodity_bars = 0
            if purge_seed and self.commodity_bars_path.exists():
                existing_cbars = pl.read_parquet(self.commodity_bars_path)
                before_ch = existing_cbars.height
                kept_cbars = existing_cbars.filter(pl.col("source") != "seed")
                removed_seed_commodity_bars = before_ch - kept_cbars.height
                if removed_seed_commodity_bars > 0:
                    self._atomic_write_parquet(kept_cbars, self.commodity_bars_path)
                    self._rebuild_commodity_sync_state(kept_cbars)

            if purge_seed and self.valuation_path.exists():
                existing_val = pl.read_parquet(self.valuation_path)
                kept_val = existing_val.filter(
                    (pl.col("source") != "seed") & (~pl.col("symbol").str.starts_with("999"))
                )
                if kept_val.height != existing_val.height:
                    self._atomic_write_parquet(kept_val, self.valuation_path)
                    with duckdb.connect(str(self.duckdb_path)) as con:
                        con.execute(
                            "DELETE FROM valuation_sync_state WHERE source = 'seed' OR symbol LIKE '999%'"
                        )

            if purge_seed and self.index_bars_path.exists():
                existing_idx = pl.read_parquet(self.index_bars_path)
                kept_idx = existing_idx.filter(pl.col("source") != "seed")
                if kept_idx.height != existing_idx.height:
                    self._atomic_write_parquet(kept_idx, self.index_bars_path)
                    with duckdb.connect(str(self.duckdb_path)) as con:
                        con.execute("DELETE FROM index_sync_state WHERE source = 'seed'")

            repaired = self.repair_local_adj_factors()
            intraday_purged = (
                self.purge_intraday_unclosed_bars(max_eod_date)
                if max_eod_date is not None
                else {"removed_intraday_bars": 0, "updated_intraday_symbols": 0}
            )

            return {
                "removed_seed_symbols": len(seed_remove),
                "removed_truncated_symbols": len(truncated_remove),
                "removed_bars": int(removed_bars),
                "removed_seed_commodity_bars": int(removed_seed_commodity_bars),
                **repaired,
                **intraday_purged,
            }

    def purge_intraday_unclosed_bars(self, max_eod_date: dt.date) -> dict[str, int]:
        """剔除晚于已收盘截止日 `max_eod_date` 的未收盘盘中半截日线并回退同步水位线 / Purge unclosed intraday bars after `max_eod_date` and rollback sync_state."""
        with self._lock:
            if not self.bars_path.exists():
                return {"removed_intraday_bars": 0, "updated_intraday_symbols": 0}
            existing = pl.read_parquet(self.bars_path)
            if existing.is_empty():
                return {"removed_intraday_bars": 0, "updated_intraday_symbols": 0}
            bad_df = existing.filter(pl.col("trade_date") > pl.lit(max_eod_date))
            if bad_df.is_empty():
                return {"removed_intraday_bars": 0, "updated_intraday_symbols": 0}

            touched_syms = bad_df["symbol"].unique().to_list()
            kept = existing.filter(pl.col("trade_date") <= pl.lit(max_eod_date))
            self._atomic_write_parquet(kept, self.bars_path)

            state_map = self.get_sync_state_map()
            stats = (
                kept.filter(pl.col("symbol").is_in(touched_syms))
                .group_by("symbol")
                .agg(
                    pl.col("trade_date").min().alias("min_date"),
                    pl.col("trade_date").max().alias("max_date"),
                    pl.len().cast(pl.Int32).alias("bar_count"),
                )
            )
            now_iso = dt.datetime.now().isoformat(timespec="seconds")
            kept_syms = set(stats["symbol"].to_list()) if not stats.is_empty() else set()
            deleted_syms = [s for s in touched_syms if s not in kept_syms]
            rows = [
                (
                    r["symbol"],
                    r["min_date"],
                    r["max_date"],
                    int(r["bar_count"]),
                    str((state_map.get(r["symbol"]) or {}).get("source") or "local"),
                    now_iso,
                )
                for r in stats.iter_rows(named=True)
            ]
            with duckdb.connect(str(self.duckdb_path)) as con:
                if rows:
                    con.executemany(
                        """
                        INSERT OR REPLACE INTO sync_state
                        (symbol, min_date, max_date, bar_count, source, updated_at)
                        VALUES (?, ?, ?, ?, ?, ?)
                        """,
                        rows,
                    )
                if deleted_syms:
                    placeholders = ",".join("?" for _ in deleted_syms)
                    con.execute(
                        f"DELETE FROM sync_state WHERE symbol IN ({placeholders})",
                        deleted_syms,
                    )
            return {
                "removed_intraday_bars": int(bad_df.height),
                "updated_intraday_symbols": len(touched_syms),
            }

    def repair_local_adj_factors(self) -> dict[str, int]:
        """原地校准本地行情中的无除权虚假复权跳变与漏复权缺口 / Repair false adj_factor jumps and unadjusted ex-dividend gaps in-place."""
        with self._lock:
            if not self.bars_path.exists():
                return {"repaired_adj_stocks": 0, "repaired_adj_rows": 0}
            existing = pl.read_parquet(self.bars_path)
            if existing.is_empty():
                return {"repaired_adj_stocks": 0, "repaired_adj_rows": 0}
            sanitized = sanitize_bars_adj_factor(existing)
            diff_df = (
                existing.select(["symbol", pl.col("adj_factor").alias("_old_adj")])
                .with_columns(sanitized["adj_factor"].alias("_new_adj"))
                .filter((pl.col("_old_adj") - pl.col("_new_adj")).abs() > 1e-4)
            )
            if diff_df.is_empty():
                return {"repaired_adj_stocks": 0, "repaired_adj_rows": 0}
            repaired_stocks = int(diff_df["symbol"].n_unique())
            repaired_rows = int(diff_df.height)
            self._atomic_write_parquet(sanitized, self.bars_path)
            return {
                "repaired_adj_stocks": repaired_stocks,
                "repaired_adj_rows": repaired_rows,
            }

    def get_synced_symbols(self) -> set[str]:
        """返回本地已有有效 K 线的标的集合 / Return the set of symbols with synced bars."""
        return {
            sym
            for sym, info in self.get_sync_state_map().items()
            if int(info.get("bar_count") or 0) > 0
        }

    def get_sync_state_map(self) -> dict[str, dict[str, Any]]:
        """获取所有标的的同步状态映射（含起止日期、条数与来源） / Return sync state mapping for all symbols (min/max date, bar count, source)."""
        with self._lock:
            with duckdb.connect(str(self.duckdb_path)) as con:
                rows = con.execute(
                    "SELECT symbol, min_date, max_date, bar_count, source, updated_at FROM sync_state"
                ).fetchall()
                if not rows and self.bars_path.exists():
                    stats = (
                        pl.scan_parquet(self.bars_path)
                        .group_by("symbol")
                        .agg(
                            pl.col("trade_date").min().alias("min_date"),
                            pl.col("trade_date").max().alias("max_date"),
                            pl.len().cast(pl.Int32).alias("bar_count"),
                        )
                        .collect()
                    )
                    if not stats.is_empty():
                        now_iso = dt.datetime.now().isoformat(timespec="seconds")
                        seed_rows = [
                            (
                                r["symbol"],
                                r["min_date"],
                                r["max_date"],
                                int(r["bar_count"]),
                                "local",
                                now_iso,
                            )
                            for r in stats.iter_rows(named=True)
                        ]
                        con.executemany(
                            """
                            INSERT OR REPLACE INTO sync_state
                            (symbol, min_date, max_date, bar_count, source, updated_at)
                            VALUES (?, ?, ?, ?, ?, ?)
                            """,
                            seed_rows,
                        )
                        rows = con.execute(
                            "SELECT symbol, min_date, max_date, bar_count, source, updated_at FROM sync_state"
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

    def get_latest_trade_date(self) -> str | None:
        """返回本地最新有效交易日 ISO 字符串 / Return the latest active trade date as an ISO string."""
        dates = self.list_trade_dates(limit=1)
        return dates[0] if dates else None

    def list_trade_dates(self, limit: int = 120) -> list[str]:
        """按倒序返回本地最近 N 个有效交易日列表 / Return the latest N active trade dates in descending order."""
        with self._lock:
            if not self.bars_path.exists():
                return []
            df = (
                pl.scan_parquet(self.bars_path)
                .filter(pl.col("volume") > 0)
                .select("trade_date")
                .unique()
                .sort("trade_date", descending=True)
                .limit(limit)
                .collect()
            )
            return [d.isoformat() for d in df["trade_date"].to_list()]

    def record_screen_run(
        self,
        run_id: str,
        strategy_id: str,
        target_date: str,
        hit_count: int,
        params_json: str,
    ) -> None:
        """将单次选股扫描记录写入 DuckDB screen_history / Record a screening run into DuckDB screen_history."""
        now_iso = dt.datetime.now().isoformat(timespec="seconds")
        with self._lock:
            with duckdb.connect(str(self.duckdb_path)) as con:
                con.execute(
                    """
                    INSERT OR REPLACE INTO screen_history
                    (run_id, created_at, strategy_id, target_date, hit_count, params_json)
                    VALUES (?, ?, ?, ?, ?, ?)
                    """,
                    [run_id, now_iso, strategy_id, target_date, hit_count, params_json],
                )

    @staticmethod
    def _row_to_preset_dict(row: tuple[Any, ...]) -> dict[str, Any]:
        """将 strategy_presets 表行元组解析为字典 / Convert a strategy_presets row tuple into a dictionary."""
        preset_name, strategy_id, name, description, universe_json, params_json, updated_at = row
        return {
            "preset_name": preset_name,
            "strategy_id": strategy_id,
            "name": name,
            "description": description or "",
            "universe": json.loads(universe_json or "{}"),
            "params": json.loads(params_json or "{}"),
            "updated_at": updated_at or "",
        }

    def list_strategy_presets(self) -> list[dict[str, Any]]:
        """列出所有已保存的策略调参预设 / List all saved strategy parameter presets."""
        with self._lock:
            with duckdb.connect(str(self.duckdb_path)) as con:
                rows = con.execute(
                    """
                    SELECT preset_name, strategy_id, name, description, universe_json, params_json, updated_at
                    FROM strategy_presets
                    ORDER BY preset_name
                    """
                ).fetchall()
        return [self._row_to_preset_dict(r) for r in rows]

    def get_strategy_preset(self, preset_name: str) -> dict[str, Any] | None:
        """按预设名称查询单个策略预设 / Fetch a single strategy preset by name."""
        with self._lock:
            with duckdb.connect(str(self.duckdb_path)) as con:
                row = con.execute(
                    """
                    SELECT preset_name, strategy_id, name, description, universe_json, params_json, updated_at
                    FROM strategy_presets
                    WHERE preset_name = ?
                    """,
                    [preset_name],
                ).fetchone()
        return self._row_to_preset_dict(row) if row is not None else None

    def upsert_strategy_preset(
        self,
        preset_name: str,
        strategy_id: str,
        name: str,
        description: str,
        universe: dict[str, Any],
        params: dict[str, Any],
    ) -> dict[str, Any]:
        """新增或更新策略调参预设 / Insert or update a strategy parameter preset."""
        now_iso = dt.datetime.now().isoformat(timespec="seconds")
        universe_json = json.dumps(universe, ensure_ascii=False)
        params_json = json.dumps(params, ensure_ascii=False)
        with self._lock:
            with duckdb.connect(str(self.duckdb_path)) as con:
                con.execute(
                    """
                    INSERT OR REPLACE INTO strategy_presets
                    (preset_name, strategy_id, name, description, universe_json, params_json, updated_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?)
                    """,
                    [preset_name, strategy_id, name, description, universe_json, params_json, now_iso],
                )
        return {
            "preset_name": preset_name,
            "strategy_id": strategy_id,
            "name": name,
            "description": description,
            "universe": universe,
            "params": params,
            "updated_at": now_iso,
        }

    def delete_strategy_preset(self, preset_name: str) -> bool:
        """按名称删除策略预设 / Delete a strategy preset by name."""
        with self._lock:
            with duckdb.connect(str(self.duckdb_path)) as con:
                exists = con.execute(
                    "SELECT 1 FROM strategy_presets WHERE preset_name = ?",
                    [preset_name],
                ).fetchone()
                if exists is None:
                    return False
                con.execute(
                    "DELETE FROM strategy_presets WHERE preset_name = ?",
                    [preset_name],
                )
                return True

    def replace_snapshot_data(
        self,
        stocks_df: pl.DataFrame,
        bars_df: pl.DataFrame,
        source_map: dict[str, str] | None = None,
        commodities_df: pl.DataFrame | None = None,
        commodity_bars_df: pl.DataFrame | None = None,
        commodity_source_map: dict[str, str] | None = None,
    ) -> dict[str, Any]:
        """原子替换本地股票/行情 Parquet 并重建同步状态（保留预设、历史记录与未打包商品数据） / Atomically replace local stocks/bars Parquet and rebuild sync_state (preserving presets, history & unbundled commodities)."""
        with self._lock:
            norm_stocks = self._cast_stocks_df(stocks_df)
            if not norm_stocks.is_empty():
                norm_stocks = norm_stocks.unique(subset=["symbol"], keep="last").sort("symbol")
                self._atomic_write_parquet(norm_stocks, self.stocks_path)

            norm_bars = self._cast_bars_df(bars_df)
            if not norm_bars.is_empty():
                norm_bars = norm_bars.unique(
                    subset=["symbol", "trade_date"], keep="last"
                ).sort(["symbol", "trade_date"])
                self._atomic_write_parquet(norm_bars, self.bars_path)

                stats = (
                    norm_bars.group_by("symbol")
                    .agg(
                        pl.col("trade_date").min().alias("min_date"),
                        pl.col("trade_date").max().alias("max_date"),
                        pl.len().cast(pl.Int32).alias("bar_count"),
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
                        src_lookup.get(r["symbol"], "snapshot"),
                        now_iso,
                    )
                    for r in stats.iter_rows(named=True)
                ]
            else:
                rows = []

            with duckdb.connect(str(self.duckdb_path)) as con:
                con.execute("DELETE FROM sync_state")
                if rows:
                    con.executemany(
                        """
                        INSERT INTO sync_state
                        (symbol, min_date, max_date, bar_count, source, updated_at)
                        VALUES (?, ?, ?, ?, ?, ?)
                        """,
                        rows,
                    )

            if commodities_df is not None and not commodities_df.is_empty():
                norm_comm = self._cast_commodities_df(commodities_df).unique(
                    subset=["symbol"], keep="last"
                ).sort("symbol")
                self._atomic_write_parquet(norm_comm, self.commodities_path)

            if commodity_bars_df is not None:
                norm_cbars = self._cast_commodity_bars_df(commodity_bars_df)
                if not norm_cbars.is_empty():
                    norm_cbars = norm_cbars.unique(
                        subset=["symbol", "trade_date"], keep="last"
                    ).sort(["symbol", "trade_date"])
                self._atomic_write_parquet(norm_cbars, self.commodity_bars_path)
                self._rebuild_commodity_sync_state(
                    norm_cbars, source_map=commodity_source_map
                )

        return self.get_storage_summary()

    def get_storage_summary(self) -> dict[str, Any]:
        """统计本地股票元数据、已同步标的数、总 K 线数与文件体积 / Summarize local stock metadata, synced count, total bars, and file size."""
        stocks_df = self.load_stocks()
        total_meta_stocks = stocks_df.height
        board_counts: dict[str, int] = {}
        if total_meta_stocks > 0:
            for row in stocks_df.group_by("board").len().iter_rows(named=True):
                board_counts[row["board"]] = int(row["len"])

        with self._lock:
            if not self.bars_path.exists():
                return {
                    "total_meta_stocks": total_meta_stocks,
                    "synced_stocks": 0,
                    "total_bars": 0,
                    "min_date": None,
                    "max_date": None,
                    "board_counts": board_counts,
                    "bars_file_mb": 0.0,
                }
            agg = (
                pl.scan_parquet(self.bars_path)
                .select(
                    pl.col("symbol").n_unique().alias("synced_stocks"),
                    pl.len().alias("total_bars"),
                    pl.col("trade_date").min().alias("min_date"),
                    pl.col("trade_date").max().alias("max_date"),
                )
                .collect()
                .row(0, named=True)
            )
            file_mb = round(self.bars_path.stat().st_size / (1024 * 1024), 2)
            return {
                "total_meta_stocks": total_meta_stocks,
                "synced_stocks": int(agg["synced_stocks"] or 0),
                "total_bars": int(agg["total_bars"] or 0),
                "min_date": agg["min_date"].isoformat() if agg["min_date"] else None,
                "max_date": agg["max_date"].isoformat() if agg["max_date"] else None,
                "board_counts": board_counts,
                "bars_file_mb": file_mb,
            }

    def build_strategy_context(self) -> StrategyContext:
        """组装跨资产时点对齐的大宗商品、估值与指数上下文供选股使用 / Assemble optional point-in-time commodity, valuation, and index context for screening."""
        if not self.commodities_path.exists():
            self.ensure_commodity_baseline()
        return StrategyContext(
            commodity_bars=self.load_commodity_bars(),
            commodity_stock_map=self.load_commodity_stock_map_df(),
            commodities_meta=self.load_commodities(),
            spread_recipes=self.list_spread_recipes(),
            valuation_bars=self.load_valuation_bars(),
            index_bars=self.load_index_bars(),
        )
