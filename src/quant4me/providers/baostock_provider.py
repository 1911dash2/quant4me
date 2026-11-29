from __future__ import annotations

import asyncio
import datetime as dt
import threading
from typing import Any

import baostock as bs
import polars as pl

from quant4me.core.models import infer_board, infer_is_st, normalize_symbol
from quant4me.providers.base import DataProvider

_BS_LOCK = threading.Lock()


def _to_bs_code(symbol: str) -> str:
    norm = normalize_symbol(symbol)
    code, market = norm.split(".", 1)
    return f"{market.lower()}.{code}"


def _fetch_stock_list_sync() -> pl.DataFrame:
    now_iso = dt.datetime.now().isoformat(timespec="seconds")
    with _BS_LOCK:
        lg = bs.login()
        if lg.error_code != "0":
            raise RuntimeError(f"baostock login failed: {lg.error_msg}")
        try:
            # Try recent days in case today has no list yet
            rows: list[dict[str, Any]] = []
            for delta in range(0, 10):
                day = (dt.date.today() - dt.timedelta(days=delta)).isoformat()
                rs = bs.query_all_stock(day=day)
                if rs.error_code != "0":
                    continue
                data = []
                while rs.next():
                    data.append(rs.get_row_data())
                if data:
                    for item in data:
                        # fields: code, tradeStatus, code_name
                        bs_code = item[0]
                        name = item[2] if len(item) > 2 else ""
                        if not bs_code.startswith(("sh.6", "sz.0", "sz.3", "bj.")):
                            continue
                        market, code = bs_code.split(".", 1)
                        norm = normalize_symbol(f"{code}.{market.upper()}")
                        rows.append(
                            {
                                "symbol": norm,
                                "code": code,
                                "name": name,
                                "board": infer_board(norm),
                                "list_date": None,
                                "is_st": infer_is_st(name),
                                "updated_at": now_iso,
                            }
                        )
                    break
            return pl.DataFrame(rows) if rows else pl.DataFrame()
        finally:
            bs.logout()


def _fetch_daily_bars_sync(
    symbol: str,
    start_date: dt.date,
    end_date: dt.date,
) -> pl.DataFrame:
    norm = normalize_symbol(symbol)
    bs_code = _to_bs_code(norm)
    with _BS_LOCK:
        lg = bs.login()
        if lg.error_code != "0":
            raise RuntimeError(f"baostock login failed: {lg.error_msg}")
        try:
            rs = bs.query_history_k_data_plus(
                bs_code,
                "date,open,high,low,close,preclose,volume,amount,turn,pctChg,isST",
                start_date=start_date.isoformat(),
                end_date=end_date.isoformat(),
                frequency="d",
                adjustflag="3",  # raw unadjusted
            )
            if rs.error_code != "0":
                return pl.DataFrame()
            parsed: list[dict[str, Any]] = []
            while rs.next():
                row = rs.get_row_data()
                if not row or not row[0]:
                    continue
                td = dt.date.fromisoformat(row[0])
                o = float(row[1] or 0)
                h = float(row[2] or 0)
                l = float(row[3] or 0)
                c = float(row[4] or 0)
                pre_c = float(row[5] or o)
                # BaoStock volume is in shares (股); convert to lots (手 = 100股)
                vol_lots = round(float(row[6] or 0) / 100.0, 2)
                amount = float(row[7] or 0)
                turn = float(row[8] or 0) if row[8] else 0.0
                pct_chg = float(row[9] or 0) if row[9] else 0.0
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
                        "turnover": turn,
                        "adj_factor": 1.0,
                        "is_suspended": vol_lots <= 0,
                    }
                )
            return pl.DataFrame(parsed) if parsed else pl.DataFrame()
        finally:
            bs.logout()


class BaoStockProvider(DataProvider):
    """BaoStock provider acting as stable historical & metadata fallback."""

    name = "baostock"

    async def fetch_stock_list(self) -> pl.DataFrame:
        return await asyncio.wait_for(asyncio.to_thread(_fetch_stock_list_sync), timeout=10.0)

    async def fetch_daily_bars(
        self,
        symbol: str,
        start_date: dt.date,
        end_date: dt.date,
    ) -> pl.DataFrame:
        return await asyncio.wait_for(
            asyncio.to_thread(_fetch_daily_bars_sync, symbol, start_date, end_date),
            timeout=10.0,
        )
