"""大宗商品数据提供器抽象基类定义 / Abstract base class definition for commodity data providers."""

from __future__ import annotations

import datetime as dt
from abc import ABC, abstractmethod

import polars as pl

from quant4me.core.models import CommodityMeta


class CommodityProvider(ABC):
    """面向现货、期货与商品指数的 L1 层抽象数据提供器接口 / Abstract L1 provider interface for spot, futures, and index commodity data."""

    name: str = "commodity_base"

    @abstractmethod
    async def fetch_commodity_bars(
        self,
        meta: CommodityMeta,
        start_date: dt.date,
        end_date: dt.date,
    ) -> pl.DataFrame:
        """获取符合 COMMODITY_BARS_SCHEMA 规范的大宗商品行情 DataFrame / Return DataFrame conforming to COMMODITY_BARS_SCHEMA."""
