from __future__ import annotations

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

_HEADERS = {
    "User-Agent": "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 Chrome/126.0 Safari/537.36",
    "Referer": "https://quote.eastmoney.com/",
}


class EastmoneyProvider(DataProvider):
    """Eastmoney provider supporting full A-share list and daily bars with turnover."""

    name = "eastmoney"

    def __init__(self, timeout: float = 15.0) -> None:
        self.timeout = timeout

    async def fetch_stock_list(self) -> pl.DataFrame:
        now_iso = dt.datetime.now().isoformat(timespec="seconds")
        url = "https://push2.eastmoney.com/api/qt/clist/get"
        rows: list[dict[str, Any]] = []
        page = 1
        page_size = 500
        async with httpx.AsyncClient(headers=_HEADERS, timeout=self.timeout) as client:
            while True:
                params = {
                    "pn": page,
                    "pz": page_size,
                    "po": 1,
                    "np": 1,
                    "ut": "bd1d9ddb04089700cf9c27f6f7426281",
                    "fltt": 2,
                    "invt": 2,
                    "fid": "f12",
                    "fs": "m:0+t:6,m:0+t:80,m:1+t:2,m:1+t:23,m:0+t:81+s:2048",
                    "fields": "f12,f14",
                }
                resp = await client.get(url, params=params)
                resp.raise_for_status()
                data = resp.json().get("data") or {}
                diff = data.get("diff") or []
                if not diff:
                    break
                for item in diff:
                    code = str(item.get("f12", "")).strip()
                    name = str(item.get("f14", "")).strip()
                    if not code:
                        continue
                    norm = normalize_symbol(code)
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
                if len(diff) < page_size:
                    break
                page += 1
        return pl.DataFrame(rows) if rows else pl.DataFrame()

    async def fetch_daily_bars(
        self,
        symbol: str,
        start_date: dt.date,
        end_date: dt.date,
    ) -> pl.DataFrame:
        norm = normalize_symbol(symbol)
        secid = to_eastmoney_secid(norm)
        url = "https://push2his.eastmoney.com/api/qt/stock/kline/get"
        params = {
            "secid": secid,
            "ut": "fa5fd1943c7b386f172d6893dbfba10b",
            "fields1": "f1,f2,f3,f4,f5,f6",
            "fields2": "f51,f52,f53,f54,f55,f56,f57,f58,f59,f60,f61",
            "klt": "101",
            "fqt": "0",
            "beg": start_date.strftime("%Y%m%d"),
            "end": end_date.strftime("%Y%m%d"),
            "smplmt": "1000",
        }
        async with httpx.AsyncClient(headers=_HEADERS, timeout=self.timeout) as client:
            resp = await client.get(url, params=params)
            resp.raise_for_status()
            klines = (resp.json().get("data") or {}).get("klines") or []

        if not klines:
            return pl.DataFrame()

        parsed: list[dict[str, Any]] = []
        prev_close: float | None = None
        for line in klines:
            parts = str(line).split(",")
            if len(parts) < 11:
                continue
            td = dt.date.fromisoformat(parts[0])
            o = float(parts[1])
            c = float(parts[2])
            h = float(parts[3])
            l = float(parts[4])
            vol = float(parts[5])  # Eastmoney daily kline volume is in lots (手)
            amount = float(parts[6])
            pct_chg = float(parts[8])
            turnover = float(parts[10])
            pre_c = prev_close if prev_close is not None else o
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
                    "adj_factor": 1.0,
                    "is_suspended": vol <= 0,
                }
            )
            prev_close = c
        return pl.DataFrame(parsed) if parsed else pl.DataFrame()
