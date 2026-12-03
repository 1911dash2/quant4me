"""行情数据清洗校验与本地仓库质量审计工具 / Bar data cleaning, validation, and local repository quality auditing utilities."""

from __future__ import annotations

import datetime as dt
from typing import TYPE_CHECKING, Any

import polars as pl

if TYPE_CHECKING:
    from quant4me.storage.repository import MarketRepository


def validate_bars_df(df: pl.DataFrame) -> pl.DataFrame:
    """在写入仓库前清洗并校验归一化 OHLCV 日线数据 / Clean and validate normalized OHLCV bars before repository persistence."""
    if df.is_empty():
        return df

    cleaned = (
        df.filter(
            pl.col("symbol").is_not_null()
            & pl.col("trade_date").is_not_null()
            & pl.col("close").is_finite()
            & pl.col("open").is_finite()
            & pl.col("high").is_finite()
            & pl.col("low").is_finite()
            & pl.col("volume").is_finite()
            & (pl.col("close") > 0)
            & (pl.col("open") > 0)
            & (pl.col("high") > 0)
            & (pl.col("low") > 0)
            & (pl.col("volume") >= 0)
            & (pl.col("amount") >= 0)
            & (pl.col("high") >= pl.col("low"))
        )
        .with_columns(
            pl.max_horizontal(["high", "open", "close"]).alias("high"),
            pl.min_horizontal(["low", "open", "close"]).alias("low"),
        )
        .unique(subset=["symbol", "trade_date"], keep="last")
        .sort(["symbol", "trade_date"])
    )
    return cleaned


def audit_repository_quality(repo: MarketRepository) -> dict[str, Any]:
    """审计本地行情仓库中的模拟种子数据、截断序列、OHLC 异常与涨跌幅偏差 / Audit local repository for fake seed data, truncated bars, OHLC anomalies, and pct_chg mismatches."""
    stocks_df = repo.load_stocks()
    bars_df = repo.load_bars()
    state_map = repo.get_sync_state_map()

    total_stocks = len(state_map)
    total_bars = bars_df.height

    seed_symbols = [
        sym
        for sym, info in state_map.items()
        if info.get("source") == "seed" or sym.startswith("999")
    ]
    if "830799.BJ" in state_map and "830799.BJ" not in seed_symbols:
        # 清理前遗留的旧版种子标的代码 / Old pre-cleanup seed symbol
        seed_symbols.append("830799.BJ")

    recent_ipo_cutoff = (dt.date.today() - dt.timedelta(days=20)).isoformat()
    list_date_map: dict[str, str | None] = {}
    if not stocks_df.is_empty():
        for r in stocks_df.select(["symbol", "list_date"]).iter_rows(named=True):
            list_date_map[r["symbol"]] = r["list_date"]

    truncated_symbols: list[dict[str, Any]] = []
    for sym, info in state_map.items():
        bc = int(info.get("bar_count") or 0)
        if bc <= 5 and sym not in seed_symbols:
            ld = list_date_map.get(sym)
            if not ld or ld < recent_ipo_cutoff:
                truncated_symbols.append(
                    {
                        "symbol": sym,
                        "bar_count": bc,
                        "source": info.get("source"),
                        "max_date": info.get("max_date"),
                    }
                )

    ohlc_anomalies = 0
    pct_chg_anomalies = 0
    source_breakdown: dict[str, int] = {}
    for info in state_map.values():
        src = str(info.get("source") or "unknown")
        source_breakdown[src] = source_breakdown.get(src, 0) + 1

    if not bars_df.is_empty():
        ohlc_anomalies = bars_df.filter(
            (pl.col("high") < pl.col("low"))
            | (pl.col("close") <= 0)
            | (pl.col("volume") < 0)
        ).height

        active = bars_df.filter(
            (~pl.col("is_suspended"))
            & (pl.col("volume") > 0)
            & (pl.col("pre_close") > 0)
        )
        if not active.is_empty():
            pct_chg_anomalies = active.filter(
                (
                    ((pl.col("close") / pl.col("pre_close") - 1.0) * 100.0)
                    - pl.col("pct_chg")
                ).abs()
                > 0.35
            ).height

    return {
        "total_stocks": total_stocks,
        "total_bars": total_bars,
        "seed_stocks": len(seed_symbols),
        "seed_symbols": sorted(seed_symbols),
        "truncated_count": len(truncated_symbols),
        "truncated_symbols": truncated_symbols[:30],
        "ohlc_anomalies": int(ohlc_anomalies),
        "pct_chg_anomalies": int(pct_chg_anomalies),
        "source_breakdown": source_breakdown,
        "is_clean": (
            len(seed_symbols) == 0
            and len(truncated_symbols) == 0
            and ohlc_anomalies == 0
        ),
    }
