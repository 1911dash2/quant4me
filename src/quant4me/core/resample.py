"""A 股日线前复权与多周期（周/月/季/年）K 线重采样模块 / A-share forward-adjustment (QFQ) and multi-period (week/month/quarter/year) K-line resampling module."""

from __future__ import annotations

import datetime as dt
from typing import Any, Literal

import polars as pl

from quant4me.core.models import KlinePeriod

_PERIOD_EVERY: dict[str, str] = {
    "week": "1w",
    "month": "1mo",
    "quarter": "1q",
    "year": "1y",
}


def period_bucket_start(d: dt.date, period: KlinePeriod) -> dt.date:
    """返回日期 `d` 所属周期桶的日历起始日 / Return the calendar start date of the bucket containing `d`."""
    if period == "week":
        return d - dt.timedelta(days=d.weekday())
    if period == "month":
        return d.replace(day=1)
    if period == "quarter":
        q_month = ((d.month - 1) // 3) * 3 + 1
        return dt.date(d.year, q_month, 1)
    if period == "year":
        return dt.date(d.year, 1, 1)
    return d


def sanitize_bars_adj_factor(df: pl.DataFrame) -> pl.DataFrame:
    """校准日线复权因子，消除无除权跨源跳变与算术复权抖动，并补齐漏记的明显除权缺口 / Sanitize daily adj_factor to remove false cross-source jumps and arithmetic drift while preserving/repairing true ex-dividend splits."""
    required = {"symbol", "trade_date", "adj_factor", "pre_close", "close", "volume"}
    if df.is_empty() or not required.issubset(set(df.columns)):
        return df

    indexed = df.with_row_index("_row_idx")
    active_filter = pl.col("volume").cast(pl.Float64) > 0
    if "is_suspended" in df.columns:
        active_filter = (~pl.col("is_suspended").fill_null(False)) & active_filter

    active = (
        indexed.filter(active_filter)
        .sort(["symbol", "trade_date"])
        .with_columns(
            [
                pl.col("close").cast(pl.Float64).shift(1).over("symbol").alias("_prev_c"),
                pl.col("adj_factor")
                .cast(pl.Float64)
                .fill_null(1.0)
                .shift(1)
                .over("symbol")
                .alias("_prev_adj"),
                pl.col("adj_factor").cast(pl.Float64).fill_null(1.0).alias("_cur_adj"),
                pl.col("pre_close").cast(pl.Float64).alias("_pc"),
            ]
        )
        .with_columns(
            [
                pl.when(
                    pl.col("_prev_adj").is_not_null()
                    & (pl.col("_prev_adj") > 0)
                    & (pl.col("_cur_adj") > 0)
                )
                .then(pl.col("_cur_adj") / pl.col("_prev_adj"))
                .otherwise(1.0)
                .alias("_raw_step"),
                pl.when(
                    pl.col("_prev_c").is_not_null()
                    & (pl.col("_prev_c") > 0)
                    & (pl.col("_pc") > 0)
                )
                .then(pl.col("_prev_c") / pl.col("_pc"))
                .otherwise(1.0)
                .alias("_price_step"),
                (
                    pl.col("_prev_c").is_not_null()
                    & (pl.col("_prev_c") > 0)
                    & (pl.col("_pc") > 0)
                    & ((pl.col("_pc") - pl.col("_prev_c")).abs() >= 0.01)
                    & (((pl.col("_prev_c") / pl.col("_pc")) - 1.0).abs() >= 0.003)
                ).alias("_has_exdiv"),
            ]
        )
        .with_columns(
            pl.when(pl.col("_prev_adj").is_null())
            .then(1.0)
            .when((pl.col("_raw_step") - 1.0).abs() < 1e-6)
            .then(
                pl.when(
                    pl.col("_has_exdiv")
                    & ((pl.col("_price_step") - 1.0).abs() >= 0.03)
                )
                .then(pl.col("_price_step"))
                .otherwise(1.0)
            )
            .otherwise(
                pl.when(~pl.col("_has_exdiv"))
                .then(1.0)
                .when(((pl.col("_raw_step") / pl.col("_price_step")) - 1.0).abs() <= 0.10)
                .then(pl.col("_raw_step"))
                .otherwise(pl.col("_price_step"))
            )
            .alias("_eff_step")
        )
        .with_columns(
            pl.col("_eff_step").cum_prod().over("symbol").round(6).alias("_clean_adj")
        )
        .select(["_row_idx", "_clean_adj"])
    )

    if active.is_empty():
        return df

    return (
        indexed.join(active, on="_row_idx", how="left")
        .sort(["symbol", "trade_date"])
        .with_columns(
            pl.col("_clean_adj")
            .forward_fill()
            .backward_fill()
            .over("symbol")
            .fill_null(1.0)
            .alias("adj_factor")
        )
        .sort("_row_idx")
        .drop(["_row_idx", "_clean_adj"])
    )


def _apply_qfq(df: pl.DataFrame, include_pre_close: bool = True) -> pl.DataFrame:
    """按标的内最新复权因子将 OHLC（及可选 pre_close）转换为前复权价格 / Adjust OHLC (and optionally pre_close) to forward-adjusted prices within each symbol."""
    df = sanitize_bars_adj_factor(df)
    latest_adj = pl.col("adj_factor").fill_null(1.0).last().over("symbol")
    cur_adj = pl.col("adj_factor").fill_null(1.0)
    factor_expr = pl.when(latest_adj > 0).then(cur_adj / latest_adj).otherwise(1.0)
    exprs = [
        (pl.col("open") * factor_expr).round(2).alias("open"),
        (pl.col("high") * factor_expr).round(2).alias("high"),
        (pl.col("low") * factor_expr).round(2).alias("low"),
        (pl.col("close") * factor_expr).round(2).alias("close"),
    ]
    if include_pre_close and "pre_close" in df.columns:
        exprs.append((pl.col("pre_close") * factor_expr).round(2).alias("pre_close"))
    return df.with_columns(exprs)


def resample_stock_bars_df(
    bars_df: pl.DataFrame,
    period: KlinePeriod = "day",
    adjust: Literal["none", "qfq"] | None = None,
) -> pl.DataFrame:
    """将 A 股日线重采样为周/月/季/年 K 线 OHLCV / Resample daily A-share bars to week/month/quarter/year OHLCV.

    - 日线（`period == "day"`）仅在 `adjust == "qfq"` 时应用前复权 / For daily (`period == "day"`), applies QFQ only when `adjust == "qfq"`.
    - 多日周期默认在重采样前先做前复权（除非显式传入 `adjust == "none"`），避免除权除息产生虚假跳空 / For multi-day periods, defaults to QFQ before resampling (unless `adjust == "none"` is passed) so ex-dividend splits do not create false price gaps.
    - 聚合前剔除停牌或零成交量交易日；成交量、成交额与换手率求和 / Suspended / zero-volume days are excluded before aggregating; volume/amount/turnover are summed.
    - 输出 K 线的 `trade_date` 取周期桶内最后一个有效交易日，自然保留当周/当月/当季/当年未完结 K 线 / The resulting bar `trade_date` is the last active trading date inside each period bucket, naturally preserving the in-progress current week/month/quarter/year bar.
    """
    if bars_df.is_empty():
        return bars_df

    df = bars_df.sort(["symbol", "trade_date"])
    eff_adjust = adjust if adjust is not None else ("none" if period == "day" else "qfq")

    if period == "day":
        return _apply_qfq(df, include_pre_close=False) if eff_adjust == "qfq" else df

    if period not in _PERIOD_EVERY:
        raise ValueError(f"Unsupported kline period: {period}")

    active = df.filter((~pl.col("is_suspended")) & (pl.col("volume") > 0))
    if active.is_empty():
        return bars_df.head(0)

    if eff_adjust == "qfq":
        active = _apply_qfq(active, include_pre_close=True)

    every = _PERIOD_EVERY[period]
    dyn_kwargs: dict[str, Any] = {"start_by": "monday"} if period == "week" else {}

    agg_df = (
        active.group_by_dynamic(
            "trade_date",
            every=every,
            group_by="symbol",
            closed="left",
            label="left",
            **dyn_kwargs,
        )
        .agg(
            [
                pl.col("trade_date").last().alias("_last_td"),
                pl.col("open").first().round(2).alias("open"),
                pl.col("high").max().round(2).alias("high"),
                pl.col("low").min().round(2).alias("low"),
                pl.col("close").last().round(2).alias("close"),
                pl.col("pre_close").first().round(2).alias("_first_pre_close"),
                pl.col("volume").sum().round(2).alias("volume"),
                pl.col("amount").sum().round(2).alias("amount"),
                pl.col("turnover").sum().round(2).alias("turnover"),
                pl.col("adj_factor").last().alias("adj_factor"),
            ]
        )
        .drop("trade_date")
        .rename({"_last_td": "trade_date"})
        .sort(["symbol", "trade_date"])
    )

    agg_df = agg_df.with_columns(
        pl.coalesce([pl.col("close").shift(1).over("symbol"), pl.col("_first_pre_close")]).alias(
            "pre_close"
        )
    ).with_columns(
        [
            pl.when(pl.col("pre_close") > 0)
            .then(((pl.col("close") / pl.col("pre_close") - 1.0) * 100.0).round(2))
            .otherwise(0.0)
            .alias("pct_chg"),
            pl.lit(False).cast(pl.Boolean).alias("is_suspended"),
        ]
    )

    return agg_df.select(
        [
            "symbol",
            "trade_date",
            "open",
            "high",
            "low",
            "close",
            "pre_close",
            "pct_chg",
            "volume",
            "amount",
            "turnover",
            "adj_factor",
            "is_suspended",
        ]
    )


def resample_commodity_bars_df(
    df: pl.DataFrame,
    period: KlinePeriod = "day",
) -> pl.DataFrame:
    """将大宗商品/价差日线序列重采样为周/月/季/年周期 / Resample daily commodity/spread series to week/month/quarter/year."""
    if df.is_empty() or period == "day":
        return df

    if period not in _PERIOD_EVERY:
        raise ValueError(f"Unsupported kline period: {period}")

    every = _PERIOD_EVERY[period]
    dyn_kwargs: dict[str, Any] = {"start_by": "monday"} if period == "week" else {}

    sorted_df = df.sort(["symbol", "trade_date"])
    agg_df = (
        sorted_df.group_by_dynamic(
            "trade_date",
            every=every,
            group_by="symbol",
            closed="left",
            label="left",
            **dyn_kwargs,
        )
        .agg(
            [
                pl.col("trade_date").last().alias("_last_td"),
                pl.col("price").last().round(2).alias("price"),
                pl.col("ref_futures_price").drop_nulls().last().alias("ref_futures_price"),
                pl.col("basis").drop_nulls().last().alias("basis"),
                pl.col("basis_rate").drop_nulls().last().alias("basis_rate"),
                pl.coalesce([pl.col("open").drop_nulls().first(), pl.col("price").first()])
                .round(2)
                .alias("open"),
                pl.coalesce([pl.col("high").max(), pl.col("price").max()])
                .round(2)
                .alias("high"),
                pl.coalesce([pl.col("low").min(), pl.col("price").min()])
                .round(2)
                .alias("low"),
                pl.col("volume").sum().alias("volume"),
                pl.col("open_interest").drop_nulls().last().alias("open_interest"),
                pl.col("source").last().alias("source"),
            ]
        )
        .drop("trade_date")
        .rename({"_last_td": "trade_date"})
        .sort(["symbol", "trade_date"])
    )

    agg_df = agg_df.with_columns(
        pl.when(pl.col("price").shift(1).over("symbol").abs() > 1e-6)
        .then(
            (
                (pl.col("price") - pl.col("price").shift(1).over("symbol"))
                / pl.col("price").shift(1).over("symbol").abs()
                * 100.0
            ).round(2)
        )
        .otherwise(0.0)
        .alias("pct_chg")
    )

    return agg_df.select(
        [
            "symbol",
            "trade_date",
            "price",
            "ref_futures_price",
            "basis",
            "basis_rate",
            "open",
            "high",
            "low",
            "volume",
            "open_interest",
            "pct_chg",
            "source",
        ]
    )
