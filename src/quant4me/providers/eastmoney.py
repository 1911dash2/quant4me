"""东方财富主数据源提供器，支持 A 股全量列表、原始/后复权日线及精确涨跌幅与换手率 / Eastmoney primary provider supporting full A-share list, raw/HFQ bars, and exact pct_chg & turnover."""

from __future__ import annotations

import asyncio
import datetime as dt
from typing import Any

import httpx
import polars as pl

from quant4me.core.models import (
    infer_board,
    infer_is_st,
    normalize_symbol,
    to_eastmoney_secid,
)
from quant4me.providers.base import DataProvider
from quant4me.providers.http_client import create_ipv4_client
from quant4me.providers.validator import validate_bars_df

_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"
    ),
    "Referer": "https://quote.eastmoney.com/",
}


def _parse_em_list_date(raw_val: Any) -> str | None:
    """将东方财富 YYYYMMDD 上市日期格式解析为 ISO 日期字符串 / Parse Eastmoney YYYYMMDD listing date into ISO date string."""
    s = str(raw_val or "").strip()
    if len(s) == 8 and s.isdigit():
        return f"{s[:4]}-{s[4:6]}-{s[6:8]}"
    return None


def _extract_diff_items(data: dict[str, Any]) -> list[dict[str, Any]]:
    """从东方财富分页响应中提取 diff 列表项 / Extract diff item dicts from Eastmoney paginated response."""
    diff = data.get("diff") or []
    if isinstance(diff, dict):
        return [v for v in diff.values() if isinstance(v, dict)]
    if isinstance(diff, list):
        return [v for v in diff if isinstance(v, dict)]
    return []


async def _get_json_with_retry(
    client: httpx.AsyncClient,
    url: str,
    params: dict[str, Any],
    retries: int = 4,
) -> dict[str, Any]:
    """带重试与指数退避的异步 GET JSON 请求 / Perform async HTTP GET JSON request with exponential retry backoff."""
    last_exc: Exception | None = None
    for attempt in range(retries):
        try:
            resp = await client.get(url, params=params)
            resp.raise_for_status()
            payload = resp.json()
            return payload if isinstance(payload, dict) else {}
        except (httpx.HTTPError, ValueError) as exc:
            last_exc = exc
            if attempt >= retries - 1:
                raise
            await asyncio.sleep(0.35 * (2**attempt))
    assert last_exc is not None
    raise last_exc


