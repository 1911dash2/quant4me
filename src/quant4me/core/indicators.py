"""Polars 向量化技术指标计算模块（MACD/KDJ/RSI/BOLL） / Vectorized Polars technical indicator calculations (MACD/KDJ/RSI/BOLL)."""

from __future__ import annotations

import polars as pl


def with_macd_cols(
    df: pl.DataFrame,
    fast: int = 12,
    slow: int = 26,
    signal: int = 9,
    price_col: str = "close",
    dif_col: str = "macd_dif",
    dea_col: str = "macd_dea",
    hist_col: str = "macd_hist",
) -> pl.DataFrame:
    """按标的使用标准 EMA 周期计算 MACD（DIF、DEA 与 HIST） / Compute MACD DIF, DEA, and HIST per symbol using standard EMA spans."""
    if df.is_empty():
        return df.with_columns(
            [
                pl.lit(None).cast(pl.Float64).alias(dif_col),
                pl.lit(None).cast(pl.Float64).alias(dea_col),
                pl.lit(None).cast(pl.Float64).alias(hist_col),
            ]
        )
    ema_f = f"_tmp_ema_{fast}_{price_col}"
    ema_s = f"_tmp_ema_{slow}_{price_col}"
    return (
        df.with_columns(
            pl.col(price_col).cast(pl.Float64).ewm_mean(span=fast, adjust=False).over("symbol").alias(ema_f),
            pl.col(price_col).cast(pl.Float64).ewm_mean(span=slow, adjust=False).over("symbol").alias(ema_s),
        )
        .with_columns((pl.col(ema_f) - pl.col(ema_s)).alias(dif_col))
        .with_columns(pl.col(dif_col).ewm_mean(span=signal, adjust=False).over("symbol").alias(dea_col))
        .with_columns(((pl.col(dif_col) - pl.col(dea_col)) * 2.0).alias(hist_col))
        .drop([ema_f, ema_s])
    )


def with_kdj_cols(
    df: pl.DataFrame,
    n: int = 9,
    m1: int = 3,
    m2: int = 3,
    high_col: str = "high",
    low_col: str = "low",
    close_col: str = "close",
    k_col: str = "kdj_k",
    d_col: str = "kdj_d",
    j_col: str = "kdj_j",
) -> pl.DataFrame:
    """按标的分组计算 KDJ（K、D、J）指标 / Compute KDJ (K, D, J) per symbol."""
    if df.is_empty():
        return df.with_columns(
            [
                pl.lit(None).cast(pl.Float64).alias(k_col),
                pl.lit(None).cast(pl.Float64).alias(d_col),
                pl.lit(None).cast(pl.Float64).alias(j_col),
            ]
        )
    llv_col = f"_tmp_llv_{n}"
    hhv_col = f"_tmp_hhv_{n}"
    rsv_col = f"_tmp_rsv_{n}"
    return (
        df.with_columns(
            pl.col(low_col).cast(pl.Float64).rolling_min(window_size=n, min_samples=1).over("symbol").alias(llv_col),
            pl.col(high_col).cast(pl.Float64).rolling_max(window_size=n, min_samples=1).over("symbol").alias(hhv_col),
        )
        .with_columns(
            pl.when((pl.col(hhv_col) - pl.col(llv_col)) > 1e-9)
            .then((pl.col(close_col).cast(pl.Float64) - pl.col(llv_col)) / (pl.col(hhv_col) - pl.col(llv_col)) * 100.0)
            .otherwise(50.0)
            .alias(rsv_col)
        )
        .with_columns(pl.col(rsv_col).ewm_mean(alpha=1.0 / max(1, m1), adjust=False).over("symbol").alias(k_col))
        .with_columns(pl.col(k_col).ewm_mean(alpha=1.0 / max(1, m2), adjust=False).over("symbol").alias(d_col))
        .with_columns((3.0 * pl.col(k_col) - 2.0 * pl.col(d_col)).alias(j_col))
        .drop([llv_col, hhv_col, rsv_col])
    )


