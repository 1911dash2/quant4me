"""
本地存储层 Parquet 表结构 Schema 常量定义 / Parquet schema definitions for local market storage.

集中维护股票元数据、日线行情、大宗商品、估值序列与市场指数的 Polars 列类型字典 /
Centralizes Polars DataType schemas for stocks, bars, commodities, valuations, and market indices.
"""

from __future__ import annotations

import polars as pl

STOCKS_SCHEMA: dict[str, pl.DataType] = {
    "symbol": pl.Utf8,
    "code": pl.Utf8,
    "name": pl.Utf8,
    "board": pl.Utf8,
    "list_date": pl.Utf8,
    "is_st": pl.Boolean,
    "updated_at": pl.Utf8,
}

BARS_SCHEMA: dict[str, pl.DataType] = {
    "symbol": pl.Utf8,
    "trade_date": pl.Date,
    "open": pl.Float64,
    "high": pl.Float64,
    "low": pl.Float64,
    "close": pl.Float64,
    "pre_close": pl.Float64,
    "pct_chg": pl.Float64,
    "volume": pl.Float64,
    "amount": pl.Float64,
    "turnover": pl.Float64,
    "adj_factor": pl.Float64,
    "is_suspended": pl.Boolean,
}

COMMODITIES_SCHEMA: dict[str, pl.DataType] = {
    "symbol": pl.Utf8,
    "code": pl.Utf8,
    "name": pl.Utf8,
    "category": pl.Utf8,
    "asset_type": pl.Utf8,
    "unit": pl.Utf8,
    "freq": pl.Utf8,
    "em_code": pl.Utf8,
    "sina_fut": pl.Utf8,
    "sunsirs_code": pl.Utf8,
    "updated_at": pl.Utf8,
}

COMMODITY_BARS_SCHEMA: dict[str, pl.DataType] = {
    "symbol": pl.Utf8,
    "trade_date": pl.Date,
    "price": pl.Float64,
    "ref_futures_price": pl.Float64,
    "basis": pl.Float64,
    "basis_rate": pl.Float64,
    "open": pl.Float64,
    "high": pl.Float64,
    "low": pl.Float64,
    "volume": pl.Float64,
    "open_interest": pl.Float64,
    "pct_chg": pl.Float64,
    "source": pl.Utf8,
}

VALUATION_SCHEMA: dict[str, pl.DataType] = {
    "symbol": pl.Utf8,
    "trade_date": pl.Date,
    "pe_ttm": pl.Float64,
    "pb_mrq": pl.Float64,
    "ps_ttm": pl.Float64,
    "pcf_ttm": pl.Float64,
    "total_mv": pl.Float64,
    "circ_mv": pl.Float64,
    "source": pl.Utf8,
}

INDEX_BARS_SCHEMA: dict[str, pl.DataType] = {
    "symbol": pl.Utf8,
    "name": pl.Utf8,
    "trade_date": pl.Date,
    "open": pl.Float64,
    "high": pl.Float64,
    "low": pl.Float64,
    "close": pl.Float64,
    "pct_chg": pl.Float64,
    "volume": pl.Float64,
    "amount": pl.Float64,
    "source": pl.Utf8,
}
