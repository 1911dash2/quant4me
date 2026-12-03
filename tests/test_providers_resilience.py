"""
行情数据源网络韧性与分页解析测试 / Tests for DataProvider network resilience, proxy handling, and pagination.

验证超时异常格式化、HTTPS 代理保留、东方财富分页拉取及新浪股数转手单位换算 /
Verifies blank timeout formatting, HTTPS proxy preservation, Eastmoney pagination, and Sina share-to-lot conversion.
"""

from __future__ import annotations

import asyncio
import datetime as dt

import httpx
import polars as pl
import pytest

from quant4me.providers.base import DataProvider
from quant4me.providers.composite import CompositeProvider
from quant4me.providers.eastmoney import EastmoneyProvider
from quant4me.providers.http_client import create_ipv4_client
from quant4me.providers.sina import SinaProvider


class _TimeoutStockListProvider(DataProvider):
    """模拟抛出无消息 TimeoutError 的测试数据源 / Mock provider raising blank TimeoutError for error-formatting tests."""

    name = "baostock"

    async def fetch_stock_list(self) -> pl.DataFrame:
        """抛出异步超时异常 / Raise asyncio.TimeoutError."""
        raise asyncio.TimeoutError()

    async def fetch_daily_bars(
        self, symbol: str, start_date: dt.date, end_date: dt.date
    ) -> pl.DataFrame:
        """抛出异步超时异常 / Raise asyncio.TimeoutError."""
        raise asyncio.TimeoutError()


def test_composite_formats_blank_exception_type():
    """测试 CompositeProvider 在捕获无文本异常时仍能输出异常类名 / Test CompositeProvider formats exception class name when message is blank."""
    comp = CompositeProvider(
        providers=[_TimeoutStockListProvider()],
        provider_priority=["baostock"],
    )
    with pytest.raises(RuntimeError, match="baostock: TimeoutError"):
        asyncio.run(comp.fetch_stock_list())


def test_create_ipv4_client_respects_https_proxy(monkeypatch):
    """测试 create_ipv4_client 在存在 HTTPS_PROXY 环境变量时保留代理路由 / Test create_ipv4_client preserves proxy routing when HTTPS_PROXY is set."""
    monkeypatch.setenv("HTTPS_PROXY", "http://127.0.0.1:8888")
    client = create_ipv4_client(timeout=5.0)
    try:
        # 存在代理环境变量时，httpx 保留代理挂载而不替换为纯 local_address 传输层 / When proxy env is present, httpx does not replace proxy routing with plain local_address transport
        assert isinstance(client, httpx.AsyncClient)
        assert getattr(client, "_mounts", None) is not None
        assert len(client._mounts) > 0
    finally:
        asyncio.run(client.aclose())


def test_eastmoney_fetch_stock_list_paginates_across_100_row_pages(monkeypatch):
    """测试东方财富股票列表按每页 100 条自动翻页拉取全量清单 / Test EastmoneyProvider paginates across 100-row pages to fetch full stock list."""
    def _handler(request: httpx.Request) -> httpx.Response:
        """模拟东方财富分页接口响应 / Mock Eastmoney paginated stock list response."""
        pn = int(request.url.params["pn"])
        start_code = 600000 + (pn - 1) * 100
        count = 100 if pn == 1 else 25
        diff = [
            {"f12": f"{start_code + i}", "f14": f"测试股{pn}_{i}", "f26": "20100101"}
            for i in range(count)
        ]
        return httpx.Response(200, json={"data": {"total": 125, "diff": diff}})

    transport = httpx.MockTransport(_handler)
    monkeypatch.setattr(
        "quant4me.providers.eastmoney.create_ipv4_client",
        lambda headers=None, timeout=10.0: httpx.AsyncClient(
            transport=transport, headers=headers, timeout=timeout
        ),
    )
    df = asyncio.run(EastmoneyProvider(timeout=5.0).fetch_stock_list())
    assert df.height == 125
    assert "600000.SH" in df["symbol"].to_list()
    assert "600124.SH" in df["symbol"].to_list()


def test_sina_fetch_stock_list_and_daily_bars(monkeypatch):
    """测试新浪股票清单拉取及日线成交量由股转换为手 / Test SinaProvider stock list fetching and daily bar volume share-to-lot conversion."""
    def _handler(request: httpx.Request) -> httpx.Response:
        """模拟新浪行情列表与 K 线 HTTP 响应 / Mock Sina stock list and K-line HTTP responses."""
        url_str = str(request.url)
        if "getHQNodeStockCount" in url_str:
            node = request.url.params.get("node")
            return httpx.Response(200, json="120" if node == "hs_a" else "2")
        if "getHQNodeData" in url_str:
            node = request.url.params.get("node")
            page = int(request.url.params.get("page", "1"))
            if node == "hs_a":
                n = 100 if page == 1 else 20
                base = (page - 1) * 100
                items = [
                    {
                        "symbol": f"sz{base + i:06d}" if i % 2 == 0 else f"sh60{base + i:04d}",
                        "code": f"{base + i:06d}",
                        "name": f"新浪股{page}_{i}",
                    }
                    for i in range(n)
                ]
                return httpx.Response(200, json=items)
            return httpx.Response(
                200,
                json=[
                    {"symbol": "bj920000", "code": "920000", "name": "北交测试1"},
                    {"symbol": "bj920001", "code": "920001", "name": "北交测试2"},
                ],
            )
        if "money.finance.sina.com.cn" in url_str:
            return httpx.Response(
                200,
                json=[
                    {
                        "day": "2026-11-27",
                        "open": "10.00",
                        "high": "10.50",
                        "low": "9.90",
                        "close": "10.20",
                        "volume": "250000",
                    },
                    {
                        "day": "2026-11-30",
                        "open": "10.20",
                        "high": "10.80",
                        "low": "10.10",
                        "close": "10.71",
                        "volume": "500000",
                    },
                ],
            )
        return httpx.Response(404)

    transport = httpx.MockTransport(_handler)
    monkeypatch.setattr(
        "quant4me.providers.sina.create_ipv4_client",
        lambda headers=None, timeout=10.0: httpx.AsyncClient(
            transport=transport, headers=headers, timeout=timeout
        ),
    )

    provider = SinaProvider(timeout=5.0)
    stocks_df = asyncio.run(provider.fetch_stock_list())
    assert stocks_df.height == 122
    assert "920000.BJ" in stocks_df["symbol"].to_list()

    bars_df = asyncio.run(
        provider.fetch_daily_bars("000001.SZ", dt.date(2026, 11, 25), dt.date(2026, 12, 1))
    )
    assert bars_df.height == 2
    # 500,000 股 == 5,000 手 / 500,000 shares == 5,000 lots (手)
    assert bars_df["volume"].to_list() == [2500.0, 5000.0]
    assert bars_df["pct_chg"].to_list()[-1] == pytest.approx(5.0, abs=0.01)
