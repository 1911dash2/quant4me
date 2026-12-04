"""量化技术指标表达式与前复权（QFQ）双轨计算因子模块 / Quantitative technical indicator expressions and QFQ dual-track factor module."""

from __future__ import annotations

import polars as pl

from quant4me.core.indicators import (
    with_boll_cols,
    with_kdj_cols,
    with_macd_cols,
    with_rsi_col,
)
from quant4me.core.resample import sanitize_bars_adj_factor


def ma_expr(field: str = "close", window: int = 20) -> pl.Expr:
    """计算指定字段的N日简单移动平均（SMA）表达式 / N-day simple moving average (SMA) expression."""
    return pl.col(field).cast(pl.Float64).rolling_mean(window_size=window).over("symbol")


def ema_expr(field: str = "close", window: int = 20) -> pl.Expr:
    """计算指定字段的N日指数移动平均（EMA）表达式 / N-day exponential moving average (EMA) expression."""
    return pl.col(field).cast(pl.Float64).ewm_mean(span=window, adjust=False).over("symbol")


def vol_ma_expr(metric: str = "volume", window: int = 5) -> pl.Expr:
    """计算成交量指标的N日移动平均表达式 / N-day moving average expression for a volume metric."""
    return pl.col(metric).cast(pl.Float64).rolling_mean(window_size=window).over("symbol")


def vol_ratio_expr(metric: str = "volume", window: int = 5) -> pl.Expr:
    """计算成交量指标相对其N日均线的量比表达式 / Volume ratio expression relative to its N-day moving average."""
    ma = vol_ma_expr(metric=metric, window=window)
    return pl.when(ma > 0).then(pl.col(metric).cast(pl.Float64) / ma).otherwise(None)


def ret_n_expr(window: int = 5, price_col: str = "close") -> pl.Expr:
    """计算N日区间涨跌幅百分比表达式 / N-day return percentage expression."""
    prev = pl.col(price_col).cast(pl.Float64).shift(window).over("symbol")
    return pl.when(prev > 0).then((pl.col(price_col).cast(pl.Float64) / prev - 1.0) * 100.0).otherwise(None)


def high_n_expr(window: int = 20, high_col: str = "high") -> pl.Expr:
    """计算含当日的N日滚动最高价表达式 / N-day rolling highest high expression (inclusive)."""
    return pl.col(high_col).cast(pl.Float64).rolling_max(window_size=window).over("symbol")


def prev_high_n_expr(window: int = 20, high_col: str = "high") -> pl.Expr:
    """计算截至昨日（不含当日）的N日滚动最高价表达式 / Prior N-day rolling highest high expression (excluding today)."""
    return pl.col(high_col).cast(pl.Float64).shift(1).rolling_max(window_size=window).over("symbol")


def low_n_expr(window: int = 20, low_col: str = "low") -> pl.Expr:
    """计算含当日的N日滚动最低价表达式 / N-day rolling lowest low expression (inclusive)."""
    return pl.col(low_col).cast(pl.Float64).rolling_min(window_size=window).over("symbol")


def prev_low_n_expr(window: int = 20, low_col: str = "low") -> pl.Expr:
    """计算截至昨日（不含当日）的N日滚动最低价表达式 / Prior N-day rolling lowest low expression (excluding today)."""
    return pl.col(low_col).cast(pl.Float64).shift(1).rolling_min(window_size=window).over("symbol")


def amplitude_expr() -> pl.Expr:
    """计算日内振幅百分比表达式 / Intraday amplitude percentage expression."""
    return (
        pl.when(pl.col("pre_close") > 0)
        .then((pl.col("high") - pl.col("low")) / pl.col("pre_close") * 100.0)
        .otherwise(0.0)
    )


def amount_yi_expr() -> pl.Expr:
    """计算成交额（亿元）表达式 / Turnover amount in 100-million CNY (yi) expression."""
    return pl.col("amount").cast(pl.Float64) / 1e8


