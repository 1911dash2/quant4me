from __future__ import annotations

import datetime as dt

import polars as pl

from quant4me.providers.baostock_provider import BaoStockProvider
from quant4me.providers.base import DataProvider
from quant4me.providers.eastmoney import EastmoneyProvider
from quant4me.providers.sina import SinaProvider
from quant4me.providers.tencent import TencentProvider

DEFAULT_BAR_PRIORITY: tuple[str, ...] = ("eastmoney", "sina", "tencent")


def _format_exc(exc: Exception) -> str:
    msg = str(exc).strip()
    return f"{type(exc).__name__}: {msg}" if msg else type(exc).__name__


class CompositeProvider(DataProvider):
    """Multi-source fallback chain supporting provider injection and configurable priority."""

    name = "composite"

    def __init__(
        self,
        providers: list[DataProvider] | dict[str, DataProvider] | None = None,
        provider_priority: list[str] | tuple[str, ...] | None = None,
        stock_list_providers: list[DataProvider] | None = None,
        quotes_meta_provider: DataProvider | None = None,
    ) -> None:
        if providers is None:
            self.eastmoney = EastmoneyProvider()
            self.sina = SinaProvider()
            self.tencent = TencentProvider()
            self.baostock = BaoStockProvider()
            provider_map: dict[str, DataProvider] = {
                "eastmoney": self.eastmoney,
                "sina": self.sina,
                "tencent": self.tencent,
                "baostock": self.baostock,
            }
            prio = list(provider_priority) if provider_priority is not None else list(DEFAULT_BAR_PRIORITY)
        else:
            provider_map = (
                dict(providers)
                if isinstance(providers, dict)
                else {p.name: p for p in providers}
            )
            prio = list(provider_priority) if provider_priority is not None else list(provider_map.keys())

        if not prio:
            raise ValueError("provider_priority / providers must not be empty")
        unknown = [n for n in prio if n not in provider_map]
        if unknown:
            raise ValueError(
                f"Unknown provider(s) in provider_priority: {unknown}; available: {list(provider_map)}"
            )

        self.bar_providers: list[DataProvider] = [provider_map[n] for n in prio]

        seen_ids = {id(p) for p in self.bar_providers}
        remaining = [p for p in provider_map.values() if id(p) not in seen_ids]
        all_candidates = [*self.bar_providers, *remaining]

        self.stock_list_providers: list[DataProvider] = (
            list(stock_list_providers) if stock_list_providers is not None else all_candidates
        )
        self.quotes_meta_providers: list[DataProvider] = (
            [quotes_meta_provider] if quotes_meta_provider is not None else all_candidates
        )

    async def fetch_stock_list(self) -> pl.DataFrame:
        errors: list[str] = []
        for provider in self.stock_list_providers:
            try:
                df = await provider.fetch_stock_list()
                if not df.is_empty():
                    return df
            except Exception as exc:
                errors.append(f"{provider.name}: {_format_exc(exc)}")
        raise RuntimeError(f"All stock list providers failed: {'; '.join(errors)}")

    async def fetch_quotes_meta(self, symbols: list[str]) -> pl.DataFrame:
        if not symbols:
            return pl.DataFrame()
        errors: list[str] = []
        for provider in self.quotes_meta_providers:
            try:
                df = await provider.fetch_quotes_meta(symbols)
                if not df.is_empty():
                    return df
            except Exception as exc:
                errors.append(f"{provider.name}: {_format_exc(exc)}")
        if errors:
            raise RuntimeError(f"All quote meta providers failed: {'; '.join(errors)}")
        return pl.DataFrame()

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

        for provider in self.bar_providers:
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
                errors.append(f"{provider.name}: {_format_exc(exc)}")

        if best_fallback is not None:
            return best_fallback

        if not errors and not long_range and self.bar_providers:
            return pl.DataFrame(), self.bar_providers[0].name

        raise RuntimeError(f"Failed fetching {symbol}: {'; '.join(errors) or 'no bars in range'}")
