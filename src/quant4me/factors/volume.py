"""成交量均线与量比基础因子模块 / Basic volume moving average and volume ratio factor module."""

from __future__ import annotations

import polars as pl


def with_volume_ma(
    df: pl.DataFrame,
    metric: str = "volume",
    windows: tuple[int, ...] = (5, 10, 20),
) -> pl.DataFrame:
    """为指定成交量指标添加按标的分组的滚动均值列 / Add per-symbol rolling mean columns for the chosen volume metric."""
    exprs = [
        pl.col(metric)
        .rolling_mean(window_size=w)
        .over("symbol")
        .alias(f"{metric}_ma{w}")
        for w in windows
    ]
    return df.with_columns(exprs)


def volume_to_ma_expr(metric: str = "volume", window: int = 5) -> pl.Expr:
    """计算成交量相对其滚动均线的比值表达式 / Expression for volume ratio relative to its rolling moving average."""
    ma_col = f"{metric}_ma{window}"
    return pl.when(pl.col(ma_col) > 0).then(pl.col(metric) / pl.col(ma_col)).otherwise(None)
