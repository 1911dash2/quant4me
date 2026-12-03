"""K线形态、实体影线几何特征与A股涨跌停/炸板结构因子模块 / K-line geometry, candlestick patterns, and A-share limit-board structure factor module."""

from __future__ import annotations

import polars as pl

from quant4me.factors.technical import ensure_qfq_price_cols


def _limit_rate_expr(df: pl.DataFrame) -> pl.Expr:
    """按板块与ST标识返回涨跌幅限制比例表达式 / Return daily price limit rate expression by board and ST status."""
    is_st_col = pl.col("is_st").fill_null(False) if "is_st" in df.columns else pl.lit(False)
    board_col = pl.col("board").fill_null("other") if "board" in df.columns else pl.lit("other")
    return (
        pl.when(is_st_col)
        .then(0.05)
        .when(board_col.is_in(["chinext", "star"]))
        .then(0.20)
        .when(board_col == "bse")
        .then(0.30)
        .otherwise(0.10)
    )


def _limit_thresh_pct_expr(df: pl.DataFrame) -> pl.Expr:
    """返回基于涨跌幅百分比的涨跌停近似判定阈值表达式 / Return approximate percentage threshold expression for limit-up/down detection."""
    is_st_col = pl.col("is_st").fill_null(False) if "is_st" in df.columns else pl.lit(False)
    board_col = pl.col("board").fill_null("other") if "board" in df.columns else pl.lit("other")
    return (
        pl.when(is_st_col)
        .then(4.85)
        .when(board_col.is_in(["chinext", "star"]))
        .then(19.8)
        .when(board_col == "bse")
        .then(29.5)
        .otherwise(9.8)
    )


def with_limit_board_cols(df: pl.DataFrame) -> pl.DataFrame:
    """基于原始价格计算并添加A股精确tick涨跌停、炸板与连板天数序列 / Add A-share exact tick limit-up/down, fried-board, and limit-up streak columns using raw prices."""
    if df.is_empty():
        return df.with_columns(
            [
                pl.lit(False).cast(pl.Boolean).alias("is_limit_up"),
                pl.lit(False).cast(pl.Boolean).alias("is_limit_down"),
                pl.lit(False).cast(pl.Boolean).alias("is_fried_board"),
                pl.lit(0).cast(pl.Int32).alias("limit_up_streak"),
            ]
        )

    out = df.sort(["symbol", "trade_date"])
    rate = _limit_rate_expr(out)
    thresh = _limit_thresh_pct_expr(out)
    active = pl.col("volume").cast(pl.Float64) > 0
    if "is_suspended" in out.columns:
        active = active & (~pl.col("is_suspended").fill_null(False))

    pre_c = pl.col("pre_close").cast(pl.Float64)
    c = pl.col("close").cast(pl.Float64)
    h = pl.col("high").cast(pl.Float64)
    pct = pl.col("pct_chg").cast(pl.Float64)

    lu_price = (pre_c * (1.0 + rate) + 1e-6).round(2)
    ld_price = (pre_c * (1.0 - rate) + 1e-6).round(2)

    lu_expr = active & (
        pl.when(pre_c > 0).then(c >= (lu_price - 0.01)).otherwise(False)
        | (pct >= thresh)
    )
    ld_expr = active & (
        pl.when(pre_c > 0).then(c <= (ld_price + 0.01)).otherwise(False)
        | (pct <= -thresh)
    )

    out = out.with_columns(
        [
            lu_expr.fill_null(False).cast(pl.Boolean).alias("is_limit_up"),
            ld_expr.fill_null(False).cast(pl.Boolean).alias("is_limit_down"),
            lu_price.alias("_tmp_lu_price"),
        ]
    )
    fried_expr = (
        active
        & pl.when(pre_c > 0).then(h >= (pl.col("_tmp_lu_price") - 0.01)).otherwise(False)
        & (~pl.col("is_limit_up"))
    )
    out = out.with_columns(
        [
            fried_expr.fill_null(False).cast(pl.Boolean).alias("is_fried_board"),
            (~pl.col("is_limit_up")).cast(pl.Int32).cum_sum().over("symbol").alias("_tmp_lu_brk"),
        ]
    ).with_columns(
        pl.when(pl.col("is_limit_up"))
        .then(pl.col("is_limit_up").cast(pl.Int32).cum_sum().over(["symbol", "_tmp_lu_brk"]))
        .otherwise(0)
        .cast(pl.Int32)
        .alias("limit_up_streak")
    ).drop(["_tmp_lu_price", "_tmp_lu_brk"])

    return out


