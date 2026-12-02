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

    async def fetch_quotes_meta(self, symbols: list[str]) -> pl.DataFrame:
        """Optional batch quote metadata lookup; defaults to empty DataFrame."""
        return pl.DataFrame()

    async def fetch_daily_bars_with_source(
        self,
        symbol: str,
        start_date: dt.date,
        end_date: dt.date,
    ) -> tuple[pl.DataFrame, str]:
        """Return (bars_df, source_name). Composite providers override to report hit source."""
        df = await self.fetch_daily_bars(symbol, start_date, end_date)
        return df, self.name

    async def fetch_valuation_bars(
        self,
        symbol: str,
        start_date: dt.date,
        end_date: dt.date,
    ) -> pl.DataFrame:
        """Optional daily valuation series (PE/PB/PS/PCF/MV); defaults to empty DataFrame."""
        return pl.DataFrame()

    async def fetch_index_bars(
        self,
        index_symbol: str,
        start_date: dt.date,
        end_date: dt.date,
    ) -> pl.DataFrame:
        """Optional benchmark index daily series; defaults to empty DataFrame."""
        return pl.DataFrame()
