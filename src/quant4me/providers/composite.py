from __future__ import annotations

import datetime as dt

import polars as pl

from quant4me.providers.baostock_provider import BaoStockProvider
from quant4me.providers.base import DataProvider
from quant4me.providers.eastmoney import EastmoneyProvider
from quant4me.providers.tencent import TencentProvider


class CompositeProvider(DataProvider):
    """Multi-source fallback chain across Eastmoney, Tencent, and BaoStock."""

    name = "composite"

    def __init__(self) -> None:
        self.tencent = TencentProvider()
        self.eastmoney = EastmoneyProvider()
        self.baostock = BaoStockProvider()

    async def fetch_stock_list(self) -> pl.DataFrame:
        errors: list[str] = []
        for provider in (self.eastmoney, self.baostock):
            try:
                df = await provider.fetch_stock_list()
                if not df.is_empty():
                    return df
            except Exception as exc:
                errors.append(f"{provider.name}: {exc}")
        raise RuntimeError(f"All stock list providers failed: {'; '.join(errors)}")

    async def fetch_quotes_meta(self, symbols: list[str]) -> pl.DataFrame:
        return await self.tencent.fetch_quotes_meta(symbols)

    async def fetch_daily_bars(
        self,
        symbol: str,
        start_date: dt.date,
        end_date: dt.date,
    ) -> pl.DataFrame:
        df, _ = await self.fetch_daily_bars_with_source(symbol, start_date, end_date)
        return df

    async def fetch_daily_bars_with_source(
        self,
        symbol: str,
        start_date: dt.date,
        end_date: dt.date,
    ) -> tuple[pl.DataFrame, str]:
        errors: list[str] = []
        for provider in (self.tencent, self.eastmoney, self.baostock):
            try:
                df = await provider.fetch_daily_bars(symbol, start_date, end_date)
                if not df.is_empty():
                    return df, provider.name
            except Exception as exc:
                errors.append(f"{provider.name}: {exc}")
        raise RuntimeError(f"Failed fetching {symbol}: {'; '.join(errors)}")