def vwap_bias_pct_expr() -> pl.Expr:
    """计算原始收盘价相对日内成交均价 VWAP = amount / (volume * 100) 的偏离百分比 / Percentage deviation of raw close from intraday VWAP = amount / (volume * 100)."""
    vwap = (
        pl.when((pl.col("volume") > 0) & (pl.col("amount") > 0))
        .then(pl.col("amount").cast(pl.Float64) / (pl.col("volume").cast(pl.Float64) * 100.0))
        .otherwise(None)
    )
    return (
        pl.when(vwap.is_not_null() & (vwap > 0))
        .then((pl.col("close").cast(pl.Float64) / vwap - 1.0) * 100.0)
        .otherwise(None)
    )


def limit_threshold_pct_expr() -> pl.Expr:
    """返回基于板块与ST属性的涨跌停百分比阈值表达式 / Price limit percentage threshold expression by board and ST status."""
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
    """涨停判定布尔表达式 / Boolean expression for limit-up detection."""
    return (pl.col("pct_chg") >= limit_threshold_pct_expr()) & (pl.col("volume") > 0)


def is_limit_down_expr() -> pl.Expr:
    """跌停判定布尔表达式 / Boolean expression for limit-down detection."""
    return (pl.col("pct_chg") <= -limit_threshold_pct_expr()) & (pl.col("volume") > 0)


def cross_up_col_expr(left_col: str, right_col: str) -> pl.Expr:
    """基于已物化列的金叉判定表达式（避免嵌套窗口函数）/ Golden cross over materialized columns (avoids nested window functions)."""
    return (
        (pl.col(left_col).shift(1).over("symbol") <= pl.col(right_col).shift(1).over("symbol"))
        & (pl.col(left_col) > pl.col(right_col))
    )


def cross_down_col_expr(left_col: str, right_col: str) -> pl.Expr:
    """基于已物化列的死叉判定表达式（避免嵌套窗口函数）/ Death cross over materialized columns (avoids nested window functions)."""
    return (
        (pl.col(left_col).shift(1).over("symbol") >= pl.col(right_col).shift(1).over("symbol"))
        & (pl.col(left_col) < pl.col(right_col))
    )


def wrap_temporal_col_expr(
    cond_col: str,
    streak_days: int = 1,
    within_days: int = 1,
) -> pl.Expr:
    """对布尔条件列应用连续满足天数或N日内发生过的时序窗口封装 / Apply trailing streak or within-N-days rolling window on a boolean column."""
    base = pl.col(cond_col).fill_null(False).cast(pl.Int32)
    if streak_days > 1:
        expr: pl.Expr = base.rolling_sum(window_size=streak_days).over("symbol") >= streak_days
    elif within_days > 1:
        expr = base.rolling_max(window_size=within_days).over("symbol") >= 1
    else:
        expr = pl.col(cond_col).fill_null(False)
    return expr.fill_null(False)


def ensure_qfq_price_cols(df: pl.DataFrame, adjust_prices: bool = True) -> pl.DataFrame:
    """在不修改原始OHLC列的前提下物化前复权价格列（qfq_open/high/low/close）/ Materialize qfq_open/qfq_high/qfq_low/qfq_close without mutating raw OHLC columns."""
    if df.is_empty():
        return df.with_columns(
            [
                pl.lit(None).cast(pl.Float64).alias("qfq_open"),
                pl.lit(None).cast(pl.Float64).alias("qfq_high"),
                pl.lit(None).cast(pl.Float64).alias("qfq_low"),
                pl.lit(None).cast(pl.Float64).alias("qfq_close"),
            ]
        )
    if adjust_prices and "adj_factor" in df.columns:
        sanitized = sanitize_bars_adj_factor(df)
        clean_adj_series = sanitized["adj_factor"].cast(pl.Float64).fill_null(1.0)
        work_df = df.with_columns(clean_adj_series.alias("_sanitized_adj"))
        cur_adj = pl.col("_sanitized_adj")
        latest_adj = cur_adj.last().over("symbol")
        scale = pl.when((latest_adj > 0) & (cur_adj > 0)).then(cur_adj / latest_adj).otherwise(1.0)
        return (
            work_df.with_columns(
                [
                    (pl.col("open").cast(pl.Float64) * scale).alias("qfq_open"),
                    (pl.col("high").cast(pl.Float64) * scale).alias("qfq_high"),
                    (pl.col("low").cast(pl.Float64) * scale).alias("qfq_low"),
                    (pl.col("close").cast(pl.Float64) * scale).alias("qfq_close"),
                ]
            )
            .drop("_sanitized_adj")
        )
    else:
        scale = pl.lit(1.0).cast(pl.Float64)
    return df.with_columns(
        [
            (pl.col("open").cast(pl.Float64) * scale).alias("qfq_open"),
            (pl.col("high").cast(pl.Float64) * scale).alias("qfq_high"),
            (pl.col("low").cast(pl.Float64) * scale).alias("qfq_low"),
            (pl.col("close").cast(pl.Float64) * scale).alias("qfq_close"),
        ]
    )


