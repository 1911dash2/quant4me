"""腾讯财经 HTTP 行情数据提供器，支持 K 线与批量快照元数据查询 / HTTP provider using Tencent Finance K-line and batch quote metadata endpoints."""

from __future__ import annotations

import datetime as dt
import re
from typing import Any

import polars as pl

from quant4me.core.models import (
    infer_board,
    infer_is_st,
    normalize_symbol,
    to_tencent_code,
)
from quant4me.providers.base import DataProvider
from quant4me.providers.http_client import create_ipv4_client
from quant4me.providers.validator import validate_bars_df

_HEADERS = {
    "User-Agent": "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 Chrome/126.0 Safari/537.36",
    "Referer": "https://gu.qq.com/",
}


class TencentProvider(DataProvider):
    """基于腾讯财经 K 线与行情接口的 HTTP 数据提供器 / HTTP provider using Tencent Finance K-line and quote endpoints."""

    name = "tencent"

    def __init__(self, timeout: float = 8.0) -> None:
        """初始化腾讯财经提供器与请求超时 / Initialize Tencent Finance provider with HTTP timeout."""
        self.timeout = timeout

    async def fetch_stock_list(self) -> pl.DataFrame:
        """腾讯源不提供全量列表接口，返回空 DataFrame / Tencent endpoint does not provide full stock list; returns empty DataFrame."""
        return pl.DataFrame()

    async def fetch_quotes_meta(self, symbols: list[str]) -> pl.DataFrame:
        """批量查询个股实时快照中的名称与板块元数据 / Batch fetch stock name and board metadata from Tencent quote snapshots."""
        if not symbols:
            return pl.DataFrame()
        now_iso = dt.datetime.now().isoformat(timespec="seconds")
        rows: list[dict[str, Any]] = []
        async with create_ipv4_client(headers=_HEADERS, timeout=self.timeout) as client:
            for i in range(0, len(symbols), 60):
                batch = symbols[i : i + 60]
                q_param = ",".join(to_tencent_code(s) for s in batch)
                resp = await client.get(f"https://qt.gtimg.cn/q={q_param}")
                resp.raise_for_status()
                text = resp.content.decode("gbk", errors="ignore")
                for line in text.strip().split(";"):
                    m = re.match(r'v_([a-z]{2}\d+)="(.*)"', line.strip())
                    if not m:
                        continue
                    fields = m.group(2).split("~")
                    if len(fields) < 4:
                        continue
                    norm = normalize_symbol(m.group(1))
                    name = fields[1].strip()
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
        """拉取个股不复权与前复权日线行情并推算复权因子 / Fetch raw and QFQ daily bars for a symbol and derive adj_factor."""
        norm = normalize_symbol(symbol)
        tx_code = to_tencent_code(norm)
        # 提前多拉取 14 天，确保 start_date 当日或之后的首根 K 线拥有准确前收盘价 / Fetch slightly earlier so the first bar on/after start_date has an accurate prev_close
        query_start = start_date - dt.timedelta(days=14)
        s_str = query_start.isoformat()
        e_str = end_date.isoformat()

        async with create_ipv4_client(headers=_HEADERS, timeout=self.timeout) as client:
            raw_url = (
                f"https://web.ifzq.gtimg.cn/appstock/app/fqkline/get"
                f"?param={tx_code},day,{s_str},{e_str},950,"
            )
            qfq_url = (
                f"https://web.ifzq.gtimg.cn/appstock/app/fqkline/get"
                f"?param={tx_code},day,{s_str},{e_str},950,qfq"
            )
            raw_resp = await client.get(raw_url)
            raw_resp.raise_for_status()
            raw_json = raw_resp.json()

            qfq_map: dict[str, float] = {}
            try:
                qfq_resp = await client.get(qfq_url)
                if qfq_resp.status_code == 200:
                    qfq_data = qfq_resp.json().get("data", {}).get(tx_code, {})
                    for item in qfq_data.get("qfqday") or qfq_data.get("day") or []:
                        if len(item) >= 3:
                            qfq_map[item[0]] = float(item[2])
            except Exception:
                qfq_map = {}

        stock_node = raw_json.get("data", {}).get(tx_code, {})
        day_rows = stock_node.get("day") or []
        if not day_rows:
            return pl.DataFrame()

        parsed: list[dict[str, Any]] = []
        prev_close: float | None = None
        for item in day_rows:
            if len(item) < 6:
                continue
            d_str = str(item[0])[:10]
            td = dt.date.fromisoformat(d_str)
            o = float(item[1])
            c = float(item[2])
            h = float(item[3])
            l = float(item[4])
            vol = float(item[5])  # 腾讯日线成交量单位为手 / Tencent daily volume is in lots (手)
            amount = 0.0
            if len(item) >= 9 and isinstance(item[8], (int, float, str)):
                try:
                    amount = float(item[8]) * 10000.0
                except ValueError:
                    amount = 0.0
            if amount <= 0 and vol > 0:
                amount = round(vol * 100.0 * c, 2)

            pre_c = prev_close if prev_close is not None else o
            pct_chg = round((c / pre_c - 1.0) * 100.0, 2) if pre_c > 0 else 0.0
            prev_close = c

            if td < start_date or td > end_date:
                continue

            qfq_c = qfq_map.get(d_str)
            adj_factor = round(qfq_c / c, 6) if (qfq_c and c > 0) else 1.0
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
                    "turnover": 0.0,
                    "adj_factor": adj_factor,
                    "is_suspended": vol <= 0,
                }
            )

        return validate_bars_df(pl.DataFrame(parsed)) if parsed else pl.DataFrame()
