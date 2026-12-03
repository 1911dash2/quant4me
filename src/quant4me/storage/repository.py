"""基于 DuckDB 与 Parquet 的本地行情、元数据、大宗商品及预设仓库模块 / Embedded DuckDB + Parquet repository module for market data, metadata, commodities, and presets."""

from __future__ import annotations

import datetime as dt
import json
import math
import os
import threading
from pathlib import Path
from typing import Any

import duckdb
import polars as pl
import yaml

from quant4me.core.indicators import with_kline_chart_indicators
from quant4me.core.models import (
    BOARD_LABELS,
    CommodityStockLink,
    KlinePeriod,
    SpreadLeg,
    SpreadRecipe,
    StrategyContext,
    normalize_commodity_symbol,
    normalize_symbol,
)
from quant4me.core.resample import resample_stock_bars_df

STOCKS_SCHEMA: dict[str, pl.DataType] = {
    "symbol": pl.Utf8,
    "code": pl.Utf8,
    "name": pl.Utf8,
    "board": pl.Utf8,
    "list_date": pl.Utf8,
    "is_st": pl.Boolean,
    "updated_at": pl.Utf8,
}

BARS_SCHEMA: dict[str, pl.DataType] = {
    "symbol": pl.Utf8,
    "trade_date": pl.Date,
    "open": pl.Float64,
    "high": pl.Float64,
    "low": pl.Float64,
    "close": pl.Float64,
    "pre_close": pl.Float64,
    "pct_chg": pl.Float64,
    "volume": pl.Float64,
    "amount": pl.Float64,
    "turnover": pl.Float64,
    "adj_factor": pl.Float64,
    "is_suspended": pl.Boolean,
}

COMMODITIES_SCHEMA: dict[str, pl.DataType] = {
    "symbol": pl.Utf8,
    "code": pl.Utf8,
    "name": pl.Utf8,
    "category": pl.Utf8,
    "asset_type": pl.Utf8,
    "unit": pl.Utf8,
    "freq": pl.Utf8,
    "em_code": pl.Utf8,
    "sina_fut": pl.Utf8,
    "sunsirs_code": pl.Utf8,
    "updated_at": pl.Utf8,
}

COMMODITY_BARS_SCHEMA: dict[str, pl.DataType] = {
    "symbol": pl.Utf8,
    "trade_date": pl.Date,
    "price": pl.Float64,
    "ref_futures_price": pl.Float64,
    "basis": pl.Float64,
    "basis_rate": pl.Float64,
    "open": pl.Float64,
    "high": pl.Float64,
    "low": pl.Float64,
    "volume": pl.Float64,
    "open_interest": pl.Float64,
    "pct_chg": pl.Float64,
    "source": pl.Utf8,
}

VALUATION_SCHEMA: dict[str, pl.DataType] = {
    "symbol": pl.Utf8,
    "trade_date": pl.Date,
    "pe_ttm": pl.Float64,
    "pb_mrq": pl.Float64,
    "ps_ttm": pl.Float64,
    "pcf_ttm": pl.Float64,
    "total_mv": pl.Float64,
    "circ_mv": pl.Float64,
    "source": pl.Utf8,
}

INDEX_BARS_SCHEMA: dict[str, pl.DataType] = {
    "symbol": pl.Utf8,
    "name": pl.Utf8,
    "trade_date": pl.Date,
    "open": pl.Float64,
    "high": pl.Float64,
    "low": pl.Float64,
    "close": pl.Float64,
    "pct_chg": pl.Float64,
    "volume": pl.Float64,
    "amount": pl.Float64,
    "source": pl.Utf8,
}