def ensure_macd_cols(
    df: pl.DataFrame,
    fast: int = 12,
    slow: int = 26,
    signal: int = 9,
    price_col: str = "close",
) -> tuple[pl.DataFrame, tuple[str, str, str]]:
    """确保并返回MACD指标列名（DIF/DEA/HIST），若缺失则自动计算 / Ensure and return MACD column names (DIF, DEA, HIST), computing if absent."""
    dif_col = f"_macd_dif_{fast}_{slow}_{signal}"
    dea_col = f"_macd_dea_{fast}_{slow}_{signal}"
    hist_col = f"_macd_hist_{fast}_{slow}_{signal}"
    if dif_col in df.columns and dea_col in df.columns and hist_col in df.columns:
        return df, (dif_col, dea_col, hist_col)
    out = with_macd_cols(
        df,
        fast=fast,
        slow=slow,
        signal=signal,
        price_col=price_col,
        dif_col=dif_col,
        dea_col=dea_col,
        hist_col=hist_col,
    )
    return out, (dif_col, dea_col, hist_col)


def ensure_kdj_cols(
    df: pl.DataFrame,
    n: int = 9,
    m1: int = 3,
    m2: int = 3,
    high_col: str = "high",
    low_col: str = "low",
    close_col: str = "close",
) -> tuple[pl.DataFrame, tuple[str, str, str]]:
    """确保并返回KDJ指标列名（K/D/J），若缺失则自动计算 / Ensure and return KDJ column names (K, D, J), computing if absent."""
    k_col = f"_kdj_k_{n}_{m1}_{m2}"
    d_col = f"_kdj_d_{n}_{m1}_{m2}"
    j_col = f"_kdj_j_{n}_{m1}_{m2}"
    if k_col in df.columns and d_col in df.columns and j_col in df.columns:
        return df, (k_col, d_col, j_col)
    out = with_kdj_cols(
        df,
        n=n,
        m1=m1,
        m2=m2,
        high_col=high_col,
        low_col=low_col,
        close_col=close_col,
        k_col=k_col,
        d_col=d_col,
        j_col=j_col,
    )
    return out, (k_col, d_col, j_col)


def ensure_rsi_cols(
    df: pl.DataFrame,
    window: int = 14,
    price_col: str = "close",
) -> tuple[pl.DataFrame, str]:
    """确保并返回RSI指标列名，若缺失则自动计算 / Ensure and return RSI column name, computing if absent."""
    rsi_col = f"_rsi_{window}"
    if rsi_col in df.columns:
        return df, rsi_col
    out = with_rsi_col(df, window=window, price_col=price_col, out_col=rsi_col)
    return out, rsi_col


