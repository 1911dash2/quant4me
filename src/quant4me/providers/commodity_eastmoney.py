"""东方财富数据中心现货基差与新浪期货日线数据源提供器 / Commodity provider for Eastmoney Datacenter spot-futures basis with Sina futures fallback."""

from __future__ import annotations

import asyncio
import datetime as dt
from typing import Any

import httpx
import polars as pl

from quant4me.core.models import CommodityMeta
from quant4me.providers.commodity_base import CommodityProvider
from quant4me.providers.http_client import create_ipv4_client

_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"
    ),
    "Referer": "https://data.eastmoney.com/",
}


def _to_float(val: Any) -> float | None:
    """将原始数值安全转换为浮点数，无效值或 NaN 返回 None / Safely convert raw value to float, returning None for invalid values or NaN."""
    if val is None or val == "" or val == "-":
        return None
    try:
        num = float(str(val).replace(",", "").strip())
        return num if num == num else None
    except (TypeError, ValueError):
        return None


def _parse_date(val: Any) -> dt.date | None:
    """将日期字段解析为 date 对象 / Parse date field into a date object."""
    s = str(val or "").strip()
    if not s:
        return None
    s = s[:10].replace("/", "-")
    try:
        return dt.date.fromisoformat(s)
    except ValueError:
        return None


async def _get_json(
    client: httpx.AsyncClient,
    url: str,
    params: dict[str, Any] | None = None,
    retries: int = 2,
) -> Any:
    """带重试与退避的异步 GET JSON 请求，失败时返回 None / Async HTTP GET JSON request with retry backoff, returning None on failure."""
    for attempt in range(retries):
        try:
            resp = await client.get(url, params=params)
            resp.raise_for_status()
            return resp.json()
        except (httpx.HTTPError, ValueError):
            if attempt >= retries - 1:
                return None
            await asyncio.sleep(0.25 * (attempt + 1))
    return None


_BAR_SCHEMA_OVERRIDES = {
    "symbol": pl.Utf8,
    "trade_date": pl.Date,
    "price": pl.Float64,
    "ref_futures_price": pl.Float64,
    "basis": pl.Float64,
    "basis_rate": pl.Float64,
    "open": pl.Float64,
    "high": pl.Float64,
    "low": pl.Float64,
    "volume": pl.Float64,
    "open_interest": pl.Float64,
    "pct_chg": pl.Float64,
    "source": pl.Utf8,
}


def parse_eastmoney_spot_futures_rows(
    items: list[dict[str, Any]],
    symbol: str,
    start_date: dt.date,
    end_date: dt.date,
) -> pl.DataFrame:
    """将东方财富数据中心 RPT_FUTU_FSPRICE 记录解析为 COMMODITY_BARS_SCHEMA / Parse Eastmoney Datacenter RPT_FUTU_FSPRICE records into COMMODITY_BARS_SCHEMA."""
    rows: list[dict[str, Any]] = []
    for item in items:
        td = _parse_date(item.get("TRADE_DATE") or item.get("DATE") or item.get("date"))
        if td is None or td < start_date or td > end_date:
            continue
        spot_price = _to_float(
            item.get("SPOT_PRICE")
            if item.get("SPOT_PRICE") is not None
            else item.get("BASE_PRICE")
        )
        fut_price = _to_float(
            item.get("SETTLE_PRICE")
            if item.get("SETTLE_PRICE") is not None
            else (
                item.get("MAIN_CONTRACT_PRICE")
                if item.get("MAIN_CONTRACT_PRICE") is not None
                else item.get("FUTURES_PRICE")
            )
        )
        price = spot_price if (spot_price is not None and spot_price > 0) else fut_price
        if price is None or price <= 0:
            continue
        basis = (
            round(price - fut_price, 2)
            if (spot_price is not None and fut_price is not None and fut_price > 0)
            else _to_float(item.get("BASIS"))
        )
        basis_rate = (
            round(basis / price * 100.0, 2)
            if (basis is not None and price > 0)
            else _to_float(item.get("BASIS_RATE"))
        )
        rows.append(
            {
                "symbol": symbol,
                "trade_date": td,
                "price": float(price),
                "ref_futures_price": float(fut_price) if (fut_price is not None and fut_price > 0) else None,
                "basis": basis,
                "basis_rate": basis_rate,
                "open": None,
                "high": None,
                "low": None,
                "volume": None,
                "open_interest": None,
                "pct_chg": None,
                "source": "eastmoney_spot",
            }
        )
    if not rows:
        return pl.DataFrame()
    return (
        pl.DataFrame(rows, schema_overrides=_BAR_SCHEMA_OVERRIDES)
        .unique(subset=["symbol", "trade_date"], keep="last")
        .sort("trade_date")
    )


def parse_sina_futures_kline_rows(
    payload: Any,
    symbol: str,
    start_date: dt.date,
    end_date: dt.date,
) -> pl.DataFrame:
    """解析新浪内盘期货日 K 线 JSON（支持列表或字典行） / Parse Sina InnerFuturesNewService daily K-line JSON (list or dict rows)."""
    if not isinstance(payload, list):
        return pl.DataFrame()
    rows: list[dict[str, Any]] = []
    for item in payload:
        if isinstance(item, dict):
            td = _parse_date(item.get("d") or item.get("date"))
            o = _to_float(item.get("o") or item.get("open"))
            h = _to_float(item.get("h") or item.get("high"))
            l = _to_float(item.get("l") or item.get("low"))
            c = _to_float(item.get("c") or item.get("close"))
            vol = _to_float(item.get("v") or item.get("volume"))
            oi = _to_float(item.get("p") or item.get("hold"))
        elif isinstance(item, (list, tuple)) and len(item) >= 6:
            td = _parse_date(item[0])
            o = _to_float(item[1])
            h = _to_float(item[2])
            l = _to_float(item[3])
            c = _to_float(item[4])
            vol = _to_float(item[5])
            oi = _to_float(item[6]) if len(item) >= 7 else None
        else:
            continue

        if td is None or td < start_date or td > end_date or c is None or c <= 0:
            continue
        rows.append(
            {
                "symbol": symbol,
                "trade_date": td,
                "price": float(c),
                "ref_futures_price": float(c),
                "basis": None,
                "basis_rate": None,
                "open": o,
                "high": h,
                "low": l,
                "volume": vol,
                "open_interest": oi,
                "pct_chg": None,
                "source": "sina_futures",
            }
        )
    if not rows:
        return pl.DataFrame()
    return (
        pl.DataFrame(rows, schema_overrides=_BAR_SCHEMA_OVERRIDES)
        .unique(subset=["symbol", "trade_date"], keep="last")
        .sort("trade_date")
    )


