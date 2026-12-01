from __future__ import annotations

import datetime as dt
import json
import os
import threading
from pathlib import Path
from typing import Any

import duckdb
import polars as pl

from quant4me.core.models import BOARD_LABELS, normalize_symbol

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


class MarketRepository:
    """Embedded DuckDB + Parquet repository for A-share metadata, bars, and signal history."""

    def __init__(self, data_dir: str | Path) -> None:
        self.data_dir = Path(data_dir)
        self.meta_dir = self.data_dir / "meta"
        self.daily_dir = self.data_dir / "daily"
        self.stocks_path = self.meta_dir / "stocks.parquet"
        self.bars_path = self.daily_dir / "bars.parquet"
        self.duckdb_path = self.data_dir / "quant4me.duckdb"
        self._lock = threading.RLock()
        self._ensure_dirs_and_tables()

    def _ensure_dirs_and_tables(self) -> None:
        self.meta_dir.mkdir(parents=True, exist_ok=True)
        self.daily_dir.mkdir(parents=True, exist_ok=True)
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

    @staticmethod
    def _atomic_write_parquet(df: pl.DataFrame, target: Path) -> None:
        tmp = target.with_suffix(".parquet.tmp")
        df.write_parquet(tmp)
        os.replace(tmp, target)

    @staticmethod
    def _cast_stocks_df(df: pl.DataFrame) -> pl.DataFrame:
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
        with self._lock:
            if not self.stocks_path.exists():
                return pl.DataFrame(schema=STOCKS_SCHEMA)
            return pl.read_parquet(self.stocks_path)

    def upsert_daily_bars(
        self,
        df: pl.DataFrame,
        source: str | dict[str, str] = "unknown",
    ) -> int:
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

            # Update sync_state for incoming symbols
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
        """Remove synthetic seed stocks and truncated/incomplete symbols from Parquet & DuckDB."""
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

            return {
                "removed_seed_symbols": len(seed_remove),
                "removed_truncated_symbols": len(truncated_remove),
                "removed_bars": int(removed_bars),
            }

    def load_bars(
        self,
        start_date: str | dt.date | None = None,
        end_date: str | dt.date | None = None,
        symbols: list[str] | None = None,
    ) -> pl.DataFrame:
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
        return {
            sym
            for sym, info in self.get_sync_state_map().items()
            if int(info.get("bar_count") or 0) > 0
        }

    def get_sync_state_map(self) -> dict[str, dict[str, Any]]:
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
        dates = self.list_trade_dates(limit=1)
        return dates[0] if dates else None

    def list_trade_dates(self, limit: int = 120) -> list[str]:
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
        limit: int = 160,
        adjust: str = "none",
    ) -> dict[str, Any]:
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
            return {"stock": stock_info, "adjust": adjust, "bars": []}

        df = df.sort("trade_date")

        # Compute MAs on full history before slicing window
        if adjust == "qfq":
            latest_adj = float(df["adj_factor"][-1] or 1.0)
            if latest_adj <= 0:
                latest_adj = 1.0
            factor_expr = pl.col("adj_factor") / pl.lit(latest_adj)
            df = df.with_columns(
                (pl.col("open") * factor_expr).round(2).alias("open"),
                (pl.col("high") * factor_expr).round(2).alias("high"),
                (pl.col("low") * factor_expr).round(2).alias("low"),
                (pl.col("close") * factor_expr).round(2).alias("close"),
            )

        df = df.with_columns(
            pl.col("close").rolling_mean(window_size=5).round(2).alias("ma5"),
            pl.col("close").rolling_mean(window_size=10).round(2).alias("ma10"),
            pl.col("close").rolling_mean(window_size=20).round(2).alias("ma20"),
            pl.col("close").rolling_mean(window_size=60).round(2).alias("ma60"),
        )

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
                    "ma5": float(row["ma5"]) if row["ma5"] is not None else None,
                    "ma10": float(row["ma10"]) if row["ma10"] is not None else None,
                    "ma20": float(row["ma20"]) if row["ma20"] is not None else None,
                    "ma60": float(row["ma60"]) if row["ma60"] is not None else None,
                }
            )
        return {"stock": stock_info, "adjust": adjust, "bars": bars}

    def default_snapshot_path(self) -> Path:
        return self.data_dir / "snapshots" / "quant4me-data-snapshot.tar.gz"

    def replace_snapshot_data(
        self,
        stocks_df: pl.DataFrame,
        bars_df: pl.DataFrame,
        source_map: dict[str, str] | None = None,
    ) -> dict[str, Any]:
        """Atomically replace local stocks/bars Parquet and rebuild sync_state (preserving presets & history)."""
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

        return self.get_storage_summary()

    def get_storage_summary(self) -> dict[str, Any]:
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
