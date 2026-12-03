"""新浪财经行情数据提供器，支持 A 股全量列表与日线 K 线拉取 / Sina Finance data provider supporting full A-share stock list and daily K-line history."""

from __future__ import annotations

import asyncio
import datetime as dt
from typing import Any

import polars as pl

from quant4me.core.models import infer_board, infer_is_st, normalize_symbol, to_tencent_code
from quant4me.providers.base import DataProvider
from quant4me.providers.http_client import create_ipv4_client
from quant4me.providers.validator import validate_bars_df

_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"
    ),
    "Referer": "https://finance.sina.com.cn/",
}

_SINA_COUNT_URL = (
    "https://vip.stock.finance.sina.com.cn/quotes_service/api/json_v2.php/"
    "Market_Center.getHQNodeStockCount"
)
_SINA_LIST_URL = (
    "https://vip.stock.finance.sina.com.cn/quotes_service/api/json_v2.php/"
    "Market_Center.getHQNodeData"
)
_SINA_KLINE_PRIMARY = (
    "https://money.finance.sina.com.cn/quotes_service/api/json_v2.php/"
    "CN_MarketData.getKLineData"
)
_SINA_KLINE_FALLBACK = (
    "https://quotes.sina.cn/cn/api/json_v2.php/CN_MarketDataService.getKLineData"
)


class SinaProvider(DataProvider):
    """新浪财经数据提供器，支持 A 股全量列表与日线 K 线历史 / Sina Finance provider supporting full A-share stock list and daily K-line history."""

    name = "sina"

    def __init__(self, timeout: float = 10.0) -> None:
        """初始化新浪财经提供器与请求超时 / Initialize Sina Finance provider with HTTP timeout."""
        self.timeout = timeout

    async def fetch_stock_list(self) -> pl.DataFrame:
        """分页并发拉取新浪沪深与北交所 A 股列表 / Concurrently fetch A-share stock list from Sina SH/SZ and BSE nodes."""
        now_iso = dt.datetime.now().isoformat(timespec="seconds")
        page_size = 100
        rows: list[dict[str, Any]] = []
        seen: set[str] = set()

        async with create_ipv4_client(headers=_HEADERS, timeout=self.timeout) as client:
            sem = asyncio.Semaphore(8)

            async def _fetch_node_page(node: str, page_no: int) -> list[dict[str, Any]]:
                """拉取指定市场节点的单页股票列表 / Fetch a single page of stock list items for a market node."""
                async with sem:
                    params = {
                        "page": page_no,
                        "num": page_size,
                        "sort": "symbol",
                        "asc": 1,
                        "node": node,
                    }
                    for attempt in range(2):
                        try:
                            resp = await client.get(_SINA_LIST_URL, params=params)
                            resp.raise_for_status()
                            payload = resp.json()
                            return payload if isinstance(payload, list) else []
                        except Exception:
                            if attempt == 1:
                                raise
                            await asyncio.sleep(0.2)
                return []

            for node in ("hs_a", "hs_bjs"):
                cnt_resp = await client.get(_SINA_COUNT_URL, params={"node": node})
                cnt_resp.raise_for_status()
                raw_cnt = cnt_resp.json()
                try:
                    count = int(str(raw_cnt).strip()) if raw_cnt not in (None, [], "") else 0
                except ValueError:
                    count = 0
                if count <= 0:
                    continue

                pages = min(80, (count + page_size - 1) // page_size)
                page_results = await asyncio.gather(
                    *(_fetch_node_page(node, p) for p in range(1, pages + 1))
                )
                for items in page_results:
                    for item in items:
                        if not isinstance(item, dict):
                            continue
                        raw_sym = str(item.get("symbol") or item.get("code") or "").strip()
                        name = str(item.get("name") or "").strip()
                        if (
                            not raw_sym
                            or name.startswith("PT")
                            or name.endswith("退")
                            or "退市" in name
                        ):
                            continue
                        norm = normalize_symbol(raw_sym)
                        if norm in seen:
                            continue
                        seen.add(norm)
                        rows.append(
                            {
                                "symbol": norm,
                                "code": norm.split(".", 1)[0],
                                "name": name,
                                "board": infer_board(norm),
                                "list_date": None,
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
        """拉取个股日线 K 线历史并转换为标准手单位 / Fetch daily K-line history for a symbol and normalize volume to lots."""
        norm = normalize_symbol(symbol)
        sina_sym = to_tencent_code(norm)
        params = {
            "symbol": sina_sym,
            "scale": "240",
            "ma": "no",
            "datalen": "2500",
        }
        rows: Any = None
        async with create_ipv4_client(headers=_HEADERS, timeout=self.timeout) as client:
            for url in (_SINA_KLINE_PRIMARY, _SINA_KLINE_FALLBACK):
                try:
                    resp = await client.get(url, params=params)
                    resp.raise_for_status()
                    payload = resp.json()
                    if isinstance(payload, list) and payload:
                        rows = payload
                        break
                except Exception:
                    if url == _SINA_KLINE_FALLBACK and rows is None:
                        raise

        if not isinstance(rows, list) or not rows:
            return pl.DataFrame()

        parsed: list[dict[str, Any]] = []
        prev_close: float | None = None
        for item in rows:
            d_str = str(item.get("day", ""))[:10]
            if not d_str:
                continue
            td = dt.date.fromisoformat(d_str)
            o = float(item["open"])
            h = float(item["high"])
            l = float(item["low"])
            c = float(item["close"])
            # 新浪成交量单位为股，统一换算为手（100 股）/ Sina volume is in shares (股); convert to lots (手 = 100股)
            vol_lots = round(float(item["volume"]) / 100.0, 2)
            pre_c = prev_close if prev_close is not None else o
            pct_chg = round((c / pre_c - 1.0) * 100.0, 2) if pre_c > 0 else 0.0
            amount = round(vol_lots * 100.0 * c, 2) if vol_lots > 0 else 0.0
            prev_close = c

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
                    "volume": vol_lots,
                    "amount": amount,
                    "turnover": 0.0,
                    "adj_factor": 1.0,
                    "is_suspended": vol_lots <= 0,
                }
            )
        return validate_bars_df(pl.DataFrame(parsed)) if parsed else pl.DataFrame()
