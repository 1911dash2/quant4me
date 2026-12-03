"""时序动量、回撤、高阶矩、换手率变异与非流动性因子模块 / Time-series momentum, drawdown, higher moments, turnover CV, and illiquidity factor module."""

from __future__ import annotations

import polars as pl

from quant4me.factors.technical import ensure_qfq_price_cols, ret_n_expr


def volatility_n_expr(window: int = 20) -> pl.Expr:
    """计算N日涨跌幅滚动标准差（波动率）表达式 / Expression for N-day rolling standard deviation of daily returns (volatility)."""
    min_s = max(3, window // 2)
    return (
        pl.col("pct_chg")
        .cast(pl.Float64)
        .rolling_std(window_size=window, min_samples=min_s)
        .over("symbol")
    )


def ret_skew_n_expr(window: int = 20) -> pl.Expr:
    """计算N日收益率滚动偏度表达式 / Expression for N-day rolling skewness of daily returns."""
    min_s = max(5, window // 2)
    return (
        pl.col("pct_chg")
        .cast(pl.Float64)
        .rolling_skew(window_size=window, min_samples=min_s)
        .over("symbol")
        .fill_nan(None)
    )


def corr_close_vol_n_expr(window: int = 20, price_col: str = "close") -> pl.Expr:
    """计算N日量价滚动相关系数表达式 / Expression for N-day rolling correlation between price and volume."""
    min_s = max(5, window // 2)
    return (
        pl.rolling_corr(
            pl.col(price_col).cast(pl.Float64),
            pl.col("volume").cast(pl.Float64),
            window_size=window,
            min_samples=min_s,
        )
        .over("symbol")
        .fill_nan(None)
    )


def with_timeseries_factors(df: pl.DataFrame, adjust_prices: bool = True) -> pl.DataFrame:
    """附加多周期动量、最大回撤、收益率高阶矩、换手率变异系数与Amihud非流动性指标 / Attach multi-horizon momentum, drawdown, higher moments, turnover CV, and Amihud illiquidity."""
    if df.is_empty():
        return df

    out = df.sort(["symbol", "trade_date"])
    if "qfq_close" not in out.columns:
        out = ensure_qfq_price_cols(out, adjust_prices=adjust_prices)

    c = pl.col("qfq_close")
    h = pl.col("qfq_high")
    turn = pl.col("turnover").cast(pl.Float64)

    out = out.with_columns(
        [
            ret_n_expr(3, price_col="qfq_close").alias("ret_3d"),
            ret_n_expr(5, price_col="qfq_close").alias("ret_5d"),
            ret_n_expr(10, price_col="qfq_close").alias("ret_10d"),
            ret_n_expr(20, price_col="qfq_close").alias("ret_20d"),
            ret_n_expr(60, price_col="qfq_close").alias("ret_60d"),
            h.rolling_max(window_size=20, min_samples=1).over("symbol").alias("_tmp_hh20"),
            h.rolling_max(window_size=60, min_samples=1).over("symbol").alias("_tmp_hh60"),
            volatility_n_expr(10).alias("volatility_10d"),
            volatility_n_expr(20).alias("volatility_20d"),
            ret_skew_n_expr(20).alias("ret_skew_20d"),
            pl.col("pct_chg")
            .cast(pl.Float64)
            .rolling_kurtosis(window_size=20, min_samples=10)
            .over("symbol")
            .fill_nan(None)
            .alias("ret_kurt_20d"),
            corr_close_vol_n_expr(20, price_col="qfq_close").alias("corr_close_vol_20d"),
            turn.rolling_mean(window_size=5, min_samples=1).over("symbol").alias("turnover_ma5"),
            turn.rolling_mean(window_size=20, min_samples=3).over("symbol").alias("turnover_ma20"),
            turn.rolling_std(window_size=20, min_samples=5).over("symbol").alias("_tmp_turn_std20"),
            pl.when(pl.col("amount") > 0)
            .then(pl.col("pct_chg").cast(pl.Float64).abs() / (pl.col("amount").cast(pl.Float64) / 1e8))
            .otherwise(None)
            .alias("_tmp_amihud_1d"),
        ]
    ).with_columns(
        [
            pl.when(pl.col("_tmp_hh20") > 0)
            .then((c / pl.col("_tmp_hh20") - 1.0) * 100.0)
            .otherwise(0.0)
            .alias("drawdown_20d"),
            pl.when(pl.col("_tmp_hh60") > 0)
            .then((c / pl.col("_tmp_hh60") - 1.0) * 100.0)
            .otherwise(0.0)
            .alias("drawdown_60d"),
            pl.when(pl.col("turnover_ma20") > 1e-6)
            .then(pl.col("_tmp_turn_std20") / pl.col("turnover_ma20"))
            .otherwise(None)
            .alias("turnover_cv20"),
            pl.col("_tmp_amihud_1d")
            .rolling_mean(window_size=20, min_samples=5)
            .over("symbol")
            .alias("amihud_20d"),
        ]
    ).drop(["_tmp_hh20", "_tmp_hh60", "_tmp_turn_std20", "_tmp_amihud_1d"])

    return out
