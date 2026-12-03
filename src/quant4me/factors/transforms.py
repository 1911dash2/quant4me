"""派生比率、趋势斜率、时序分位数与截面标准化/排序变换因子模块 / Derived ratios, trend slopes, time-series percentiles, and cross-sectional rank/z-score transform factor module."""

from __future__ import annotations

from typing import Sequence

import polars as pl

from quant4me.core.indicators import with_macd_cols
from quant4me.factors.technical import ensure_qfq_price_cols, ma_expr, ret_n_expr
from quant4me.factors.timeseries import volatility_n_expr


def bias_n_expr(window: int = 20, price_col: str = "close") -> pl.Expr:
    """计算价格相对其N日均线的乖离率百分比表达式 / Percentage deviation of price from its N-day moving average."""
    ma = ma_expr(field=price_col, window=window)
    return (
        pl.when(ma > 1e-9)
        .then((pl.col(price_col).cast(pl.Float64) / ma - 1.0) * 100.0)
        .otherwise(None)
    )


def with_ma_bias(
    df: pl.DataFrame,
    windows: tuple[int, ...] = (5, 20, 60),
    price_col: str = "close",
) -> pl.DataFrame:
    """为多周期均线批量计算并附加乖离率（BIAS）列 / Compute and attach moving-average bias (BIAS) columns for multiple windows."""
    exprs: list[pl.Expr] = []
    for w in windows:
        ma_col = f"ma{w}"
        if ma_col in df.columns:
            exprs.append(
                pl.when(pl.col(ma_col) > 1e-9)
                .then((pl.col(price_col).cast(pl.Float64) / pl.col(ma_col) - 1.0) * 100.0)
                .otherwise(None)
                .alias(f"bias_{w}")
            )
        else:
            exprs.append(bias_n_expr(window=w, price_col=price_col).alias(f"bias_{w}"))
    return df.with_columns(exprs)


def with_ts_diff(df: pl.DataFrame, cols: Sequence[str], lag: int = 1) -> pl.DataFrame:
    """按标的计算指定列与lag日前的时序一阶差分 / Compute per-symbol time-series difference over `lag` periods for specified columns."""
    exprs = [
        (pl.col(c).cast(pl.Float64) - pl.col(c).cast(pl.Float64).shift(lag).over("symbol")).alias(
            f"{c}_diff{lag}"
        )
        for c in cols
        if c in df.columns
    ]
    return df.with_columns(exprs) if exprs else df


def with_ts_slope_pct(df: pl.DataFrame, cols: Sequence[str], lag: int = 5) -> pl.DataFrame:
    """按标的计算指定列相对lag日前的百分比变化斜率 / Compute per-symbol percentage change slope over `lag` periods for specified columns."""
    exprs = [
        pl.when(pl.col(c).cast(pl.Float64).shift(lag).over("symbol").abs() > 1e-9)
        .then(
            (
                pl.col(c).cast(pl.Float64) / pl.col(c).cast(pl.Float64).shift(lag).over("symbol")
                - 1.0
            )
            * 100.0
        )
        .otherwise(None)
        .alias(f"{c}_slope{lag}")
        for c in cols
        if c in df.columns
    ]
    return df.with_columns(exprs) if exprs else df


def with_ts_pctile(df: pl.DataFrame, cols: Sequence[str], window: int = 60) -> pl.DataFrame:
    """按标的计算指定列在滚动窗口内的位置分位数（0~100）/ Compute per-symbol rolling min-max percentile in [0, 100] over `window`."""
    out = df
    for c in cols:
        if c not in out.columns:
            continue
        rmin = f"_tmp_rmin_{c}_{window}"
        rmax = f"_tmp_rmax_{c}_{window}"
        out = out.with_columns(
            [
                pl.col(c).cast(pl.Float64).rolling_min(window_size=window, min_samples=5).over("symbol").alias(rmin),
                pl.col(c).cast(pl.Float64).rolling_max(window_size=window, min_samples=5).over("symbol").alias(rmax),
            ]
        ).with_columns(
            pl.when((pl.col(rmax) - pl.col(rmin)) > 1e-9)
            .then((pl.col(c).cast(pl.Float64) - pl.col(rmin)) / (pl.col(rmax) - pl.col(rmin)) * 100.0)
            .otherwise(50.0)
            .alias(f"{c}_pctile_{window}")
        ).drop([rmin, rmax])
    return out


