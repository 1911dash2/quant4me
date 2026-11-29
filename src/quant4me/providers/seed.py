from __future__ import annotations

import datetime as dt
import hashlib
import math
import random

import polars as pl

from quant4me.core.models import infer_board, infer_is_st, normalize_symbol
from quant4me.providers.base import DataProvider

# Showcase universe covering sh_main, sz_main, chinext, star, bse, *ST, and newly listed stocks
_SEED_STOCKS: list[tuple[str, str, str | None]] = [
    ("600519", "贵州茅台", "2001-08-27"),
    ("601318", "中国平安", "2007-03-01"),
    ("600036", "招商银行", "2002-04-09"),
    ("601138", "工业富联", "2018-06-08"),
    ("603259", "药明康德", "2018-05-08"),
    ("600900", "长江电力", "2003-11-18"),
    ("601899", "紫金矿业", "2008-04-25"),
    ("600276", "恒瑞医药", "2000-10-18"),
    ("601012", "隆基绿能", "2012-04-11"),
    ("603501", "韦尔股份", "2017-05-04"),
    ("000001", "平安银行", "1991-04-03"),
    ("002594", "比亚迪", "2011-06-30"),
    ("000858", "五粮液", "1998-04-27"),
    ("002415", "海康威视", "2010-05-28"),
    ("000333", "美的集团", "2013-09-18"),
    ("002230", "科大讯飞", "2008-05-12"),
    ("002475", "立讯精密", "2010-09-15"),
    ("000651", "格力电器", "1996-11-18"),
    ("300750", "宁德时代", "2018-06-11"),
    ("300059", "东方财富", "2010-03-19"),
    ("300124", "汇川技术", "2010-09-28"),
    ("300308", "中际旭创", "2012-04-10"),
    ("300418", "昆仑万维", "2015-01-21"),
    ("301269", "华大九天", "2022-07-29"),
    ("688981", "中芯国际", "2020-07-16"),
    ("688111", "金山办公", "2019-11-18"),
    ("688041", "海光信息", "2022-08-12"),
    ("688256", "寒武纪", "2020-07-20"),
    ("688012", "中微公司", "2019-07-22"),
    ("830799", "艾融软件", "2020-07-27"),
    ("835185", "贝特瑞", "2021-11-15"),
    ("920002", "万达轴承", "2024-05-30"),
    ("600122", "*ST宏图", "1998-04-20"),
    ("002005", "ST德豪", "2004-06-25"),
    ("301588", "N新锐科技", None),  # Will be set to recent IPO (15 days ago)
    ("603999", "读者停牌", "2015-12-10"),  # Suspended on latest date
]


def _generate_trading_days(start_date: dt.date, end_date: dt.date) -> list[dt.date]:
    days: list[dt.date] = []
    cur = start_date
    while cur <= end_date:
        # Weekdays excluding simple fixed holiday days (Jan 1, May 1-3, Oct 1-5)
        if cur.weekday() < 5:
            is_holiday = (
                (cur.month == 1 and cur.day == 1)
                or (cur.month == 5 and 1 <= cur.day <= 3)
                or (cur.month == 10 and 1 <= cur.day <= 5)
            )
            if not is_holiday:
                days.append(cur)
        cur += dt.timedelta(days=1)
    return days


