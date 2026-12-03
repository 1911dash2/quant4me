"""
基于 DuckDB 与 Parquet 的本地行情、元数据、大宗商品及预设统一仓库门面 / Unified embedded DuckDB + Parquet repository facade for market data, metadata, commodities, and presets.

通过组合股票、大宗商品与元数据三个领域 Mixin 构建 MarketRepository，并重导出全部 Schema 常量以保持全仓调用零改动兼容 /
Composes StockStorageMixin, CommodityStorageMixin, and MetaStorageMixin into MarketRepository and re-exports all schema constants for full backward compatibility.
"""

from __future__ import annotations

from quant4me.storage.base import StorageBase
from quant4me.storage.commodity_mixin import CommodityStorageMixin
from quant4me.storage.meta_mixin import MetaStorageMixin
from quant4me.storage.schemas import (
    BARS_SCHEMA,
    COMMODITIES_SCHEMA,
    COMMODITY_BARS_SCHEMA,
    INDEX_BARS_SCHEMA,
    STOCKS_SCHEMA,
    VALUATION_SCHEMA,
)
from quant4me.storage.stock_mixin import StockStorageMixin

__all__ = [
    "BARS_SCHEMA",
    "COMMODITIES_SCHEMA",
    "COMMODITY_BARS_SCHEMA",
    "INDEX_BARS_SCHEMA",
    "MarketRepository",
    "STOCKS_SCHEMA",
    "VALUATION_SCHEMA",
]


class MarketRepository(
    StockStorageMixin,
    CommodityStorageMixin,
    MetaStorageMixin,
    StorageBase,
):
    """基于 DuckDB + Parquet 的 A 股元数据、行情 K 线、大宗商品与选股预设仓库 / Embedded DuckDB + Parquet repository for A-share metadata, bars, commodities, and presets."""