def with_candlestick_factors(df: pl.DataFrame, adjust_prices: bool = True) -> pl.DataFrame:
    """附加K线实体/影线几何特征、经典K线形态与A股涨跌停/突破结构因子 / Attach K-line candle geometry, classical patterns, and A-share limit/breakout structure."""
    if df.is_empty():
        return df

    out = with_limit_board_cols(df)
    if "qfq_close" not in out.columns:
        out = ensure_qfq_price_cols(out, adjust_prices=adjust_prices)

    o = pl.col("qfq_open")
    h = pl.col("qfq_high")
    l = pl.col("qfq_low")
    c = pl.col("qfq_close")
    span = h - l

    out = out.with_columns(
        [
            pl.when(span > 1e-9).then((c - o).abs() / span).otherwise(0.0).alias("body_ratio"),
            pl.when(span > 1e-9).then((h - pl.max_horizontal(o, c)) / span).otherwise(0.0).alias("upper_shadow_ratio"),
            pl.when(span > 1e-9).then((pl.min_horizontal(o, c) - l) / span).otherwise(0.0).alias("lower_shadow_ratio"),
            o.shift(1).over("symbol").alias("_tmp_o1"),
            c.shift(1).over("symbol").alias("_tmp_c1"),
            h.shift(1).over("symbol").alias("_tmp_h1"),
            o.shift(2).over("symbol").alias("_tmp_o2"),
            c.shift(2).over("symbol").alias("_tmp_c2"),
            pl.col("pct_chg").cast(pl.Float64).shift(1).over("symbol").alias("_tmp_pct1"),
            h.shift(1).rolling_max(window_size=20).over("symbol").alias("_tmp_prev_h20"),
            h.shift(1).rolling_max(window_size=60).over("symbol").alias("_tmp_prev_h60"),
        ]
    )

    o1 = pl.col("_tmp_o1")
    c1 = pl.col("_tmp_c1")
    h1 = pl.col("_tmp_h1")
    o2 = pl.col("_tmp_o2")
    c2 = pl.col("_tmp_c2")
    pct1 = pl.col("_tmp_pct1")

    out = out.with_columns(
        [
            ((span > 1e-9) & (pl.col("body_ratio") <= 0.12)).fill_null(False).alias("is_doji"),
            (
                (span > 1e-9)
                & (pl.col("lower_shadow_ratio") >= 0.55)
                & (pl.col("upper_shadow_ratio") <= 0.15)
                & (pl.col("body_ratio") <= 0.35)
            )
            .fill_null(False)
            .alias("is_hammer"),
            (
                (span > 1e-9)
                & (pl.col("upper_shadow_ratio") >= 0.55)
                & (pl.col("lower_shadow_ratio") <= 0.15)
                & (pl.col("body_ratio") <= 0.35)
            )
            .fill_null(False)
            .alias("is_shooting_star"),
            (
                (c1 < o1)
                & (c > o)
                & (o <= c1 * 1.002)
                & (c >= o1)
                & ((c - o) > (o1 - c1))
            )
            .fill_null(False)
            .alias("is_bullish_engulfing"),
            (
                (c1 > o1)
                & (c < o)
                & (o >= c1 * 0.998)
                & (c <= o1)
                & ((o - c) > (c1 - o1))
            )
            .fill_null(False)
            .alias("is_bearish_engulfing"),
            (
                (o2 > 0)
                & (o1 > 0)
                & (((c2 - o2) / o2) <= -0.02)
                & (((c1 - o1).abs() / o1) <= 0.015)
                & (pl.max_horizontal(o1, c1) < c2)
                & (c > o)
                & (c >= (o2 + c2) / 2.0)
            )
            .fill_null(False)
            .alias("is_morning_star"),
            ((pct1 <= -2.0) & (pl.col("pct_chg") >= 2.5) & (c > o1))
            .fill_null(False)
            .alias("is_bullish_reversal"),
            pl.when((h1 > 0) & (l > h1))
            .then((l / h1 - 1.0) * 100.0)
            .otherwise(0.0)
            .fill_null(0.0)
            .alias("gap_up_pct"),
            (c > pl.col("_tmp_prev_h20")).fill_null(False).alias("breakout_high_20d"),
            (c > pl.col("_tmp_prev_h60")).fill_null(False).alias("breakout_high_60d"),
        ]
    ).drop(
        [
            "_tmp_o1",
            "_tmp_c1",
            "_tmp_h1",
            "_tmp_o2",
            "_tmp_c2",
            "_tmp_pct1",
            "_tmp_prev_h20",
            "_tmp_prev_h60",
        ]
    )

    return out