def with_rsi_col(
    df: pl.DataFrame,
    window: int = 14,
    price_col: str = "close",
    out_col: str | None = None,
) -> pl.DataFrame:
    """按标的分组计算 Wilder 平滑 RSI 指标 / Compute Wilder-smoothed RSI per symbol."""
    target = out_col or f"rsi_{window}"
    if df.is_empty():
        return df.with_columns(pl.lit(None).cast(pl.Float64).alias(target))
    diff_col = f"_tmp_rsi_diff_{window}"
    gain_col = f"_tmp_rsi_gain_{window}"
    loss_col = f"_tmp_rsi_loss_{window}"
    avg_g = f"_tmp_rsi_ag_{window}"
    avg_l = f"_tmp_rsi_al_{window}"
    return (
        df.with_columns(
            (pl.col(price_col).cast(pl.Float64) - pl.col(price_col).cast(pl.Float64).shift(1).over("symbol")).alias(diff_col)
        )
        .with_columns(
            pl.when(pl.col(diff_col) > 0).then(pl.col(diff_col)).otherwise(0.0).alias(gain_col),
            pl.when(pl.col(diff_col) < 0).then(-pl.col(diff_col)).otherwise(0.0).alias(loss_col),
        )
        .with_columns(
            pl.col(gain_col).ewm_mean(alpha=1.0 / max(1, window), adjust=False).over("symbol").alias(avg_g),
            pl.col(loss_col).ewm_mean(alpha=1.0 / max(1, window), adjust=False).over("symbol").alias(avg_l),
        )
        .with_columns(
            pl.when(pl.col(avg_l) > 1e-12)
            .then(100.0 - 100.0 / (1.0 + pl.col(avg_g) / pl.col(avg_l)))
            .when(pl.col(avg_g) > 1e-12)
            .then(100.0)
            .otherwise(50.0)
            .alias(target)
        )
        .drop([diff_col, gain_col, loss_col, avg_g, avg_l])
    )


def with_boll_cols(
    df: pl.DataFrame,
    window: int = 20,
    num_std: float = 2.0,
    price_col: str = "close",
    mid_col: str = "boll_mid",
    up_col: str = "boll_upper",
    low_col: str = "boll_lower",
    width_col: str = "boll_width",
) -> pl.DataFrame:
    """按标的分组计算布林带（中轨、上轨、下轨及带宽百分比） / Compute Bollinger Bands (mid, upper, lower, bandwidth %) per symbol."""
    if df.is_empty():
        return df.with_columns(
            [
                pl.lit(None).cast(pl.Float64).alias(mid_col),
                pl.lit(None).cast(pl.Float64).alias(up_col),
                pl.lit(None).cast(pl.Float64).alias(low_col),
                pl.lit(None).cast(pl.Float64).alias(width_col),
            ]
        )
    std_col = f"_tmp_boll_std_{window}"
    return (
        df.with_columns(
            pl.col(price_col).cast(pl.Float64).rolling_mean(window_size=window).over("symbol").alias(mid_col),
            pl.col(price_col).cast(pl.Float64).rolling_std(window_size=window).over("symbol").alias(std_col),
        )
        .with_columns(
            (pl.col(mid_col) + pl.col(std_col) * float(num_std)).alias(up_col),
            (pl.col(mid_col) - pl.col(std_col) * float(num_std)).alias(low_col),
        )
        .with_columns(
            pl.when(pl.col(mid_col) > 1e-9)
            .then((pl.col(up_col) - pl.col(low_col)) / pl.col(mid_col) * 100.0)
            .otherwise(None)
            .alias(width_col)
        )
        .drop([std_col])
    )


def with_kline_chart_indicators(df: pl.DataFrame) -> pl.DataFrame:
    """为 K 线图前端计算 MA5/10/20/60、BOLL(20,2)、MACD(12,26,9)、RSI(6,14) 与 KDJ(9,3,3) / Compute MA5/10/20/60, BOLL(20,2), MACD(12,26,9), RSI(6,14), and KDJ(9,3,3) for K-line UI."""
    if df.is_empty():
        return df
    out = df.sort(["symbol", "trade_date"]).with_columns(
        pl.col("close").rolling_mean(window_size=5).over("symbol").round(2).alias("ma5"),
        pl.col("close").rolling_mean(window_size=10).over("symbol").round(2).alias("ma10"),
        pl.col("close").rolling_mean(window_size=20).over("symbol").round(2).alias("ma20"),
        pl.col("close").rolling_mean(window_size=60).over("symbol").round(2).alias("ma60"),
    )
    out = with_boll_cols(out, window=20, num_std=2.0)
    out = with_macd_cols(out, fast=12, slow=26, signal=9)
    out = with_rsi_col(out, window=6, out_col="rsi_6")
    out = with_rsi_col(out, window=14, out_col="rsi_14")
    out = with_kdj_cols(out, n=9, m1=3, m2=3)
    return out.drop("boll_width")
