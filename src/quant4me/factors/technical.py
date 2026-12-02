from __future__ import annotations

import polars as pl


def ma_expr(field: str = "close", window: int = 20) -> pl.Expr:
    return pl.col(field).cast(pl.Float64).rolling_mean(window_size=window).over("symbol")


def ema_expr(field: str = "close", window: int = 20) -> pl.Expr:
    return pl.col(field).cast(pl.Float64).ewm_mean(span=window, adjust=False).over("symbol")


def vol_ma_expr(metric: str = "volume", window: int = 5) -> pl.Expr:
    return pl.col(metric).cast(pl.Float64).rolling_mean(window_size=window).over("symbol")


def vol_ratio_expr(metric: str = "volume", window: int = 5) -> pl.Expr:
    ma = vol_ma_expr(metric=metric, window=window)
    return pl.when(ma > 0).then(pl.col(metric).cast(pl.Float64) / ma).otherwise(None)


def ret_n_expr(window: int = 5) -> pl.Expr:
    prev = pl.col("close").shift(window).over("symbol")
    return pl.when(prev > 0).then((pl.col("close") / prev - 1.0) * 100.0).otherwise(None)


def high_n_expr(window: int = 20) -> pl.Expr:
    return pl.col("high").rolling_max(window_size=window).over("symbol")


def prev_high_n_expr(window: int = 20) -> pl.Expr:
    return pl.col("high").shift(1).rolling_max(window_size=window).over("symbol")


def low_n_expr(window: int = 20) -> pl.Expr:
    return pl.col("low").rolling_min(window_size=window).over("symbol")


def prev_low_n_expr(window: int = 20) -> pl.Expr:
    return pl.col("low").shift(1).rolling_min(window_size=window).over("symbol")


def amplitude_expr() -> pl.Expr:
    return (
        pl.when(pl.col("pre_close") > 0)
        .then((pl.col("high") - pl.col("low")) / pl.col("pre_close") * 100.0)
        .otherwise(0.0)
    )


def amount_yi_expr() -> pl.Expr:
    return pl.col("amount").cast(pl.Float64) / 1e8


def limit_threshold_pct_expr() -> pl.Expr:
    return (
        pl.when(pl.col("is_st"))
        .then(4.85)
        .when(pl.col("board").is_in(["chinext", "star"]))
        .then(19.8)
        .when(pl.col("board") == "bse")
        .then(29.5)
        .otherwise(9.8)
    )


def is_limit_up_expr() -> pl.Expr:
    return (pl.col("pct_chg") >= limit_threshold_pct_expr()) & (pl.col("volume") > 0)


def is_limit_down_expr() -> pl.Expr:
    return (pl.col("pct_chg") <= -limit_threshold_pct_expr()) & (pl.col("volume") > 0)


def cross_up_col_expr(left_col: str, right_col: str) -> pl.Expr:
    """Golden cross over materialized columns (avoids nested window functions)."""
    return (
        (pl.col(left_col).shift(1).over("symbol") <= pl.col(right_col).shift(1).over("symbol"))
        & (pl.col(left_col) > pl.col(right_col))
    )


def cross_down_col_expr(left_col: str, right_col: str) -> pl.Expr:
    """Death cross over materialized columns (avoids nested window functions)."""
    return (
        (pl.col(left_col).shift(1).over("symbol") >= pl.col(right_col).shift(1).over("symbol"))
        & (pl.col(left_col) < pl.col(right_col))
    )


def wrap_temporal_col_expr(
    cond_col: str,
    streak_days: int = 1,
    within_days: int = 1,
) -> pl.Expr:
    """Apply trailing streak or within-N-days rolling window on a boolean column."""
    base = pl.col(cond_col).fill_null(False).cast(pl.Int32)
    if streak_days > 1:
        expr: pl.Expr = base.rolling_sum(window_size=streak_days).over("symbol") >= streak_days
    elif within_days > 1:
        expr = base.rolling_max(window_size=within_days).over("symbol") >= 1
    else:
        expr = pl.col(cond_col).fill_null(False)
    return expr.fill_null(False)


def ensure_macd_cols(
    df: pl.DataFrame,
    fast: int = 12,
    slow: int = 26,
    signal: int = 9,
) -> tuple[pl.DataFrame, tuple[str, str, str]]:
    dif_col = f"_macd_dif_{fast}_{slow}_{signal}"
    dea_col = f"_macd_dea_{fast}_{slow}_{signal}"
    hist_col = f"_macd_hist_{fast}_{slow}_{signal}"
    if dif_col in df.columns and dea_col in df.columns and hist_col in df.columns:
        return df, (dif_col, dea_col, hist_col)

    ema_f = f"_tmp_ema_{fast}"
    ema_s = f"_tmp_ema_{slow}"
    out = df.with_columns(
        pl.col("close").ewm_mean(span=fast, adjust=False).over("symbol").alias(ema_f),
        pl.col("close").ewm_mean(span=slow, adjust=False).over("symbol").alias(ema_s),
    ).with_columns(
        (pl.col(ema_f) - pl.col(ema_s)).alias(dif_col)
    ).with_columns(
        pl.col(dif_col).ewm_mean(span=signal, adjust=False).over("symbol").alias(dea_col)
    ).with_columns(
        ((pl.col(dif_col) - pl.col(dea_col)) * 2.0).alias(hist_col)
    ).drop([ema_f, ema_s])
    return out, (dif_col, dea_col, hist_col)


