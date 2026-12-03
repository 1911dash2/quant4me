"""股票行情数据提供器抽象基类定义 / Abstract base class definition for equity data providers."""

from __future__ import annotations

import datetime as dt
from abc import ABC, abstractmethod

import polars as pl


class DataProvider(ABC):
    """L1 层抽象数据提供器接口，将外部数据源与存储及策略层解耦 / Abstract L1 provider interface decoupling external data sources from storage & strategies."""

    name: str = "base"

    @abstractmethod
    async def fetch_stock_list(self) -> pl.DataFrame:
        """获取符合 STOCKS_SCHEMA 规范的股票列表 DataFrame / Return DataFrame conforming to STOCKS_SCHEMA."""

    @abstractmethod
    async def fetch_daily_bars(
        self,
        symbol: str,
        start_date: dt.date,
        end_date: dt.date,
    ) -> pl.DataFrame:
        """获取符合 BARS_SCHEMA 规范的日线行情 DataFrame / Return DataFrame conforming to BARS_SCHEMA."""

    async def fetch_quotes_meta(self, symbols: list[str]) -> pl.DataFrame:
        """可选的批量行情元数据查询，默认返回空 DataFrame / Optional batch quote metadata lookup; defaults to empty DataFrame."""
        return pl.DataFrame()

    async def fetch_daily_bars_with_source(
        self,
        symbol: str,
        start_date: dt.date,
        end_date: dt.date,
    ) -> tuple[pl.DataFrame, str]:
        """返回 (日线 DataFrame, 数据源名称)，复合提供器可重写以报告实际命中的数据源 / Return (bars_df, source_name). Composite providers override to report hit source."""
        df = await self.fetch_daily_bars(symbol, start_date, end_date)
        return df, self.name

    async def fetch_valuation_bars(
        self,
        symbol: str,
        start_date: dt.date,
        end_date: dt.date,
    ) -> pl.DataFrame:
        """可选的日频估值序列查询（PE/PB/PS/PCF/市值），默认返回空 DataFrame / Optional daily valuation series (PE/PB/PS/PCF/MV); defaults to empty DataFrame."""
        return pl.DataFrame()

    async def fetch_index_bars(
        self,
        index_symbol: str,
        start_date: dt.date,
        end_date: dt.date,
    ) -> pl.DataFrame:
        """可选的基准指数日线行情查询，默认返回空 DataFrame / Optional benchmark index daily series; defaults to empty DataFrame."""
        return pl.DataFrame()
