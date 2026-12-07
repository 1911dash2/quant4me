"""
股票领域存储 Mixin 模块 / Stock domain storage mixin module.

提供股票元数据、日线 K 线、复权与多周期重采样看盘序列、估值指标及市场指数的读写与状态同步 /
Provides read/write and sync-state operations for stock metadata, daily bars, QFQ/multi-period K-lines, valuations, and market indices.
"""

from __future__ import annotations

import datetime as dt
import math
import threading
from pathlib import Path
from typing import TYPE_CHECKING, Any

import duckdb
import polars as pl

from quant4me.core.indicators import with_kline_chart_indicators
from quant4me.core.models import BOARD_LABELS, KlinePeriod, normalize_symbol
from quant4me.core.resample import resample_stock_bars_df, sanitize_bars_adj_factor
from quant4me.storage.schemas import (
    BARS_SCHEMA,
    INDEX_BARS_SCHEMA,
    STOCKS_SCHEMA,
    VALUATION_SCHEMA,
)


class StockStorageMixin:
    """股票、估值与市场指数领域的 Parquet + DuckDB 存储 Mixin / Storage mixin for stocks, valuation bars, and index bars."""

    if TYPE_CHECKING:
        # 静态类型检查占位声明，运行期由 StorageBase 提供 / Static type stubs provided by StorageBase at runtime
        _lock: threading.RLock
        stocks_path: Path
        bars_path: Path
        valuation_path: Path
        index_bars_path: Path
        duckdb_path: Path

        @staticmethod
        def _atomic_write_parquet(df: pl.DataFrame, target: Path) -> None: ...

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
            touched_symbols = incoming.select("symbol").unique().to_series().to_list()
            if touched_symbols:
                # 仅对本次触及标的执行复权连续性缝合，避免跨源增量拼接产生虚假断层 / Sanitize adj_factor for touched symbols to align cross-source seams
                touched_df = sanitize_bars_adj_factor(
                    merged.filter(pl.col("symbol").is_in(touched_symbols))
                )
                untouched_df = merged.filter(~pl.col("symbol").is_in(touched_symbols))
                merged = (
                    pl.concat([untouched_df, touched_df], how="vertical")
                    if not untouched_df.is_empty()
                    else touched_df
                ).sort(["symbol", "trade_date"])

            self._atomic_write_parquet(merged, self.bars_path)

            # 更新写入标的对应的同步状态表 / Update sync_state for incoming symbols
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
