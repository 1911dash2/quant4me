from __future__ import annotations

import datetime as dt
from typing import Any

import polars as pl

from quant4me.core.models import normalize_symbol, to_tencent_code
from quant4me.providers.base import DataProvider
from quant4me.providers.http_client import create_ipv4_client
from quant4me.providers.validator import validate_bars_df

_HEADERS = {
    "User-Agent": "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 Chrome/126.0 Safari/537.36",
    "Referer": "https://finance.sina.com.cn/",
}


class SinaProvider(DataProvider):
    """Sina Finance daily K-line provider supporting full SH/SZ/BJ history."""

    name = "sina"

    def __init__(self, timeout: float = 8.0) -> None:
        self.timeout = timeout

    async def fetch_stock_list(self) -> pl.DataFrame:
        return pl.DataFrame()

    async def fetch_daily_bars(
        self,
        symbol: str,
        start_date: dt.date,
        end_date: dt.date,
    ) -> pl.DataFrame:
        norm = normalize_symbol(symbol)
        sina_sym = to_tencent_code(norm)
        url = "https://quotes.sina.cn/cn/api/json_v2.php/CN_MarketDataService.getKLineData"
        params = {
            "symbol": sina_sym,
            "scale": "240",
            "ma": "no",
            "datalen": "1000",
        }
        async with create_ipv4_client(headers=_HEADERS, timeout=self.timeout) as client:
            resp = await client.get(url, params=params)
            resp.raise_for_status()
            rows = resp.json()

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
            # Sina volume is in shares (股); convert to lots (手 = 100股)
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
