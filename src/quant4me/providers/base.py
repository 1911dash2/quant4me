from __future__ import annotations

import datetime as dt
from abc import ABC, abstractmethod

import polars as pl


class DataProvider(ABC):
    """Abstract L1 provider interface decoupling external data sources from storage & strategies."""

    name: str = "base"

    @abstractmethod
    async def fetch_stock_list(self) -> pl.DataFrame:
        """Return DataFrame conforming to STOCKS_SCHEMA."""

    @abstractmethod
    async def fetch_daily_bars(
        self,
        symbol: str,
        start_date: dt.date,
        end_date: dt.date,
    ) -> pl.DataFrame:
        """Return DataFrame conforming to BARS_SCHEMA."""
