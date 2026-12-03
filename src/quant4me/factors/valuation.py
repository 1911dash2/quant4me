"""时点（PIT）估值因子异步对齐与特征附加模块 / Point-in-time (PIT) valuation factor as-of alignment module."""

from __future__ import annotations

import polars as pl

VALUATION_FEATURE_COLS: tuple[str, ...] = (
    "pe_ttm",
    "pb_mrq",
    "ps_ttm",
    "pcf_ttm",
    "total_mv",
    "circ_mv",
)


def attach_valuation_features_asof(
    stock_bars_df: pl.DataFrame,
    valuation_bars_df: pl.DataFrame | None,
    max_stale_days: int = 15,
) -> pl.DataFrame:
    """通过向后 as-of 连接将时点估值字段附加到股票行情上（零未来函数）/ Attach point-in-time valuation fields onto stock bars via backward join_asof (zero lookahead)."""
    if stock_bars_df.is_empty():
        return stock_bars_df

    if valuation_bars_df is None or valuation_bars_df.is_empty():
        return stock_bars_df.with_columns(
            [pl.lit(None).cast(pl.Float64).alias(c) for c in VALUATION_FEATURE_COLS]
        )

    val_prep = (
        valuation_bars_df.select(
            [
                pl.col("symbol").cast(pl.Utf8),
                pl.col("trade_date").cast(pl.Date).alias("_val_date"),
                *[pl.col(c).cast(pl.Float64) for c in VALUATION_FEATURE_COLS],
            ]
        )
        .unique(subset=["symbol", "_val_date"], keep="last")
        .sort(["_val_date", "symbol"])
    )

    # 先按 trade_date 排序，使 Polars join_asof 能在每个标的分组内干净地校验有序性 / Sort by trade_date first so Polars join_asof verifies sortedness cleanly within each symbol group
    base = stock_bars_df.drop([c for c in VALUATION_FEATURE_COLS if c in stock_bars_df.columns])
    base = base.sort(["trade_date", "symbol"])

    joined = base.join_asof(
        val_prep,
        left_on="trade_date",
        right_on="_val_date",
        by="symbol",
        strategy="backward",
        check_sortedness=False,
    ).sort(["symbol", "trade_date"])

    stale_expr = (pl.col("trade_date") - pl.col("_val_date")).dt.total_days()
    fresh = pl.col("_val_date").is_not_null() & (stale_expr <= max_stale_days)

    return joined.with_columns(
        [
            pl.when(fresh).then(pl.col(c)).otherwise(None).cast(pl.Float64).alias(c)
            for c in VALUATION_FEATURE_COLS
        ]
    ).drop("_val_date")
