"""市场宽度、涨跌停情绪与截面成交热度聚合因子模块 / Market breadth, limit-up sentiment, and cross-sectional turnover heat factor module."""

from __future__ import annotations

import polars as pl

from quant4me.factors.candlestick import with_limit_board_cols
from quant4me.factors.technical import ensure_qfq_price_cols, ma_expr

MARKET_SENTIMENT_COLS: tuple[str, ...] = (
    "mkt_active_cnt",
    "mkt_adv_ratio",
    "mkt_adr",
    "mkt_median_pct_chg",
    "mkt_limit_up_cnt",
    "mkt_limit_down_cnt",
    "mkt_fried_cnt",
    "mkt_fried_rate",
    "mkt_max_streak",
    "mkt_above_ma20_pct",
    "mkt_total_amount_yi",
    "mkt_amount_ratio_5d",
    "mkt_amount_ratio_20d",
)


def compute_market_sentiment_daily(
    bars_df: pl.DataFrame,
    stocks_df: pl.DataFrame | None = None,
    adjust_prices: bool = True,
) -> pl.DataFrame:
    """按交易日聚合全市场截面宽度、涨跌停热度与成交额比率 / Aggregate cross-sectional daily market breadth, limit-up heat, and turnover ratios."""
    if bars_df.is_empty():
        return pl.DataFrame(
            schema={
                "trade_date": pl.Date,
                "mkt_active_cnt": pl.Int32,
                "mkt_adv_ratio": pl.Float64,
                "mkt_adr": pl.Float64,
                "mkt_median_pct_chg": pl.Float64,
                "mkt_limit_up_cnt": pl.Int32,
                "mkt_limit_down_cnt": pl.Int32,
                "mkt_fried_cnt": pl.Int32,
                "mkt_fried_rate": pl.Float64,
                "mkt_max_streak": pl.Int32,
                "mkt_above_ma20_pct": pl.Float64,
                "mkt_total_amount_yi": pl.Float64,
                "mkt_amount_ratio_5d": pl.Float64,
                "mkt_amount_ratio_20d": pl.Float64,
            }
        )

    df = bars_df
    if stocks_df is not None and not stocks_df.is_empty():
        missing_meta = [c for c in ("board", "is_st") if c not in df.columns and c in stocks_df.columns]
        if missing_meta:
            df = df.join(stocks_df.select(["symbol", *missing_meta]).unique("symbol"), on="symbol", how="left")

    active = df.filter(pl.col("volume").cast(pl.Float64) > 0)
    if "is_suspended" in active.columns:
        active = active.filter(~pl.col("is_suspended").fill_null(False))
    if active.is_empty():
        return compute_market_sentiment_daily(bars_df.head(0))

    active = active.sort(["symbol", "trade_date"])
    if "is_limit_up" not in active.columns or "limit_up_streak" not in active.columns or "is_fried_board" not in active.columns:
        active = with_limit_board_cols(active)
    if "qfq_close" not in active.columns:
        active = ensure_qfq_price_cols(active, adjust_prices=adjust_prices)
    if "ma20" not in active.columns:
        active = active.with_columns(ma_expr("qfq_close", 20).alias("ma20"))

    active = active.with_columns(
        (pl.col("qfq_close") > pl.col("ma20")).alias("_tmp_above_ma20")
    )

    daily = (
        active.group_by("trade_date")
        .agg(
            [
                pl.len().cast(pl.Int32).alias("mkt_active_cnt"),
                (pl.col("pct_chg") > 0).sum().cast(pl.Int32).alias("_adv_cnt"),
                (pl.col("pct_chg") < 0).sum().cast(pl.Int32).alias("_dec_cnt"),
                pl.col("pct_chg").cast(pl.Float64).median().alias("mkt_median_pct_chg"),
                pl.col("is_limit_up").cast(pl.Int32).sum().cast(pl.Int32).alias("mkt_limit_up_cnt"),
                pl.col("is_limit_down").cast(pl.Int32).sum().cast(pl.Int32).alias("mkt_limit_down_cnt"),
                pl.col("is_fried_board").cast(pl.Int32).sum().cast(pl.Int32).alias("mkt_fried_cnt"),
                pl.col("limit_up_streak").max().fill_null(0).cast(pl.Int32).alias("mkt_max_streak"),
                pl.col("_tmp_above_ma20").filter(pl.col("ma20").is_not_null()).mean().alias("_above_ma20_frac"),
                (pl.col("amount").cast(pl.Float64).sum() / 1e8).alias("mkt_total_amount_yi"),
            ]
        )
        .sort("trade_date")
        .with_columns(
            [
                pl.when(pl.col("mkt_active_cnt") > 0)
                .then(pl.col("_adv_cnt") / pl.col("mkt_active_cnt") * 100.0)
                .otherwise(None)
                .alias("mkt_adv_ratio"),
                pl.when(pl.col("_dec_cnt") > 0)
                .then(pl.col("_adv_cnt") / pl.col("_dec_cnt"))
                .when(pl.col("_adv_cnt") > 0)
                .then(pl.col("_adv_cnt").cast(pl.Float64))
                .otherwise(1.0)
                .alias("mkt_adr"),
                pl.when((pl.col("mkt_limit_up_cnt") + pl.col("mkt_fried_cnt")) > 0)
                .then(
                    pl.col("mkt_fried_cnt")
                    / (pl.col("mkt_limit_up_cnt") + pl.col("mkt_fried_cnt"))
                    * 100.0
                )
                .otherwise(0.0)
                .alias("mkt_fried_rate"),
                (pl.col("_above_ma20_frac") * 100.0).alias("mkt_above_ma20_pct"),
                pl.col("mkt_total_amount_yi").rolling_mean(window_size=5, min_samples=1).alias("_amt_ma5"),
                pl.col("mkt_total_amount_yi").rolling_mean(window_size=20, min_samples=1).alias("_amt_ma20"),
            ]
        )
        .with_columns(
            [
                pl.when(pl.col("_amt_ma5") > 0)
                .then(pl.col("mkt_total_amount_yi") / pl.col("_amt_ma5"))
                .otherwise(None)
                .alias("mkt_amount_ratio_5d"),
                pl.when(pl.col("_amt_ma20") > 0)
                .then(pl.col("mkt_total_amount_yi") / pl.col("_amt_ma20"))
                .otherwise(None)
                .alias("mkt_amount_ratio_20d"),
            ]
        )
        .select(["trade_date", *MARKET_SENTIMENT_COLS])
    )
    return daily