class EastmoneyCommodityProvider(CommodityProvider):
    """从东方财富数据中心拉取长历史现货与期现基差，并辅以新浪期货日线回退 / Fetch long-history spot + futures basis from Eastmoney Datacenter, with Sina futures fallback."""

    name = "eastmoney_commodity"

    def __init__(self, timeout: float = 10.0) -> None:
        """初始化东方财富大宗商品提供器与请求超时 / Initialize Eastmoney commodity provider with HTTP timeout."""
        self.timeout = timeout

    async def _fetch_em_spot_futures(
        self,
        client: httpx.AsyncClient,
        meta: CommodityMeta,
        start_date: dt.date,
        end_date: dt.date,
    ) -> pl.DataFrame:
        """分页拉取东方财富数据中心现货与主力期货基差序列 / Paginate Eastmoney Datacenter spot and main-contract futures basis series."""
        if not meta.em_code:
            return pl.DataFrame()
        url = "https://datacenter-web.eastmoney.com/api/data/v1/get"
        all_items: list[dict[str, Any]] = []
        page = 1
        max_pages = 8
        while page <= max_pages:
            params = {
                "reportName": "RPT_FUTU_FSPRICE",
                "columns": "ALL",
                "filter": f'(SECURITY_CODE="{meta.em_code}")',
                "sortColumns": "TRADE_DATE",
                "sortTypes": "-1",
                "pageNumber": page,
                "pageSize": 250,
            }
            payload = await _get_json(client, url, params=params)
            if not isinstance(payload, dict) or not payload.get("success"):
                break
            result = payload.get("result") or {}
            data = result.get("data") or []
            if not isinstance(data, list) or not data:
                break
            all_items.extend(data)
            oldest = _parse_date(data[-1].get("TRADE_DATE"))
            if oldest is not None and oldest <= start_date:
                break
            pages = int(result.get("pages") or 1)
            if page >= pages:
                break
            page += 1

        return parse_eastmoney_spot_futures_rows(all_items, meta.symbol, start_date, end_date)

    async def _fetch_sina_futures(
        self,
        client: httpx.AsyncClient,
        meta: CommodityMeta,
        start_date: dt.date,
        end_date: dt.date,
    ) -> pl.DataFrame:
        """拉取新浪内盘期货主力日 K 线序列 / Fetch Sina domestic futures main-contract daily K-line series."""
        if not meta.sina_fut:
            return pl.DataFrame()
        url = (
            "https://stock2.finance.sina.com.cn/futures/api/json.php/"
            "InnerFuturesNewService.getDailyKLine"
        )
        payload = await _get_json(client, url, params={"symbol": meta.sina_fut})
        return parse_sina_futures_kline_rows(payload, meta.symbol, start_date, end_date)

    async def fetch_commodity_bars(
        self,
        meta: CommodityMeta,
        start_date: dt.date,
        end_date: dt.date,
    ) -> pl.DataFrame:
        """合并东方财富现货基差与新浪期货 OHLCV/持仓数据 / Merge Eastmoney spot basis with Sina futures OHLCV and open interest."""
        if not meta.em_code and not meta.sina_fut:
            return pl.DataFrame()
        async with create_ipv4_client(headers=_HEADERS, timeout=self.timeout) as client:
            spot_df = await self._fetch_em_spot_futures(client, meta, start_date, end_date)
            fut_df = await self._fetch_sina_futures(client, meta, start_date, end_date)

        if spot_df.is_empty():
            return fut_df
        if fut_df.is_empty():
            return spot_df

        # 用新浪期货的 OHLCV 与期货收盘价补全现货序列缺失字段 / Enrich spot series with OHLCV & futures price from Sina where missing
        fut_sel = fut_df.select(
            [
                "trade_date",
                pl.col("ref_futures_price").alias("_fut_close"),
                pl.col("open").alias("_fut_open"),
                pl.col("high").alias("_fut_high"),
                pl.col("low").alias("_fut_low"),
                pl.col("volume").alias("_fut_vol"),
                pl.col("open_interest").alias("_fut_oi"),
            ]
        )
        joined = spot_df.join(fut_sel, on="trade_date", how="left").with_columns(
            [
                pl.coalesce(["ref_futures_price", "_fut_close"]).alias("ref_futures_price"),
                pl.coalesce(["open", "_fut_open"]).alias("open"),
                pl.coalesce(["high", "_fut_high"]).alias("high"),
                pl.coalesce(["low", "_fut_low"]).alias("low"),
                pl.coalesce(["volume", "_fut_vol"]).alias("volume"),
                pl.coalesce(["open_interest", "_fut_oi"]).alias("open_interest"),
            ]
        ).drop(
            ["_fut_close", "_fut_open", "_fut_high", "_fut_low", "_fut_vol", "_fut_oi"]
        )
        return joined
