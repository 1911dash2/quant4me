from __future__ import annotations

import polars as pl


def with_volume_ma(
    df: pl.DataFrame,
    metric: str = "volume",
    windows: tuple[int, ...] = (5, 10, 20),
) -> pl.DataFrame:
    """Add per-symbol rolling mean columns for the chosen volume metric."""
    exprs = [
        pl.col(metric)
        .rolling_mean(window_size=w)
        .over("symbol")
        .alias(f"{metric}_ma{w}")
        for w in windows
    ]
    return df.with_columns(exprs)


def volume_to_ma_expr(metric: str = "volume", window: int = 5) -> pl.Expr:
    ma_col = f"{metric}_ma{window}"
    return pl.when(pl.col(ma_col) > 0).then(pl.col(metric) / pl.col(ma_col)).otherwise(None)
