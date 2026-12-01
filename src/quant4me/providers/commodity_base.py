from __future__ import annotations

import datetime as dt
from abc import ABC, abstractmethod

import polars as pl

from quant4me.core.models import CommodityMeta


class CommodityProvider(ABC):
    """Abstract L1 provider interface for spot, futures, and index commodity data."""

    name: str = "commodity_base"

    @abstractmethod
    async def fetch_commodity_bars(
        self,
        meta: CommodityMeta,
        start_date: dt.date,
        end_date: dt.date,
    ) -> pl.DataFrame:
        """Return DataFrame conforming to COMMODITY_BARS_SCHEMA."""