def ensure_boll_cols(
    df: pl.DataFrame,
    window: int = 20,
    num_std: float = 2.0,
    price_col: str = "close",
) -> tuple[pl.DataFrame, tuple[str, str, str, str]]:
    """确保并返回布林带列名（中轨/上轨/下轨/带宽），若缺失则自动计算 / Ensure and return Bollinger Bands column names (mid, upper, lower, width), computing if absent."""
    std_tag = str(num_std).replace(".", "p")
    mid_col = f"_boll_mid_{window}_{std_tag}"
    up_col = f"_boll_upper_{window}_{std_tag}"
    low_col = f"_boll_lower_{window}_{std_tag}"
    width_col = f"_boll_width_{window}_{std_tag}"
    if mid_col in df.columns and up_col in df.columns and low_col in df.columns and width_col in df.columns:
        return df, (mid_col, up_col, low_col, width_col)
    out = with_boll_cols(
        df,
        window=window,
        num_std=num_std,
        price_col=price_col,
        mid_col=mid_col,
        up_col=up_col,
        low_col=low_col,
        width_col=width_col,
    )
    return out, (mid_col, up_col, low_col, width_col)


def ensure_boll_pct_b_col(
    df: pl.DataFrame,
    window: int = 20,
    num_std: float = 2.0,
    price_col: str = "close",
) -> tuple[pl.DataFrame, str]:
    """确保并返回布林带%B位置指标列名，若缺失则自动计算 / Ensure and return Bollinger %B column name, computing if absent."""
    std_tag = str(num_std).replace(".", "p")
    pctb_col = f"_boll_pct_b_{window}_{std_tag}"
    if pctb_col in df.columns:
        return df, pctb_col
    out, (_, up_col, low_col, _) = ensure_boll_cols(
        df, window=window, num_std=num_std, price_col=price_col
    )
    band_span = pl.col(up_col) - pl.col(low_col)
    out = out.with_columns(
        pl.when(band_span > 1e-9)
        .then((pl.col(price_col).cast(pl.Float64) - pl.col(low_col)) / band_span)
        .otherwise(0.5)
        .alias(pctb_col)
    )
    return out, pctb_col


def ensure_atr_cols(
    df: pl.DataFrame,
    window: int = 14,
    high_col: str = "high",
    low_col: str = "low",
    close_col: str = "close",
) -> tuple[pl.DataFrame, tuple[str, str]]:
    """确保并返回真实波幅均值ATR及其百分比列名，若缺失则自动计算 / Ensure and return ATR and ATR-percentage column names, computing if absent."""
    atr_col = f"_atr_{window}"
    atr_pct_col = f"_atr_pct_{window}"
    if atr_col in df.columns and atr_pct_col in df.columns:
        return df, (atr_col, atr_pct_col)
    if df.is_empty():
        return (
            df.with_columns(
                [
                    pl.lit(None).cast(pl.Float64).alias(atr_col),
                    pl.lit(None).cast(pl.Float64).alias(atr_pct_col),
                ]
            ),
            (atr_col, atr_pct_col),
        )

    prev_c = f"_tmp_atr_pc_{window}"
    tr_col = f"_tmp_atr_tr_{window}"
    h = pl.col(high_col).cast(pl.Float64)
    l = pl.col(low_col).cast(pl.Float64)
    c = pl.col(close_col).cast(pl.Float64)
    out = (
        df.with_columns(c.shift(1).over("symbol").alias(prev_c))
        .with_columns(
            pl.max_horizontal(
                h - l,
                (h - pl.col(prev_c)).abs(),
                (l - pl.col(prev_c)).abs(),
            ).alias(tr_col)
        )
        .with_columns(
            pl.col(tr_col)
            .ewm_mean(alpha=1.0 / max(1, window), adjust=False, min_samples=1)
            .over("symbol")
            .alias(atr_col)
        )
        .with_columns(
            pl.when(c > 1e-9).then(pl.col(atr_col) / c * 100.0).otherwise(None).alias(atr_pct_col)
        )
        .drop([prev_c, tr_col])
    )
    return out, (atr_col, atr_pct_col)