def with_sentiment_factors(
    df: pl.DataFrame,
    market_sentiment_df: pl.DataFrame | None = None,
    min_cross_section: int = 15,
    adjust_prices: bool = True,
) -> pl.DataFrame:
    """将市场情绪指标附加到个股行情并防止单股切片失真 / Attach market sentiment columns onto bars with single-stock slice distortion protection."""
    if df.is_empty():
        return df

    existing = [c for c in (*MARKET_SENTIMENT_COLS, "excess_ret_1d") if c in df.columns]
    out = df.drop(existing) if existing else df

    sent_df = market_sentiment_df
    if sent_df is None or sent_df.is_empty():
        max_cs = (
            out.group_by("trade_date").agg(pl.col("symbol").n_unique().alias("cnt"))["cnt"].max()
            or 0
        )
        if int(max_cs) >= min_cross_section:
            sent_df = compute_market_sentiment_daily(out, adjust_prices=adjust_prices)
        else:
            sent_df = None

    if sent_df is None or sent_df.is_empty():
        null_exprs = [
            pl.lit(None).cast(pl.Int32 if col.endswith("_cnt") or col == "mkt_max_streak" else pl.Float64).alias(col)
            for col in MARKET_SENTIMENT_COLS
        ]
        null_exprs.append(pl.lit(None).cast(pl.Float64).alias("excess_ret_1d"))
        return out.with_columns(null_exprs)

    joined = out.join(sent_df, on="trade_date", how="left")
    return joined.with_columns(
        (pl.col("pct_chg").cast(pl.Float64) - pl.col("mkt_median_pct_chg")).alias("excess_ret_1d")
    )