def ensure_kdj_cols(
    df: pl.DataFrame,
    n: int = 9,
    m1: int = 3,
    m2: int = 3,
) -> tuple[pl.DataFrame, tuple[str, str, str]]:
    k_col = f"_kdj_k_{n}_{m1}_{m2}"
    d_col = f"_kdj_d_{n}_{m1}_{m2}"
    j_col = f"_kdj_j_{n}_{m1}_{m2}"
    if k_col in df.columns and d_col in df.columns and j_col in df.columns:
        return df, (k_col, d_col, j_col)

    llv_col = f"_tmp_llv_{n}"
    hhv_col = f"_tmp_hhv_{n}"
    rsv_col = f"_tmp_rsv_{n}"
    out = df.with_columns(
        pl.col("low").rolling_min(window_size=n, min_samples=1).over("symbol").alias(llv_col),
        pl.col("high").rolling_max(window_size=n, min_samples=1).over("symbol").alias(hhv_col),
    ).with_columns(
        pl.when((pl.col(hhv_col) - pl.col(llv_col)) > 1e-9)
        .then((pl.col("close") - pl.col(llv_col)) / (pl.col(hhv_col) - pl.col(llv_col)) * 100.0)
        .otherwise(50.0)
        .alias(rsv_col)
    ).with_columns(
        pl.col(rsv_col).ewm_mean(alpha=1.0 / max(1, m1), adjust=False).over("symbol").alias(k_col)
    ).with_columns(
        pl.col(k_col).ewm_mean(alpha=1.0 / max(1, m2), adjust=False).over("symbol").alias(d_col)
    ).with_columns(
        (3.0 * pl.col(k_col) - 2.0 * pl.col(d_col)).alias(j_col)
    ).drop([llv_col, hhv_col, rsv_col])
    return out, (k_col, d_col, j_col)


def ensure_rsi_cols(df: pl.DataFrame, window: int = 14) -> tuple[pl.DataFrame, str]:
    rsi_col = f"_rsi_{window}"
    if rsi_col in df.columns:
        return df, rsi_col

    diff_col = f"_tmp_rsi_diff_{window}"
    gain_col = f"_tmp_rsi_gain_{window}"
    loss_col = f"_tmp_rsi_loss_{window}"
    avg_g = f"_tmp_rsi_ag_{window}"
    avg_l = f"_tmp_rsi_al_{window}"
    out = df.with_columns(
        (pl.col("close") - pl.col("close").shift(1).over("symbol")).alias(diff_col)
    ).with_columns(
        pl.when(pl.col(diff_col) > 0).then(pl.col(diff_col)).otherwise(0.0).alias(gain_col),
        pl.when(pl.col(diff_col) < 0).then(-pl.col(diff_col)).otherwise(0.0).alias(loss_col),
    ).with_columns(
        pl.col(gain_col).ewm_mean(alpha=1.0 / max(1, window), adjust=False).over("symbol").alias(avg_g),
        pl.col(loss_col).ewm_mean(alpha=1.0 / max(1, window), adjust=False).over("symbol").alias(avg_l),
    ).with_columns(
        pl.when(pl.col(avg_l) > 1e-12)
        .then(100.0 - 100.0 / (1.0 + pl.col(avg_g) / pl.col(avg_l)))
        .when(pl.col(avg_g) > 1e-12)
        .then(100.0)
        .otherwise(50.0)
        .alias(rsi_col)
    ).drop([diff_col, gain_col, loss_col, avg_g, avg_l])
    return out, rsi_col


def ensure_boll_cols(
    df: pl.DataFrame,
    window: int = 20,
    num_std: float = 2.0,
) -> tuple[pl.DataFrame, tuple[str, str, str, str]]:
    std_tag = str(num_std).replace(".", "p")
    mid_col = f"_boll_mid_{window}_{std_tag}"
    up_col = f"_boll_upper_{window}_{std_tag}"
    low_col = f"_boll_lower_{window}_{std_tag}"
    width_col = f"_boll_width_{window}_{std_tag}"
    if mid_col in df.columns and up_col in df.columns and low_col in df.columns and width_col in df.columns:
        return df, (mid_col, up_col, low_col, width_col)

    std_col = f"_tmp_boll_std_{window}_{std_tag}"
    out = df.with_columns(
        pl.col("close").rolling_mean(window_size=window).over("symbol").alias(mid_col),
        pl.col("close").rolling_std(window_size=window).over("symbol").alias(std_col),
    ).with_columns(
        (pl.col(mid_col) + pl.col(std_col) * float(num_std)).alias(up_col),
        (pl.col(mid_col) - pl.col(std_col) * float(num_std)).alias(low_col),
    ).with_columns(
        pl.when(pl.col(mid_col) > 1e-9)
        .then((pl.col(up_col) - pl.col(low_col)) / pl.col(mid_col) * 100.0)
        .otherwise(None)
        .alias(width_col)
    ).drop([std_col])
    return out, (mid_col, up_col, low_col, width_col)
