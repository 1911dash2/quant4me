"""
存储仓库基础类与原子文件/DuckDB 初始化底座 / Base repository class providing directory setup, DuckDB initialization, and atomic Parquet writes.
"""

from __future__ import annotations

import os
import threading
from pathlib import Path
from typing import Any

import duckdb
import polars as pl


class StorageBase:
    """存储仓库基础设施底座，负责路径初始化、线程锁、DuckDB 建表及原子写盘 / Base storage class managing paths, RLock, DuckDB DDL, and atomic Parquet I/O."""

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

    def default_snapshot_path(self) -> Path:
        """返回默认行情快照归档文件路径 / Return the default snapshot archive file path."""
        return self.data_dir / "snapshots" / "quant4me-data-snapshot.tar.gz"
