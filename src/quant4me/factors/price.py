from __future__ import annotations

import polars as pl


def with_price_ma(
    df: pl.DataFrame,
    windows: tuple[int, ...] = (5, 10, 20, 60),
) -> pl.DataFrame:
    """Add per-symbol closing moving averages."""
    exprs = [
        pl.col("close")
        .rolling_mean(window_size=w)
        .over("symbol")
        .alias(f"ma{w}")
        for w in windows
    ]
    return df.with_columns(exprs)


def amplitude_pct_expr() -> pl.Expr:
    return (
        pl.when(pl.col("pre_close") > 0)
        .then((pl.col("high") - pl.col("low")) / pl.col("pre_close") * 100.0)
        .otherwise(0.0)
    )
