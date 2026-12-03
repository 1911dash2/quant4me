"""生意社（100ppi）化工现货参考报价抓取与 HTML 解析提供器 / SunSirs (100ppi) chemical spot quote fetcher and HTML table parser."""

from __future__ import annotations

import datetime as dt
from html.parser import HTMLParser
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
    "Referer": "https://www.100ppi.com/",
}


class _TableParser(HTMLParser):
    """基于标准库的极简 HTML 表格提取器，用于解析生意社历史报价页 / Minimal stdlib HTML table extractor for SunSirs price history pages."""

    def __init__(self) -> None:
        """初始化表格解析状态 / Initialize HTML table parser state."""
        super().__init__()
        self._in_tr = False
        self._in_cell = False
        self._current_row: list[str] = []
        self._current_cell: list[str] = []
        self.rows: list[list[str]] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        """处理表格行与单元格起始标签 / Handle table row and cell start tags."""
        t = tag.lower()
        if t == "tr":
            self._in_tr = True
            self._current_row = []
        elif self._in_tr and t in {"td", "th"}:
            self._in_cell = True
            self._current_cell = []

    def handle_endtag(self, tag: str) -> None:
        """处理表格行与单元格结束标签并收集行数据 / Handle table row and cell end tags and collect row cells."""
        t = tag.lower()
        if t in {"td", "th"} and self._in_cell:
            self._in_cell = False
            self._current_row.append("".join(self._current_cell).strip())
        elif t == "tr" and self._in_tr:
            self._in_tr = False
            if self._current_row:
                self.rows.append(self._current_row)

    def handle_data(self, data: str) -> None:
        """收集单元格内部文本内容 / Collect text content inside table cells."""
        if self._in_cell:
            self._current_cell.append(data)


def parse_sunsirs_html(
    html_text: str,
    symbol: str,
    start_date: dt.date,
    end_date: dt.date,
) -> pl.DataFrame:
    """从生意社 HTML 表格中提取 (交易日期, 价格) 行并构建标准化 DataFrame / Extract (trade_date, price) rows from SunSirs HTML tables."""
    parser = _TableParser()
    parser.feed(html_text)
    rows: list[dict[str, Any]] = []
    for cells in parser.rows:
        if len(cells) < 2:
            continue
        parsed_date: dt.date | None = None
        parsed_price: float | None = None
        for cell in cells:
            c = cell.strip()
            if parsed_date is None and len(c) >= 10:
                cand = c[:10].replace("/", "-")
                try:
                    parsed_date = dt.date.fromisoformat(cand)
                    continue
                except ValueError:
                    pass
            if parsed_price is None:
                cleaned = c.replace(",", "").replace("元/吨", "").strip()
                try:
                    val = float(cleaned)
                    if val > 0:
                        parsed_price = val
                except ValueError:
                    pass
        if (
            parsed_date is not None
            and parsed_price is not None
            and start_date <= parsed_date <= end_date
        ):
            rows.append(
                {
                    "symbol": symbol,
                    "trade_date": parsed_date,
                    "price": parsed_price,
                    "ref_futures_price": None,
                    "basis": None,
                    "basis_rate": None,
                    "open": None,
                    "high": None,
                    "low": None,
                    "volume": None,
                    "open_interest": None,
                    "pct_chg": None,
                    "source": "sunsirs",
                }
            )
    if not rows:
        return pl.DataFrame()
    return (
        pl.DataFrame(
            rows,
            schema_overrides={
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
            },
        )
        .unique(subset=["symbol", "trade_date"], keep="last")
        .sort("trade_date")
    )


class SunsirsCommodityProvider(CommodityProvider):
    """通过纯 httpx 从生意社（100ppi）抓取近期化工现货参考报价 / Fetch recent chemical spot reference quotes from 100ppi (SunSirs) via pure httpx."""

    name = "sunsirs"

    def __init__(self, timeout: float = 8.0) -> None:
        """初始化生意社提供器与请求超时 / Initialize SunSirs provider with HTTP timeout."""
        self.timeout = timeout

    async def fetch_commodity_bars(
        self,
        meta: CommodityMeta,
        start_date: dt.date,
        end_date: dt.date,
    ) -> pl.DataFrame:
        """抓取并解析指定化工品种的生意社现货报价历史 / Fetch and parse SunSirs spot quote history for a commodity."""
        if not meta.sunsirs_code:
            return pl.DataFrame()
        url = f"https://www.100ppi.com/price/plist-{meta.sunsirs_code}-1.html"
        try:
            async with create_ipv4_client(headers=_HEADERS, timeout=self.timeout) as client:
                resp = await client.get(url)
                resp.raise_for_status()
                html = resp.text
        except (httpx.HTTPError, ValueError):
            return pl.DataFrame()

        return parse_sunsirs_html(html, meta.symbol, start_date, end_date)