def ensure_adx_cols(
    df: pl.DataFrame,
    window: int = 14,
    high_col: str = "high",
    low_col: str = "low",
    close_col: str = "close",
) -> tuple[pl.DataFrame, tuple[str, str, str]]:
    """确保并返回趋向指标列名（+DI/-DI/ADX），若缺失则自动计算 / Ensure and return directional movement columns (+DI, -DI, ADX), computing if absent."""
    pdi_col = f"_plus_di_{window}"
    mdi_col = f"_minus_di_{window}"
    adx_col = f"_adx_{window}"
    if pdi_col in df.columns and mdi_col in df.columns and adx_col in df.columns:
        return df, (pdi_col, mdi_col, adx_col)
    if df.is_empty():
        return (
            df.with_columns(
                [
                    pl.lit(None).cast(pl.Float64).alias(pdi_col),
                    pl.lit(None).cast(pl.Float64).alias(mdi_col),
                    pl.lit(None).cast(pl.Float64).alias(adx_col),
                ]
            ),
            (pdi_col, mdi_col, adx_col),
        )

    h = pl.col(high_col).cast(pl.Float64)
    l = pl.col(low_col).cast(pl.Float64)
    c = pl.col(close_col).cast(pl.Float64)
    tmp_cols = [
        f"_tmp_upm_{window}",
        f"_tmp_dnm_{window}",
        f"_tmp_pc_{window}",
        f"_tmp_tr_{window}",
        f"_tmp_pdm_{window}",
        f"_tmp_mdm_{window}",
        f"_tmp_atr_{window}",
        f"_tmp_spdm_{window}",
        f"_tmp_smdm_{window}",
        f"_tmp_dx_{window}",
    ]
    alpha = 1.0 / max(1, window)
    out = (
        df.with_columns(
            (h - h.shift(1).over("symbol")).alias(tmp_cols[0]),
            (l.shift(1).over("symbol") - l).alias(tmp_cols[1]),
            c.shift(1).over("symbol").alias(tmp_cols[2]),
        )
        .with_columns(
            pl.max_horizontal(
                h - l,
                (h - pl.col(tmp_cols[2])).abs(),
                (l - pl.col(tmp_cols[2])).abs(),
            ).alias(tmp_cols[3]),
            pl.when((pl.col(tmp_cols[0]) > pl.col(tmp_cols[1])) & (pl.col(tmp_cols[0]) > 0))
            .then(pl.col(tmp_cols[0]))
            .otherwise(0.0)
            .alias(tmp_cols[4]),
            pl.when((pl.col(tmp_cols[1]) > pl.col(tmp_cols[0])) & (pl.col(tmp_cols[1]) > 0))
            .then(pl.col(tmp_cols[1]))
            .otherwise(0.0)
            .alias(tmp_cols[5]),
        )
        .with_columns(
            pl.col(tmp_cols[3]).ewm_mean(alpha=alpha, adjust=False, min_samples=1).over("symbol").alias(tmp_cols[6]),
            pl.col(tmp_cols[4]).ewm_mean(alpha=alpha, adjust=False, min_samples=1).over("symbol").alias(tmp_cols[7]),
            pl.col(tmp_cols[5]).ewm_mean(alpha=alpha, adjust=False, min_samples=1).over("symbol").alias(tmp_cols[8]),
        )
        .with_columns(
            pl.when(pl.col(tmp_cols[6]) > 1e-9)
            .then(pl.col(tmp_cols[7]) / pl.col(tmp_cols[6]) * 100.0)
            .otherwise(0.0)
            .alias(pdi_col),
            pl.when(pl.col(tmp_cols[6]) > 1e-9)
            .then(pl.col(tmp_cols[8]) / pl.col(tmp_cols[6]) * 100.0)
            .otherwise(0.0)
            .alias(mdi_col),
        )
        .with_columns(
            pl.when((pl.col(pdi_col) + pl.col(mdi_col)) > 1e-9)
            .then(((pl.col(pdi_col) - pl.col(mdi_col)).abs() / (pl.col(pdi_col) + pl.col(mdi_col))) * 100.0)
            .otherwise(0.0)
            .alias(tmp_cols[9])
        )
        .with_columns(
            pl.col(tmp_cols[9]).ewm_mean(alpha=alpha, adjust=False, min_samples=1).over("symbol").alias(adx_col)
        )
        .drop(tmp_cols)
    )
    return out, (pdi_col, mdi_col, adx_col)