class EastmoneyProvider(DataProvider):
    """东方财富主数据源提供器，支持 A 股全量列表、原始/后复权日线及精确涨跌幅与换手率 / Eastmoney primary provider supporting full A-share list, raw/HFQ bars, exact pct_chg & turnover."""

    name = "eastmoney"

    def __init__(self, timeout: float = 10.0) -> None:
        """初始化东方财富提供器与请求超时 / Initialize Eastmoney provider with HTTP timeout."""
        self.timeout = timeout

    async def fetch_stock_list(self) -> pl.DataFrame:
        """分页并发拉取 A 股全量股票列表 / Concurrently fetch full A-share stock list via paginated API."""
        now_iso = dt.datetime.now().isoformat(timespec="seconds")
        url = "https://push2.eastmoney.com/api/qt/clist/get"
        page_size = 100
        base_params = {
            "pz": page_size,
            "po": 0,
            "np": 1,
            "ut": "bd1d9ddb04089700cf9c27f6f7426281",
            "fltt": 2,
            "invt": 2,
            "fid": "f12",
            "fs": "m:0+t:6,m:0+t:80,m:1+t:2,m:1+t:23,m:0+t:81+s:2048",
            "fields": "f12,f14,f26",
        }
        all_items: list[dict[str, Any]] = []
        async with create_ipv4_client(headers=_HEADERS, timeout=self.timeout) as client:
            payload1 = await _get_json_with_retry(client, url, {**base_params, "pn": 1})
            data1 = payload1.get("data") or {}
            total = int(data1.get("total") or 0)
            diff1 = _extract_diff_items(data1)
            if not diff1:
                return pl.DataFrame()
            all_items.extend(diff1)

            step = len(diff1)
            if total > step:
                total_pages = min(100, (total + step - 1) // step)
                sem = asyncio.Semaphore(6)

                async def _fetch_page(page_no: int) -> list[dict[str, Any]]:
                    """拉取指定页码的股票列表分片 / Fetch a single page of stock list items."""
                    async with sem:
                        payload = await _get_json_with_retry(
                            client, url, {**base_params, "pn": page_no}
                        )
                        return _extract_diff_items(payload.get("data") or {})

                rest_pages = await asyncio.gather(
                    *(_fetch_page(p) for p in range(2, total_pages + 1))
                )
                for page_items in rest_pages:
                    all_items.extend(page_items)

        rows: list[dict[str, Any]] = []
        seen: set[str] = set()
        for item in all_items:
            code = str(item.get("f12", "")).strip()
            name = str(item.get("f14", "")).strip()
            if not code or name.startswith("PT") or name.endswith("退") or "退市" in name:
                continue
            norm = normalize_symbol(code)
            if norm in seen:
                continue
            seen.add(norm)
            rows.append(
                {
                    "symbol": norm,
                    "code": norm.split(".", 1)[0],
                    "name": name,
                    "board": infer_board(norm),
                    "list_date": _parse_em_list_date(item.get("f26")),
                    "is_st": infer_is_st(name),
                    "updated_at": now_iso,
                }
            )
        return pl.DataFrame(rows) if rows else pl.DataFrame()

    async def fetch_daily_bars(
        self,
        symbol: str,
        start_date: dt.date,
        end_date: dt.date,
    ) -> pl.DataFrame:
        """拉取个股不复权日线行情并基于除权前收价计算标准等比复权因子 / Fetch raw daily bars and compute geometric adj_factor from official ex-dividend pre_close."""
        norm = normalize_symbol(symbol)
        secid = to_eastmoney_secid(norm)
        url = "https://push2his.eastmoney.com/api/qt/stock/kline/get"
        # 提前多拉取 10 天以保证窗口首日可比对前收除权 / Query 10 days earlier so the first bar in range can detect ex-dividend gaps
        query_start = start_date - dt.timedelta(days=10)
        base_params = {
            "secid": secid,
            "ut": "fa5fd1943c7b386f172d6893dbfba10b",
            "fields1": "f1,f2,f3,f4,f5,f6",
            "fields2": "f51,f52,f53,f54,f55,f56,f57,f58,f59,f60,f61",
            "klt": "101",
            "beg": query_start.strftime("%Y%m%d"),
            "end": end_date.strftime("%Y%m%d"),
            "smplmt": "10000",
            "lmt": "10000",
            "fqt": "0",
        }
        async with create_ipv4_client(headers=_HEADERS, timeout=self.timeout) as client:
            raw_payload = await _get_json_with_retry(client, url, base_params, retries=4)
            data_node = raw_payload.get("data")
            if data_node is None:
                if (end_date - start_date).days > 15:
                    raise RuntimeError(f"Eastmoney throttled empty data payload for {norm}")
                return pl.DataFrame()
            klines = data_node.get("klines") or []

        if not klines:
            return pl.DataFrame()

        parsed: list[dict[str, Any]] = []
        prev_active_close: float | None = None
        cur_af = 1.0
        for line in klines:
            parts = str(line).split(",")
            if len(parts) < 11:
                continue
            d_str = parts[0]
            td = dt.date.fromisoformat(d_str)
            o = float(parts[1])
            c = float(parts[2])
            h = float(parts[3])
            l = float(parts[4])
            vol = float(parts[5])  # 东方财富日线成交量单位为手 / Eastmoney daily kline volume is in lots (手)
            amount = float(parts[6])
            pct_chg = float(parts[8])
            chg = float(parts[9])
            turnover = float(parts[10])

            pre_c = round(c - chg, 2)
            if pre_c <= 0:
                pre_c = prev_active_close if prev_active_close is not None else o

            is_susp = vol <= 0
            if not is_susp:
                if (
                    prev_active_close is not None
                    and prev_active_close > 0
                    and pre_c > 0
                    and abs(pre_c - prev_active_close) >= 0.01
                    and abs(prev_active_close / pre_c - 1.0) >= 0.002
                ):
                    cur_af = round(cur_af * (prev_active_close / pre_c), 6)
                prev_active_close = c

            if td < start_date or td > end_date:
                continue

            parsed.append(
                {
                    "symbol": norm,
                    "trade_date": td,
                    "open": o,
                    "high": h,
                    "low": l,
                    "close": c,
                    "pre_close": pre_c,
                    "pct_chg": pct_chg,
                    "volume": vol,
                    "amount": amount,
                    "turnover": turnover,
                    "adj_factor": cur_af,
                    "is_suspended": is_susp,
                }
            )
        return validate_bars_df(pl.DataFrame(parsed)) if parsed else pl.DataFrame()