class SeedDataProvider(DataProvider):
    """Deterministic local A-share market simulator for 0-wait testing & showcase."""

    name = "seed"

    def __init__(self, reference_end_date: dt.date | None = None) -> None:
        today = reference_end_date or dt.date.today()
        # Snap to latest weekday
        while today.weekday() >= 5:
            today -= dt.timedelta(days=1)
        self.end_date = today

    async def fetch_stock_list(self) -> pl.DataFrame:
        now_iso = dt.datetime.now().isoformat(timespec="seconds")
        rows = []
        recent_ipo = (self.end_date - dt.timedelta(days=15)).isoformat()
        for code, name, list_date in _SEED_STOCKS:
            symbol = normalize_symbol(code)
            rows.append(
                {
                    "symbol": symbol,
                    "code": code,
                    "name": name,
                    "board": infer_board(symbol),
                    "list_date": list_date or recent_ipo,
                    "is_st": infer_is_st(name),
                    "updated_at": now_iso,
                }
            )
        return pl.DataFrame(rows)

    async def fetch_daily_bars(
        self,
        symbol: str,
        start_date: dt.date,
        end_date: dt.date,
    ) -> pl.DataFrame:
        norm = normalize_symbol(symbol)
        trading_days = _generate_trading_days(start_date, end_date)
        seed_int = int(hashlib.md5(norm.encode("utf-8")).hexdigest()[:8], 16)
        rng = random.Random(seed_int)

        if norm == "301588.SZ":
            trading_days = trading_days[-12:]

        base_price = 12.0 + (seed_int % 140)
        base_vol = float(45000 + (seed_int % 180000))  # lots (手)
        price = base_price
        rows: list[dict] = []

        # Deterministic showcase patterns on latest trading days
        n = len(trading_days)
        t1_surge_symbols = {"002594.SZ", "300308.SZ", "688256.SH", "830799.BJ"}
        t2_surge_symbols = {"601138.SH", "300750.SZ", "600122.SH", "301588.SZ"}
        shrink_surge_symbols = {"600519.SH", "002230.SZ"}

        for idx, td in enumerate(trading_days):
            daily_ret = rng.gauss(0.0005, 0.021)
            vol_mult = rng.uniform(0.75, 1.32)

            # Plant realistic periodic spikes across 3-year history for Evaluator stats
            if 20 < idx < n - 12:
                cycle = (idx + seed_int) % 47
                if cycle == 0:
                    vol_mult = 0.55
                    daily_ret = rng.uniform(-0.012, 0.012)
                elif cycle == 1 and (seed_int % 2 == 0):
                    vol_mult = 2.35
                    daily_ret = rng.uniform(0.025, 0.068)
                elif cycle == 2 and (seed_int % 2 == 1):
                    vol_mult = 3.25
                    daily_ret = rng.uniform(0.032, 0.085)
                elif 3 <= cycle <= 7:
                    # Slight positive momentum drift after shrink+surge
                    daily_ret += 0.006

            # Plant clear showcase hits at latest date (n - 1)
            if n >= 15:
                if norm in t1_surge_symbols:
                    if idx == n - 2:
                        vol_mult = 0.85
                        daily_ret = -0.008
                    elif idx == n - 1:
                        vol_mult = 2.25 + (seed_int % 5) * 0.12
                        daily_ret = 0.048 + (seed_int % 3) * 0.012
                elif norm in t2_surge_symbols:
                    if idx == n - 3:
                        vol_mult = 0.72
                        daily_ret = -0.011
                    elif idx == n - 2:
                        vol_mult = 1.48
                        daily_ret = 0.012
                    elif idx == n - 1:
                        vol_mult = 2.65 + (seed_int % 4) * 0.18  # <2x vs T-1, >=3.6x vs T-2
                        daily_ret = 0.062 + (seed_int % 3) * 0.011
                elif norm in shrink_surge_symbols:
                    if idx == n - 3:
                        vol_mult = 0.48
                        daily_ret = 0.004
                    elif idx == n - 2:
                        vol_mult = 0.90
                        daily_ret = 0.012
                    elif idx == n - 1:
                        vol_mult = 2.20
                        daily_ret = 0.055

            pre_close = price
            close = max(1.5, round(pre_close * (1.0 + daily_ret), 2))
            pct_chg = round((close / pre_close - 1.0) * 100.0, 2)
            open_p = round(pre_close * (1.0 + rng.uniform(-0.008, 0.008)), 2)
            high_p = round(max(open_p, close) * (1.0 + abs(rng.gauss(0.006, 0.005))), 2)
            low_p = round(min(open_p, close) * (1.0 - abs(rng.gauss(0.006, 0.005))), 2)
            vol = round(base_vol * vol_mult, 2)
            is_susp = False

            if norm == "603999.SH" and idx == n - 1:
                # Suspended on latest date
                open_p = high_p = low_p = close = pre_close
                pct_chg = 0.0
                vol = 0.0
                is_susp = True

            # Slightly compress narrow range on shrink_surge anchor day T
            if norm in shrink_surge_symbols and idx == n - 3:
                open_p = round(close * 0.996, 2)
                high_p = round(close * 1.012, 2)
                low_p = round(close * 0.988, 2)

            amount = round(vol * 100.0 * ((open_p + close) / 2.0), 2)
            turnover = round(min(35.0, max(0.0, (vol / base_vol) * rng.uniform(1.1, 3.2))), 2)
            if is_susp:
                amount = 0.0
                turnover = 0.0

            adj_factor = 1.0 + 0.08 * math.floor(idx / 240)

            rows.append(
                {
                    "symbol": norm,
                    "trade_date": td,
                    "open": open_p,
                    "high": high_p,
                    "low": low_p,
                    "close": close,
                    "pre_close": round(pre_close, 2),
                    "pct_chg": pct_chg,
                    "volume": vol,
                    "amount": amount,
                    "turnover": turnover,
                    "adj_factor": round(adj_factor, 4),
                    "is_suspended": is_susp,
                }
            )
            price = close

        return pl.DataFrame(rows)