def ensure_cci_cols(
    df: pl.DataFrame,
    window: int = 14,
    high_col: str = "high",
    low_col: str = "low",
    close_col: str = "close",
) -> tuple[pl.DataFrame, str]:
    """确保并返回顺势指标CCI列名，若缺失则自动计算 / Ensure and return Commodity Channel Index (CCI) column name, computing if absent."""
    cci_col = f"_cci_{window}"
    if cci_col in df.columns:
        return df, cci_col
    if df.is_empty():
        return df.with_columns(pl.lit(None).cast(pl.Float64).alias(cci_col)), cci_col

    tp_col = f"_tmp_cci_tp_{window}"
    sma_col = f"_tmp_cci_sma_{window}"
    mad_col = f"_tmp_cci_mad_{window}"
    out = (
        df.with_columns(
            ((pl.col(high_col).cast(pl.Float64) + pl.col(low_col).cast(pl.Float64) + pl.col(close_col).cast(pl.Float64)) / 3.0).alias(tp_col)
        )
        .with_columns(
            pl.col(tp_col).rolling_mean(window_size=window, min_samples=max(2, window // 2)).over("symbol").alias(sma_col),
            (
                pl.col(tp_col).rolling_std(window_size=window, min_samples=max(2, window // 2)).over("symbol")
                * 0.7978845608028654
            ).alias(mad_col),
        )
        .with_columns(
            pl.when(pl.col(mad_col) > 1e-9)
            .then((pl.col(tp_col) - pl.col(sma_col)) / (0.015 * pl.col(mad_col)))
            .otherwise(0.0)
            .alias(cci_col)
        )
        .drop([tp_col, sma_col, mad_col])
    )
    return out, cci_col


def ensure_wr_cols(
    df: pl.DataFrame,
    window: int = 14,
    high_col: str = "high",
    low_col: str = "low",
    close_col: str = "close",
) -> tuple[pl.DataFrame, str]:
    """确保并返回威廉指标WR列名，若缺失则自动计算 / Ensure and return Williams %R column name, computing if absent."""
    wr_col = f"_wr_{window}"
    if wr_col in df.columns:
        return df, wr_col
    if df.is_empty():
        return df.with_columns(pl.lit(None).cast(pl.Float64).alias(wr_col)), wr_col

    hhv_col = f"_tmp_wr_hhv_{window}"
    llv_col = f"_tmp_wr_llv_{window}"
    out = (
        df.with_columns(
            pl.col(high_col).cast(pl.Float64).rolling_max(window_size=window, min_samples=1).over("symbol").alias(hhv_col),
            pl.col(low_col).cast(pl.Float64).rolling_min(window_size=window, min_samples=1).over("symbol").alias(llv_col),
        )
        .with_columns(
            pl.when((pl.col(hhv_col) - pl.col(llv_col)) > 1e-9)
            .then((pl.col(hhv_col) - pl.col(close_col).cast(pl.Float64)) / (pl.col(hhv_col) - pl.col(llv_col)) * 100.0)
            .otherwise(50.0)
            .alias(wr_col)
        )
        .drop([hhv_col, llv_col])
    )
    return out, wr_col


def ensure_mfi_cols(
    df: pl.DataFrame,
    window: int = 14,
    high_col: str = "high",
    low_col: str = "low",
    close_col: str = "close",
) -> tuple[pl.DataFrame, str]:
    """确保并返回资金流量指标MFI列名，若缺失则自动计算 / Ensure and return Money Flow Index (MFI) column name, computing if absent."""
    mfi_col = f"_mfi_{window}"
    if mfi_col in df.columns:
        return df, mfi_col
    if df.is_empty():
        return df.with_columns(pl.lit(None).cast(pl.Float64).alias(mfi_col)), mfi_col

    tp_c = f"_tmp_mfi_tp_{window}"
    prev_tp_c = f"_tmp_mfi_ptp_{window}"
    rmf_c = f"_tmp_mfi_rmf_{window}"
    pos_c = f"_tmp_mfi_pos_{window}"
    neg_c = f"_tmp_mfi_neg_{window}"
    spos_c = f"_tmp_mfi_spos_{window}"
    sneg_c = f"_tmp_mfi_sneg_{window}"
    out = (
        df.with_columns(
            ((pl.col(high_col).cast(pl.Float64) + pl.col(low_col).cast(pl.Float64) + pl.col(close_col).cast(pl.Float64)) / 3.0).alias(tp_c)
        )
        .with_columns(
            pl.col(tp_c).shift(1).over("symbol").alias(prev_tp_c),
            (pl.col(tp_c) * pl.col("volume").cast(pl.Float64)).alias(rmf_c),
        )
        .with_columns(
            pl.when(pl.col(tp_c) > pl.col(prev_tp_c)).then(pl.col(rmf_c)).otherwise(0.0).alias(pos_c),
            pl.when(pl.col(tp_c) < pl.col(prev_tp_c)).then(pl.col(rmf_c)).otherwise(0.0).alias(neg_c),
        )
        .with_columns(
            pl.col(pos_c).rolling_sum(window_size=window, min_samples=1).over("symbol").alias(spos_c),
            pl.col(neg_c).rolling_sum(window_size=window, min_samples=1).over("symbol").alias(sneg_c),
        )
        .with_columns(
            pl.when(pl.col(sneg_c) > 1e-9)
            .then(100.0 - 100.0 / (1.0 + pl.col(spos_c) / pl.col(sneg_c)))
            .when(pl.col(spos_c) > 1e-9)
            .then(100.0)
            .otherwise(50.0)
            .alias(mfi_col)
        )
        .drop([tp_c, prev_tp_c, rmf_c, pos_c, neg_c, spos_c, sneg_c])
    )
    return out, mfi_col


def ensure_obv_cols(
    df: pl.DataFrame,
    window: int = 20,
    close_col: str = "close",
) -> tuple[pl.DataFrame, str]:
    """计算并确保区间归一化平稳OBV能量潮比率列名（范围[-100, 100]）/ Normalized stationary OBV ratio in [-100, 100] over trailing window."""
    obv_col = f"_obv_norm_{window}"
    if obv_col in df.columns:
        return df, obv_col
    if df.is_empty():
        return df.with_columns(pl.lit(None).cast(pl.Float64).alias(obv_col)), obv_col

    prev_c = f"_tmp_obv_pc_{window}"
    sv_c = f"_tmp_obv_sv_{window}"
    sum_sv = f"_tmp_obv_ssv_{window}"
    sum_v = f"_tmp_obv_svol_{window}"
    c = pl.col(close_col).cast(pl.Float64)
    v = pl.col("volume").cast(pl.Float64)
    out = (
        df.with_columns(c.shift(1).over("symbol").alias(prev_c))
        .with_columns(
            pl.when(c > pl.col(prev_c))
            .then(v)
            .when(c < pl.col(prev_c))
            .then(-v)
            .otherwise(0.0)
            .alias(sv_c)
        )
        .with_columns(
            pl.col(sv_c).rolling_sum(window_size=window, min_samples=1).over("symbol").alias(sum_sv),
            v.rolling_sum(window_size=window, min_samples=1).over("symbol").alias(sum_v),
        )
        .with_columns(
            pl.when(pl.col(sum_v) > 1e-9)
            .then(pl.col(sum_sv) / pl.col(sum_v) * 100.0)
            .otherwise(0.0)
            .alias(obv_col)
        )
        .drop([prev_c, sv_c, sum_sv, sum_v])
    )
    return out, obv_col


def with_technical_factors(df: pl.DataFrame, adjust_prices: bool = True) -> pl.DataFrame:
    """使用前复权双轨价格体系附加全套量化技术指标 / Attach the complete quantitative technical indicator suite using QFQ dual-track prices."""
    if df.is_empty():
        return df

    out = df.sort(["symbol", "trade_date"])
    out = ensure_qfq_price_cols(out, adjust_prices=adjust_prices)

    # 基于前复权收盘价计算简单均线与指数均线 / Moving averages & EMAs on QFQ close
    out = out.with_columns(
        [
            ma_expr("qfq_close", 5).alias("ma5"),
            ma_expr("qfq_close", 10).alias("ma10"),
            ma_expr("qfq_close", 20).alias("ma20"),
            ma_expr("qfq_close", 60).alias("ma60"),
            ma_expr("qfq_close", 120).alias("ma120"),
            ema_expr("qfq_close", 12).alias("ema12"),
            ema_expr("qfq_close", 26).alias("ema26"),
            vwap_bias_pct_expr().alias("vwap_bias_pct"),
        ]
    )

    out = with_macd_cols(
        out,
        fast=12,
        slow=26,
        signal=9,
        price_col="qfq_close",
        dif_col="macd_dif",
        dea_col="macd_dea",
        hist_col="macd_hist",
    )
    out = with_rsi_col(out, window=6, price_col="qfq_close", out_col="rsi_6")
    out = with_rsi_col(out, window=14, price_col="qfq_close", out_col="rsi_14")
    out = with_kdj_cols(
        out,
        n=9,
        m1=3,
        m2=3,
        high_col="qfq_high",
        low_col="qfq_low",
        close_col="qfq_close",
        k_col="kdj_k",
        d_col="kdj_d",
        j_col="kdj_j",
    )
    out = with_boll_cols(
        out,
        window=20,
        num_std=2.0,
        price_col="qfq_close",
        mid_col="boll_mid",
        up_col="boll_upper",
        low_col="boll_lower",
        width_col="boll_width",
    )
    band_span = pl.col("boll_upper") - pl.col("boll_lower")
    out = out.with_columns(
        pl.when(band_span > 1e-9)
        .then((pl.col("qfq_close") - pl.col("boll_lower")) / band_span)
        .otherwise(0.5)
        .alias("boll_pct_b")
    )

    out, (atr_c, atrp_c) = ensure_atr_cols(
        out, window=14, high_col="qfq_high", low_col="qfq_low", close_col="qfq_close"
    )
    out, (pdi_c, mdi_c, adx_c) = ensure_adx_cols(
        out, window=14, high_col="qfq_high", low_col="qfq_low", close_col="qfq_close"
    )
    out, cci_c = ensure_cci_cols(
        out, window=14, high_col="qfq_high", low_col="qfq_low", close_col="qfq_close"
    )
    out, wr_c = ensure_wr_cols(
        out, window=14, high_col="qfq_high", low_col="qfq_low", close_col="qfq_close"
    )
    out, mfi_c = ensure_mfi_cols(
        out, window=14, high_col="qfq_high", low_col="qfq_low", close_col="qfq_close"
    )
    out, obv_c = ensure_obv_cols(out, window=20, close_col="qfq_close")

    out = out.with_columns(
        [
            pl.col(atr_c).alias("atr_14"),
            pl.col(atrp_c).alias("atr_pct_14"),
            pl.col(pdi_c).alias("plus_di_14"),
            pl.col(mdi_c).alias("minus_di_14"),
            pl.col(adx_c).alias("adx_14"),
            pl.col(cci_c).alias("cci_14"),
            pl.col(wr_c).alias("wr_14"),
            pl.col(mfi_c).alias("mfi_14"),
            pl.col(obv_c).alias("obv_norm_20"),
        ]
    ).drop([atr_c, atrp_c, pdi_c, mdi_c, adx_c, cci_c, wr_c, mfi_c, obv_c])
    return out