def with_cs_rank(
    df: pl.DataFrame,
    cols: Sequence[str],
    min_cross_section: int = 5,
) -> pl.DataFrame:
    """计算同交易日截面百分位排名（0~100，样本数不足min_cross_section时置空）/ Compute same-day cross-sectional percentile ranks in [0, 100] (null when universe < min_cross_section)."""
    valid_cols = [c for c in cols if c in df.columns]
    if not valid_cols or df.is_empty():
        return df

    out = df
    exprs: list[pl.Expr] = []
    for c in valid_cols:
        cnt = pl.col(c).count().over("trade_date")
        rnk = pl.col(c).rank(method="average").over("trade_date")
        exprs.append(
            pl.when((cnt >= min_cross_section) & pl.col(c).is_not_null())
            .then(
                pl.when(cnt > 1)
                .then((rnk - 1.0) / (cnt - 1.0) * 100.0)
                .otherwise(50.0)
            )
            .otherwise(None)
            .alias(f"{c}_cs_rank")
        )
    return out.with_columns(exprs)


def with_cs_zscore(
    df: pl.DataFrame,
    cols: Sequence[str],
    min_cross_section: int = 5,
    clip: float = 5.0,
) -> pl.DataFrame:
    """计算同交易日截面Z-Score标准化值并截断至[-clip, clip] / Compute same-day cross-sectional z-scores clipped to [-clip, clip]."""
    valid_cols = [c for c in cols if c in df.columns]
    if not valid_cols or df.is_empty():
        return df

    exprs: list[pl.Expr] = []
    for c in valid_cols:
        cnt = pl.col(c).count().over("trade_date")
        mu = pl.col(c).mean().over("trade_date")
        sd = pl.col(c).std().over("trade_date")
        exprs.append(
            pl.when((cnt >= min_cross_section) & pl.col(c).is_not_null() & (sd > 1e-9))
            .then(((pl.col(c) - mu) / sd).clip(-clip, clip))
            .otherwise(None)
            .alias(f"{c}_cs_z")
        )
    return df.with_columns(exprs)


def with_transform_factors(df: pl.DataFrame, adjust_prices: bool = True) -> pl.DataFrame:
    """附加派生比率、均线斜率、时序分位数与截面排名因子 / Attach derived ratios, trend slopes, time-series percentiles, and cross-sectional ranks."""
    if df.is_empty():
        return df

    out = df.sort(["symbol", "trade_date"])
    if "qfq_close" not in out.columns:
        out = ensure_qfq_price_cols(out, adjust_prices=adjust_prices)

    # 仅在缺失时补充前置依赖列 / Ensure prerequisite columns only if absent
    pre_exprs: list[pl.Expr] = []
    for w in (5, 20, 60):
        if f"ma{w}" not in out.columns:
            pre_exprs.append(ma_expr("qfq_close", w).alias(f"ma{w}"))
    if "ret_20d" not in out.columns:
        pre_exprs.append(ret_n_expr(20, price_col="qfq_close").alias("ret_20d"))
    if "volatility_20d" not in out.columns:
        pre_exprs.append(volatility_n_expr(20).alias("volatility_20d"))
    if "turnover_ma5" not in out.columns:
        pre_exprs.append(
            pl.col("turnover").cast(pl.Float64).rolling_mean(window_size=5, min_samples=1).over("symbol").alias("turnover_ma5")
        )
    if pre_exprs:
        out = out.with_columns(pre_exprs)

    if "macd_hist" not in out.columns:
        out = with_macd_cols(
            out,
            fast=12,
            slow=26,
            signal=9,
            price_col="qfq_close",
            dif_col="_tmp_tf_dif",
            dea_col="_tmp_tf_dea",
            hist_col="macd_hist",
        ).drop(["_tmp_tf_dif", "_tmp_tf_dea"])

    vol_f = pl.col("volume").cast(pl.Float64)
    vol_ma5 = vol_f.rolling_mean(window_size=5, min_samples=1).over("symbol")
    vol_ma20 = vol_f.rolling_mean(window_size=20, min_samples=1).over("symbol")

    out = with_ma_bias(out, windows=(5, 20, 60), price_col="qfq_close")
    out = with_ts_slope_pct(out, cols=("ma20",), lag=5)
    out = with_ts_diff(out, cols=("macd_hist",), lag=1)
    out = out.with_columns(
        [
            pl.when(vol_ma5 > 0).then(vol_f / vol_ma5).otherwise(None).alias("vol_ratio_5"),
            pl.when(vol_ma20 > 0).then(vol_f / vol_ma20).otherwise(None).alias("vol_ratio_20"),
        ]
    )
    out = with_ts_pctile(out, cols=("qfq_close",), window=60)
    if "qfq_close_pctile_60" in out.columns:
        out = out.rename({"qfq_close_pctile_60": "close_pctile_60"})
    out = with_cs_rank(out, cols=("ret_20d", "volatility_20d", "turnover_ma5"))
    return out
