from __future__ import annotations

import datetime as dt

import polars as pl

from quant4me.providers.baostock_provider import BaoStockProvider
from quant4me.providers.base import DataProvider
from quant4me.providers.eastmoney import EastmoneyProvider
from quant4me.providers.sina import SinaProvider
from quant4me.providers.tencent import TencentProvider


class CompositeProvider(DataProvider):
    """Multi-source fallback chain prioritizing Eastmoney -> Sina -> Tencent -> BaoStock."""

    name = "composite"

    def __init__(self) -> None:
        self.eastmoney = EastmoneyProvider()
        self.sina = SinaProvider()
        self.tencent = TencentProvider()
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
        long_range = (end_date - start_date).days > 60
        best_fallback: tuple[pl.DataFrame, str] | None = None

        for provider in (self.eastmoney, self.sina, self.tencent):
            try:
                df = await provider.fetch_daily_bars(symbol, start_date, end_date)
                if df.is_empty():
                    continue
                if long_range and df.height <= 5:
                    if best_fallback is None or df.height > best_fallback[0].height:
                        best_fallback = (df, provider.name)
                    continue
                return df, provider.name
            except Exception as exc:
                errors.append(f"{provider.name}: {exc}")

        if best_fallback is not None:
            return best_fallback

        raise RuntimeError(f"Failed fetching {symbol}: {'; '.join(errors) or 'no bars in range'}")