class MarketRepository:
    """基于 DuckDB + Parquet 的 A 股元数据、行情 K 线与选股历史仓库 / Embedded DuckDB + Parquet repository for A-share metadata, bars, and signal history."""

    def __init__(self, data_dir: str | Path) -> None:
        """初始化仓库目录结构与 DuckDB 元数据表 / Initialize repository directory layout and DuckDB metadata tables."""
        self.data_dir = Path(data_dir)
        self.meta_dir = self.data_dir / "meta"
        self.daily_dir = self.data_dir / "daily"
        self.valuation_dir = self.data_dir / "valuation"
        self.stocks_path = self.meta_dir / "stocks.parquet"
        self.bars_path = self.daily_dir / "bars.parquet"
        self.valuation_path = self.valuation_dir / "valuation.parquet"
        self.index_bars_path = self.daily_dir / "index_bars.parquet"
        self.commodities_path = self.meta_dir / "commodities.parquet"
        self.commodity_bars_path = self.daily_dir / "commodity_bars.parquet"
        self.duckdb_path = self.data_dir / "quant4me.duckdb"
        self._lock = threading.RLock()
        self._runtime_cache: dict[str, Any] = {}
        self._ensure_dirs_and_tables()

    def bars_mtime_ns(self) -> int:
        """返回 bars.parquet 文件的纳秒级修改时间（用于缓存失效） / Return nanosecond mtime of bars.parquet for cache invalidation."""
        with self._lock:
            if not self.bars_path.exists():
                return 0
            return self.bars_path.stat().st_mtime_ns

    def _ensure_dirs_and_tables(self) -> None:
        """创建本地存储目录并初始化 DuckDB 同步状态与预设表 / Create local storage directories and initialize DuckDB sync/preset tables."""
        self.meta_dir.mkdir(parents=True, exist_ok=True)
        self.daily_dir.mkdir(parents=True, exist_ok=True)
        self.valuation_dir.mkdir(parents=True, exist_ok=True)
        with self._lock:
            with duckdb.connect(str(self.duckdb_path)) as con:
                con.execute(
                    """
                    CREATE TABLE IF NOT EXISTS sync_state (
                        symbol VARCHAR PRIMARY KEY,
                        min_date DATE,
                        max_date DATE,
                        bar_count INTEGER,
                        source VARCHAR,
                        updated_at VARCHAR
                    )
                    """
                )
                con.execute(
                    """
                    CREATE TABLE IF NOT EXISTS screen_history (
                        run_id VARCHAR PRIMARY KEY,
                        created_at VARCHAR,
                        strategy_id VARCHAR,
                        target_date VARCHAR,
                        hit_count INTEGER,
                        params_json VARCHAR
                    )
                    """
                )
                con.execute(
                    """
                    CREATE TABLE IF NOT EXISTS strategy_presets (
                        preset_name VARCHAR PRIMARY KEY,
                        strategy_id VARCHAR,
                        name VARCHAR,
                        description VARCHAR,
                        universe_json VARCHAR,
                        params_json VARCHAR,
                        updated_at VARCHAR
                    )
                    """
                )
                con.execute(
                    """
                    CREATE TABLE IF NOT EXISTS commodity_sync_state (
                        symbol VARCHAR PRIMARY KEY,
                        min_date DATE,
                        max_date DATE,
                        bar_count INTEGER,
                        source VARCHAR,
                        updated_at VARCHAR
                    )
                    """
                )
                con.execute(
                    """
                    CREATE TABLE IF NOT EXISTS commodity_stock_map (
                        commodity_symbol VARCHAR,
                        stock_symbol VARCHAR,
                        stock_name VARCHAR,
                        role VARCHAR,
                        direction VARCHAR,
                        weight DOUBLE,
                        note VARCHAR,
                        is_builtin BOOLEAN,
                        updated_at VARCHAR,
                        PRIMARY KEY (commodity_symbol, stock_symbol)
                    )
                    """
                )
                con.execute(
                    """
                    CREATE TABLE IF NOT EXISTS commodity_spread_recipes (
                        symbol VARCHAR PRIMARY KEY,
                        name VARCHAR,
                        category VARCHAR,
                        unit VARCHAR,
                        legs_json VARCHAR,
                        constant_offset DOUBLE,
                        max_stale_days INTEGER,
                        description VARCHAR,
                        is_builtin BOOLEAN,
                        updated_at VARCHAR
                    )
                    """
                )
                con.execute(
                    """
                    CREATE TABLE IF NOT EXISTS valuation_sync_state (
                        symbol VARCHAR PRIMARY KEY,
                        min_date DATE,
                        max_date DATE,
                        row_count INTEGER,
                        source VARCHAR,
                        updated_at VARCHAR
                    )
                    """
                )
                con.execute(
                    """
                    CREATE TABLE IF NOT EXISTS index_sync_state (
                        symbol VARCHAR PRIMARY KEY,
                        min_date DATE,
                        max_date DATE,
                        row_count INTEGER,
                        source VARCHAR,
                        updated_at VARCHAR
                    )
                    """
                )

    @staticmethod
    def _atomic_write_parquet(df: pl.DataFrame, target: Path) -> None:
        """通过临时文件原子替换写入 Parquet / Atomically write a Parquet file via temporary file replacement."""
        tmp = target.with_suffix(".parquet.tmp")
        df.write_parquet(tmp)
        os.replace(tmp, target)

    @staticmethod
    def _cast_stocks_df(df: pl.DataFrame) -> pl.DataFrame:
        """将股票元数据表规范化为 STOCKS_SCHEMA / Cast stock metadata DataFrame to STOCKS_SCHEMA."""
        if df.is_empty():
            return pl.DataFrame(schema=STOCKS_SCHEMA)
        now_iso = dt.datetime.now().isoformat(timespec="seconds")
        exprs: list[pl.Expr] = []
        for col, dtype in STOCKS_SCHEMA.items():
            if col in df.columns:
                exprs.append(pl.col(col).cast(dtype))
            elif col == "updated_at":
                exprs.append(pl.lit(now_iso).cast(dtype).alias(col))
            elif col == "is_st":
                exprs.append(pl.lit(False).cast(dtype).alias(col))
            else:
                exprs.append(pl.lit(None).cast(dtype).alias(col))
        return df.select(exprs)

    @staticmethod
    def _cast_bars_df(df: pl.DataFrame) -> pl.DataFrame:
        """将日线行情表规范化为 BARS_SCHEMA / Cast daily bars DataFrame to BARS_SCHEMA."""
        if df.is_empty():
            return pl.DataFrame(schema=BARS_SCHEMA)
        exprs: list[pl.Expr] = []
        for col, dtype in BARS_SCHEMA.items():
            if col in df.columns:
                if col == "trade_date" and df.schema[col] != pl.Date:
                    exprs.append(pl.col(col).cast(pl.Utf8).str.to_date("%Y-%m-%d").alias(col))
                else:
                    exprs.append(pl.col(col).cast(dtype))
            elif col == "adj_factor":
                exprs.append(pl.lit(1.0).cast(dtype).alias(col))
            elif col == "is_suspended":
                exprs.append((pl.col("volume").cast(pl.Float64) <= 0).cast(dtype).alias(col))
            else:
                exprs.append(pl.lit(0.0).cast(dtype).alias(col))
        return df.select(exprs)

    def upsert_stocks(self, df: pl.DataFrame) -> int:
        """合并写入股票基础元数据（按 symbol 去重保留最新） / Upsert stock metadata into Parquet (deduplicated by symbol)."""
        if df.is_empty():
            return 0
        incoming = self._cast_stocks_df(df)
        with self._lock:
            if self.stocks_path.exists():
                existing = pl.read_parquet(self.stocks_path)
                merged = pl.concat([existing, incoming], how="vertical")
            else:
                merged = incoming
            merged = merged.unique(subset=["symbol"], keep="last").sort("symbol")
            self._atomic_write_parquet(merged, self.stocks_path)
            return merged.height

    def load_stocks(self) -> pl.DataFrame:
        """读取全量股票基础元数据表 / Load the stock metadata DataFrame."""
        with self._lock:
            if not self.stocks_path.exists():
                return pl.DataFrame(schema=STOCKS_SCHEMA)
            return pl.read_parquet(self.stocks_path)

    def upsert_daily_bars(
        self,
        df: pl.DataFrame,
        source: str | dict[str, str] = "unknown",
    ) -> int:
        """合并写入个股日线行情并更新 DuckDB sync_state / Upsert daily stock bars into Parquet and update DuckDB sync_state."""
        if df.is_empty():
            return 0
        incoming = self._cast_bars_df(df)
        with self._lock:
            if self.bars_path.exists():
                existing = pl.read_parquet(self.bars_path)
                merged = pl.concat([existing, incoming], how="vertical")
            else:
                merged = incoming
            merged = merged.unique(subset=["symbol", "trade_date"], keep="last").sort(
                ["symbol", "trade_date"]
            )
            self._atomic_write_parquet(merged, self.bars_path)

            # 更新写入标的对应的同步状态表 / Update sync_state for incoming symbols
            touched_symbols = incoming.select("symbol").unique().to_series().to_list()
            stats = (
                merged.filter(pl.col("symbol").is_in(touched_symbols))
                .group_by("symbol")
                .agg(
                    pl.col("trade_date").min().alias("min_date"),
                    pl.col("trade_date").max().alias("max_date"),
                    pl.len().cast(pl.Int32).alias("bar_count"),
                )
            )
            now_iso = dt.datetime.now().isoformat(timespec="seconds")
            rows = [
                (
                    row["symbol"],
                    row["min_date"],
                    row["max_date"],
                    int(row["bar_count"]),
                    source.get(row["symbol"], "unknown")
                    if isinstance(source, dict)
                    else source,
                    now_iso,
                )
                for row in stats.iter_rows(named=True)
            ]
            with duckdb.connect(str(self.duckdb_path)) as con:
                con.executemany(
                    """
                    INSERT OR REPLACE INTO sync_state
                    (symbol, min_date, max_date, bar_count, source, updated_at)
                    VALUES (?, ?, ?, ?, ?, ?)
                    """,
                    rows,
                )
            return incoming.height

    def clean_invalid_and_seed_data(
        self,
        purge_seed: bool = True,
        purge_truncated_max_bars: int = 5,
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

            return {
                "removed_seed_symbols": len(seed_remove),
                "removed_truncated_symbols": len(truncated_remove),
                "removed_bars": int(removed_bars),
                "removed_seed_commodity_bars": int(removed_seed_commodity_bars),
            }

    def load_bars(
        self,
        start_date: str | dt.date | None = None,
        end_date: str | dt.date | None = None,
        symbols: list[str] | None = None,
    ) -> pl.DataFrame:
        """按日期区间与标的列表惰性扫描并读取日线行情 / Lazily scan and load daily stock bars filtered by date range and symbols."""
        with self._lock:
            if not self.bars_path.exists():
                return pl.DataFrame(schema=BARS_SCHEMA)
            lf = pl.scan_parquet(self.bars_path)
            if start_date is not None:
                sd = dt.date.fromisoformat(start_date) if isinstance(start_date, str) else start_date
                lf = lf.filter(pl.col("trade_date") >= pl.lit(sd))
            if end_date is not None:
                ed = dt.date.fromisoformat(end_date) if isinstance(end_date, str) else end_date
                lf = lf.filter(pl.col("trade_date") <= pl.lit(ed))
            if symbols:
                norm_syms = [normalize_symbol(s) for s in symbols]
                lf = lf.filter(pl.col("symbol").is_in(norm_syms))
            return lf.sort(["symbol", "trade_date"]).collect()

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

    def get_stock_kline(
        self,
        symbol: str,
        start_date: str | None = None,
        end_date: str | None = None,
        center_date: str | None = None,
        limit: int = 2500,
        adjust: str = "none",
        period: KlinePeriod = "day",
    ) -> dict[str, Any]:
        """获取单只股票带均线与技术指标的 K 线序列（支持复权与多周期重采样） / Fetch single-stock K-line bars with technical indicators (supports QFQ and multi-period resampling)."""
        norm = normalize_symbol(symbol)
        stocks_df = self.load_stocks()
        meta_row = stocks_df.filter(pl.col("symbol") == norm)
        stock_info: dict[str, Any]
        if meta_row.height > 0:
            r = meta_row.row(0, named=True)
            stock_info = {
                "symbol": r["symbol"],
                "code": r["code"],
                "name": r["name"],
                "board": r["board"],
                "board_label": BOARD_LABELS.get(r["board"], r["board"]),
                "is_st": bool(r["is_st"]),
                "list_date": r["list_date"],
            }
        else:
            code = norm.split(".", 1)[0]
            stock_info = {
                "symbol": norm,
                "code": code,
                "name": code,
                "board": "other",
                "board_label": "其他",
                "is_st": False,
                "list_date": None,
            }

        df = self.load_bars(symbols=[norm])
        if df.is_empty():
            return {"stock": stock_info, "adjust": adjust, "period": period, "bars": []}

        eff_adjust = "qfq" if adjust == "qfq" else "none"
        df = resample_stock_bars_df(df, period=period, adjust=eff_adjust)
        if df.is_empty():
            return {"stock": stock_info, "adjust": adjust, "period": period, "bars": []}

        df = with_kline_chart_indicators(df)

        if start_date:
            sd = dt.date.fromisoformat(start_date)
            df = df.filter(pl.col("trade_date") >= pl.lit(sd))
            if end_date:
                ed = dt.date.fromisoformat(end_date)
                df = df.filter(pl.col("trade_date") <= pl.lit(ed))
            if limit > 0 and df.height > limit:
                df = df.tail(limit)
        elif center_date:
            cd = dt.date.fromisoformat(center_date)
            dates = df["trade_date"].to_list()
            idx = 0
            for i, d in enumerate(dates):
                if d <= cd:
                    idx = i
            half = max(limit // 2, 20)
            start_idx = max(0, idx - int(half * 1.2))
            end_idx = min(len(dates), idx + int(half * 0.8) + 1)
            df = df.slice(start_idx, end_idx - start_idx)
        elif end_date:
            ed = dt.date.fromisoformat(end_date)
            df = df.filter(pl.col("trade_date") <= pl.lit(ed)).tail(limit)
        else:
            df = df.tail(limit)

        def _opt_round(val: Any, ndigits: int = 2) -> float | None:
            """对可选浮点值进行安全四舍五入，过滤 None 与 NaN / Safely round an optional float value, returning None for None or NaN."""
            if val is None:
                return None
            f = float(val)
            return None if math.isnan(f) else round(f, ndigits)

        bars = []
        for row in df.iter_rows(named=True):
            bars.append(
                {
                    "trade_date": row["trade_date"].isoformat(),
                    "open": round(float(row["open"]), 2),
                    "high": round(float(row["high"]), 2),
                    "low": round(float(row["low"]), 2),
                    "close": round(float(row["close"]), 2),
                    "pct_chg": round(float(row["pct_chg"]), 2),
                    "volume": round(float(row["volume"]), 2),
                    "amount": round(float(row["amount"]), 2),
                    "turnover": round(float(row["turnover"]), 2),
                    "is_suspended": bool(row["is_suspended"]),
                    "ma5": _opt_round(row.get("ma5")),
                    "ma10": _opt_round(row.get("ma10")),
                    "ma20": _opt_round(row.get("ma20")),
                    "ma60": _opt_round(row.get("ma60")),
                    "boll_mid": _opt_round(row.get("boll_mid")),
                    "boll_upper": _opt_round(row.get("boll_upper")),
                    "boll_lower": _opt_round(row.get("boll_lower")),
                    "macd_dif": _opt_round(row.get("macd_dif"), 3),
                    "macd_dea": _opt_round(row.get("macd_dea"), 3),
                    "macd_hist": _opt_round(row.get("macd_hist"), 3),
                    "rsi_6": _opt_round(row.get("rsi_6")),
                    "rsi_14": _opt_round(row.get("rsi_14")),
                    "kdj_k": _opt_round(row.get("kdj_k")),
                    "kdj_d": _opt_round(row.get("kdj_d")),
                    "kdj_j": _opt_round(row.get("kdj_j")),
                }
            )
        return {"stock": stock_info, "adjust": adjust, "period": period, "bars": bars}

    def default_snapshot_path(self) -> Path:
        """返回默认行情快照归档文件路径 / Return the default snapshot archive file path."""
        return self.data_dir / "snapshots" / "quant4me-data-snapshot.tar.gz"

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

    # ------------------------------------------------------------------
    # 大宗商品与化工品数据仓库方法（独立隔离表） / Commodity & chemical data repository methods (isolated tables)
    # ------------------------------------------------------------------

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

    @staticmethod
    def _cast_valuation_df(df: pl.DataFrame, default_source: str = "baostock") -> pl.DataFrame:
        """将个股估值指标表规范化为 VALUATION_SCHEMA / Cast stock valuation DataFrame to VALUATION_SCHEMA."""
        if df.is_empty():
            return pl.DataFrame(schema=VALUATION_SCHEMA)
        exprs: list[pl.Expr] = []
        for col, dtype in VALUATION_SCHEMA.items():
            if col in df.columns:
                if col == "trade_date" and df.schema[col] != pl.Date:
                    exprs.append(
                        pl.col(col)
                        .cast(pl.Utf8)
                        .str.slice(0, 10)
                        .str.to_date("%Y-%m-%d", strict=False)
                        .alias(col)
                    )
                else:
                    exprs.append(pl.col(col).cast(dtype))
            elif col == "source":
                exprs.append(pl.lit(default_source).cast(dtype).alias(col))
            else:
                exprs.append(pl.lit(None).cast(dtype).alias(col))
        return df.select(exprs).filter(pl.col("trade_date").is_not_null())

    def upsert_valuation_bars(self, df: pl.DataFrame, source: str = "baostock") -> int:
        """合并写入个股历史估值数据并更新 DuckDB valuation_sync_state / Upsert stock valuation bars into Parquet and update DuckDB valuation_sync_state."""
        if df.is_empty():
            return 0
        with self._lock:
            incoming = self._cast_valuation_df(df, default_source=source)
            if incoming.is_empty():
                return 0
            if self.valuation_path.exists():
                existing = self._cast_valuation_df(pl.read_parquet(self.valuation_path))
                merged = pl.concat([existing, incoming], how="vertical")
            else:
                merged = incoming
            merged = merged.unique(subset=["symbol", "trade_date"], keep="last").sort(
                ["symbol", "trade_date"]
            )
            self._atomic_write_parquet(merged, self.valuation_path)

            touched = incoming.select("symbol").unique().to_series().to_list()
            stats = (
                merged.filter(pl.col("symbol").is_in(touched))
                .group_by("symbol")
                .agg(
                    pl.col("trade_date").min().alias("min_date"),
                    pl.col("trade_date").max().alias("max_date"),
                    pl.len().cast(pl.Int32).alias("row_count"),
                    pl.col("source").last().alias("last_source"),
                )
            )
            now_iso = dt.datetime.now().isoformat(timespec="seconds")
            rows = [
                (
                    r["symbol"],
                    r["min_date"],
                    r["max_date"],
                    int(r["row_count"]),
                    r["last_source"] or source,
                    now_iso,
                )
                for r in stats.iter_rows(named=True)
            ]
            with duckdb.connect(str(self.duckdb_path)) as con:
                con.executemany(
                    """
                    INSERT OR REPLACE INTO valuation_sync_state
                    (symbol, min_date, max_date, row_count, source, updated_at)
                    VALUES (?, ?, ?, ?, ?, ?)
                    """,
                    rows,
                )
            return incoming.height

    def load_valuation_bars(
        self,
        start_date: str | dt.date | None = None,
        end_date: str | dt.date | None = None,
        symbols: list[str] | None = None,
    ) -> pl.DataFrame:
        """按日期区间与标的列表读取个股估值序列 / Load stock valuation bars filtered by date range and symbols."""
        with self._lock:
            if not self.valuation_path.exists():
                return pl.DataFrame(schema=VALUATION_SCHEMA)
            lf = pl.scan_parquet(self.valuation_path)
            if start_date is not None:
                sd = dt.date.fromisoformat(start_date) if isinstance(start_date, str) else start_date
                lf = lf.filter(pl.col("trade_date") >= pl.lit(sd))
            if end_date is not None:
                ed = dt.date.fromisoformat(end_date) if isinstance(end_date, str) else end_date
                lf = lf.filter(pl.col("trade_date") <= pl.lit(ed))
            if symbols:
                norm_syms = [normalize_symbol(s) for s in symbols]
                lf = lf.filter(pl.col("symbol").is_in(norm_syms))
            return lf.sort(["symbol", "trade_date"]).collect()

    def get_valuation_sync_state_map(self) -> dict[str, dict[str, Any]]:
        """获取个股估值数据的同步状态映射 / Return sync state mapping for stock valuation data."""
        with self._lock:
            with duckdb.connect(str(self.duckdb_path)) as con:
                rows = con.execute(
                    "SELECT symbol, min_date, max_date, row_count, source, updated_at FROM valuation_sync_state"
                ).fetchall()
            return {
                r[0]: {
                    "min_date": str(r[1]) if r[1] else None,
                    "max_date": str(r[2]) if r[2] else None,
                    "row_count": r[3],
                    "source": r[4],
                    "updated_at": r[5],
                }
                for r in rows
            }

    @staticmethod
    def _cast_index_bars_df(df: pl.DataFrame, default_source: str = "baostock") -> pl.DataFrame:
        """将指数日线表规范化为 INDEX_BARS_SCHEMA / Cast index bars DataFrame to INDEX_BARS_SCHEMA."""
        if df.is_empty():
            return pl.DataFrame(schema=INDEX_BARS_SCHEMA)
        exprs: list[pl.Expr] = []
        for col, dtype in INDEX_BARS_SCHEMA.items():
            if col in df.columns:
                if col == "trade_date" and df.schema[col] != pl.Date:
                    exprs.append(
                        pl.col(col)
                        .cast(pl.Utf8)
                        .str.slice(0, 10)
                        .str.to_date("%Y-%m-%d", strict=False)
                        .alias(col)
                    )
                else:
                    exprs.append(pl.col(col).cast(dtype))
            elif col == "source":
                exprs.append(pl.lit(default_source).cast(dtype).alias(col))
            elif col == "name":
                exprs.append(pl.lit("").cast(dtype).alias(col))
            else:
                exprs.append(pl.lit(0.0).cast(dtype).alias(col))
        return df.select(exprs).filter(pl.col("trade_date").is_not_null())

    def upsert_index_bars(self, df: pl.DataFrame, source: str = "baostock") -> int:
        """合并写入市场指数日线行情并更新 DuckDB index_sync_state / Upsert index daily bars into Parquet and update DuckDB index_sync_state."""
        if df.is_empty():
            return 0
        with self._lock:
            incoming = self._cast_index_bars_df(df, default_source=source)
            if incoming.is_empty():
                return 0
            if self.index_bars_path.exists():
                existing = self._cast_index_bars_df(pl.read_parquet(self.index_bars_path))
                merged = pl.concat([existing, incoming], how="vertical")
            else:
                merged = incoming
            merged = merged.unique(subset=["symbol", "trade_date"], keep="last").sort(
                ["symbol", "trade_date"]
            )
            self._atomic_write_parquet(merged, self.index_bars_path)

            touched = incoming.select("symbol").unique().to_series().to_list()
            stats = (
                merged.filter(pl.col("symbol").is_in(touched))
                .group_by("symbol")
                .agg(
                    pl.col("trade_date").min().alias("min_date"),
                    pl.col("trade_date").max().alias("max_date"),
                    pl.len().cast(pl.Int32).alias("row_count"),
                    pl.col("source").last().alias("last_source"),
                )
            )
            now_iso = dt.datetime.now().isoformat(timespec="seconds")
            rows = [
                (
                    r["symbol"],
                    r["min_date"],
                    r["max_date"],
                    int(r["row_count"]),
                    r["last_source"] or source,
                    now_iso,
                )
                for r in stats.iter_rows(named=True)
            ]
            with duckdb.connect(str(self.duckdb_path)) as con:
                con.executemany(
                    """
                    INSERT OR REPLACE INTO index_sync_state
                    (symbol, min_date, max_date, row_count, source, updated_at)
                    VALUES (?, ?, ?, ?, ?, ?)
                    """,
                    rows,
                )
            return incoming.height

    def load_index_bars(
        self,
        symbol: str | None = None,
        start_date: str | dt.date | None = None,
        end_date: str | dt.date | None = None,
    ) -> pl.DataFrame:
        """按指数代码与日期区间读取指数日线行情 / Load index daily bars filtered by symbol and date range."""
        with self._lock:
            if not self.index_bars_path.exists():
                return pl.DataFrame(schema=INDEX_BARS_SCHEMA)
            lf = pl.scan_parquet(self.index_bars_path)
            if symbol:
                lf = lf.filter(pl.col("symbol") == normalize_symbol(symbol))
            if start_date is not None:
                sd = dt.date.fromisoformat(start_date) if isinstance(start_date, str) else start_date
                lf = lf.filter(pl.col("trade_date") >= pl.lit(sd))
            if end_date is not None:
                ed = dt.date.fromisoformat(end_date) if isinstance(end_date, str) else end_date
                lf = lf.filter(pl.col("trade_date") <= pl.lit(ed))
            return lf.sort(["symbol", "trade_date"]).collect()

    def get_index_sync_state_map(self) -> dict[str, dict[str, Any]]:
        """获取指数行情的同步状态映射 / Return sync state mapping for index bars."""
        with self._lock:
            with duckdb.connect(str(self.duckdb_path)) as con:
                rows = con.execute(
                    "SELECT symbol, min_date, max_date, row_count, source, updated_at FROM index_sync_state"
                ).fetchall()
            return {
                r[0]: {
                    "min_date": str(r[1]) if r[1] else None,
                    "max_date": str(r[2]) if r[2] else None,
                    "row_count": r[3],
                    "source": r[4],
                    "updated_at": r[5],
                }
                for r in rows
            }

    def build_strategy_context(self) -> StrategyContext:
        """组装跨资产时点对齐的大宗商品、估值与指数上下文供选股使用 / Assemble optional point-in-time commodity, valuation, and index context for strategies."""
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
