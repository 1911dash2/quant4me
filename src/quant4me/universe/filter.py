"""股票池预过滤与标的基础元数据关联模块 / Stock universe pre-filtering and metadata attachment module."""

from __future__ import annotations

import datetime as dt

import polars as pl

from quant4me.core.models import UniverseConfig, extract_code, infer_board


def attach_stock_meta(bars_df: pl.DataFrame, stocks_df: pl.DataFrame) -> pl.DataFrame:
    """将股票基础元数据左连接到行情表，缺失字段通过代码规则自动推断补全 / Left-join stock metadata onto bars, filling missing metadata via symbol inference."""
    if bars_df.is_empty():
        return bars_df

    if stocks_df.is_empty():
        return bars_df.with_columns(
            pl.col("symbol")
            .map_elements(extract_code, return_dtype=pl.Utf8)
            .alias("code"),
            pl.col("symbol")
            .map_elements(extract_code, return_dtype=pl.Utf8)
            .alias("name"),
            pl.col("symbol")
            .map_elements(infer_board, return_dtype=pl.Utf8)
            .alias("board"),
            pl.lit(None).cast(pl.Utf8).alias("list_date"),
            pl.lit(False).alias("is_st"),
        )

    meta_cols = stocks_df.select(["symbol", "code", "name", "board", "list_date", "is_st"])
    joined = bars_df.join(meta_cols, on="symbol", how="left")
    return joined.with_columns(
        pl.coalesce(
            [
                pl.col("code"),
                pl.col("symbol").map_elements(extract_code, return_dtype=pl.Utf8),
            ]
        ).alias("code"),
        pl.coalesce(
            [
                pl.col("name"),
                pl.col("symbol").map_elements(extract_code, return_dtype=pl.Utf8),
            ]
        ).alias("name"),
        pl.coalesce(
            [
                pl.col("board"),
                pl.col("symbol").map_elements(infer_board, return_dtype=pl.Utf8),
            ]
        ).alias("board"),
        pl.col("is_st").fill_null(False).alias("is_st"),
    )


def apply_universe_filter(
    bars_with_meta: pl.DataFrame,
    config: UniverseConfig,
) -> pl.DataFrame:
    """按 UniverseConfig（板块、ST 剔除、最小上市天数）过滤行情数据 / Filter bars according to UniverseConfig (board, ST, min_listed_days)."""
    if bars_with_meta.is_empty():
        return bars_with_meta

    df = bars_with_meta
    if config.boards:
        df = df.filter(pl.col("board").is_in(config.boards))
    else:
        return df.head(0)

    if config.exclude_st:
        df = df.filter(~pl.col("is_st"))

    if config.min_listed_days > 0:
        df = df.with_columns(
            pl.col("list_date").str.to_date("%Y-%m-%d", strict=False).alias("_list_dt")
        )
        df = df.filter(
            pl.col("_list_dt").is_null()
            | ((pl.col("trade_date") - pl.col("_list_dt")).dt.total_days() >= config.min_listed_days)
        ).drop("_list_dt")

    return df


def count_candidates_on_date(
    filtered_df: pl.DataFrame,
    target_date: dt.date,
    exclude_suspended: bool,
) -> int:
    """统计指定交易日内通过股票池过滤的候选标的数 / Count unique candidate symbols passing the universe filter on a target trade date."""
    if filtered_df.is_empty():
        return 0
    day_df = filtered_df.filter(pl.col("trade_date") == pl.lit(target_date))
    if exclude_suspended:
        day_df = day_df.filter((~pl.col("is_suspended")) & (pl.col("volume") > 0))
    return day_df.select("symbol").n_unique()
