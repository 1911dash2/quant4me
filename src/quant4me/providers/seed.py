"""本地确定性 A 股模拟行情数据提供器，使用隔离的 999xxx 测试代码 / Deterministic local A-share market simulator using isolated 999xxx test symbols."""

from __future__ import annotations

import datetime as dt
import hashlib
import math
import random

import polars as pl

from quant4me.providers.base import DataProvider

# 使用 999xxx 合成测试代码，确保演示数据不会与真实 A 股代码混淆 / Synthetic 999xxx test-only symbols so demo data can never impersonate real A-share stocks
_SEED_STOCKS: list[tuple[str, str, str | None, str, bool]] = [
    ("999001.SH", "[演示]沪主龙头A", "2001-08-27", "sh_main", False),
    ("999002.SH", "[演示]沪主金融B", "2007-03-01", "sh_main", False),
    ("999003.SH", "[演示]沪主银行C", "2002-04-09", "sh_main", False),
    ("999004.SH", "[演示]沪主算力D", "2018-06-08", "sh_main", False),
    ("999005.SH", "[演示]沪主医药E", "2018-05-08", "sh_main", False),
    ("999006.SH", "[演示]沪主水电F", "2003-11-18", "sh_main", False),
    ("999007.SH", "[演示]沪主资源G", "2008-04-25", "sh_main", False),
    ("999008.SH", "[演示]沪主创新H", "2000-10-18", "sh_main", False),
    ("999009.SH", "[演示]沪主光伏I", "2012-04-11", "sh_main", False),
    ("999010.SH", "[演示]沪主芯片J", "2017-05-04", "sh_main", False),
    ("999101.SZ", "[演示]深主银行A", "1991-04-03", "sz_main", False),
    ("999102.SZ", "[演示]深主电车B", "2011-06-30", "sz_main", False),
    ("999103.SZ", "[演示]深主消费C", "1998-04-27", "sz_main", False),
    ("999104.SZ", "[演示]深主安防D", "2010-05-28", "sz_main", False),
    ("999105.SZ", "[演示]深主家电E", "2013-09-18", "sz_main", False),
    ("999106.SZ", "[演示]深主AI-F", "2008-05-12", "sz_main", False),
    ("999107.SZ", "[演示]深主果链G", "2010-09-15", "sz_main", False),
    ("999108.SZ", "[演示]深主制造H", "1996-11-18", "sz_main", False),
    ("999201.SZ", "[演示]创业电池A", "2018-06-11", "chinext", False),
    ("999202.SZ", "[演示]创业券商B", "2010-03-19", "chinext", False),
    ("999203.SZ", "[演示]创业工控C", "2010-09-28", "chinext", False),
    ("999204.SZ", "[演示]创业光模D", "2012-04-10", "chinext", False),
    ("999205.SZ", "[演示]创业游戏E", "2015-01-21", "chinext", False),
    ("999206.SZ", "[演示]创业软件F", "2022-07-29", "chinext", False),
    ("999301.SH", "[演示]科创晶圆A", "2020-07-16", "star", False),
    ("999302.SH", "[演示]科创办公B", "2019-11-18", "star", False),
    ("999303.SH", "[演示]科创芯片C", "2022-08-12", "star", False),
    ("999304.SH", "[演示]科创算力D", "2020-07-20", "star", False),
    ("999305.SH", "[演示]科创设备E", "2019-07-22", "star", False),
    ("999401.BJ", "[演示]北交数字A", "2020-07-27", "bse", False),
    ("999402.BJ", "[演示]北交材料B", "2021-11-15", "bse", False),
    ("999403.BJ", "[演示]北交精工C", "2024-05-30", "bse", False),
    ("999501.SH", "[演示]*ST风险A", "1998-04-20", "sh_main", True),
    ("999502.SZ", "[演示]ST风险B", "2004-06-25", "sz_main", True),
    ("999601.SZ", "[演示]N新股样例", None, "chinext", False),
    ("999999.SH", "[演示]停牌样例", "2015-12-10", "sh_main", False),
]


def _generate_trading_days(start_date: dt.date, end_date: dt.date) -> list[dt.date]:
    """生成指定区间内的模拟交易日历（剔除周末与主要节假日） / Generate simulated trading days within date range (excluding weekends and major holidays)."""
    days: list[dt.date] = []
    cur = start_date
    while cur <= end_date:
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
    """基于隔离 999xxx 测试代码的确定性本地 A 股市场模拟器 / Deterministic local A-share market simulator using isolated 999xxx test symbols."""

    name = "seed"

    def __init__(self, reference_end_date: dt.date | None = None) -> None:
        """初始化模拟提供器并对齐最近工作日作为基准截止日 / Initialize seed provider and align reference end date to latest weekday."""
        today = reference_end_date or dt.date.today()
        while today.weekday() >= 5:
            today -= dt.timedelta(days=1)
        self.end_date = today

    async def fetch_stock_list(self) -> pl.DataFrame:
        """返回预设的 999xxx 演示股票列表 / Return preset 999xxx demo stock list."""
        now_iso = dt.datetime.now().isoformat(timespec="seconds")
        rows = []
        recent_ipo = (self.end_date - dt.timedelta(days=15)).isoformat()
        for symbol, name, list_date, board, is_st in _SEED_STOCKS:
            rows.append(
                {
                    "symbol": symbol,
                    "code": symbol.split(".", 1)[0],
                    "name": name,
                    "board": board,
                    "list_date": list_date or recent_ipo,
                    "is_st": is_st,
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
        """确定性生成指定模拟标的的日线 OHLCV 行情 / Deterministically generate daily OHLCV bars for a seed symbol."""
        norm = symbol.strip().upper()
        trading_days = _generate_trading_days(start_date, end_date)
        seed_int = int(hashlib.md5(norm.encode("utf-8")).hexdigest()[:8], 16)
        rng = random.Random(seed_int)

        if norm == "999601.SZ":
            trading_days = trading_days[-12:]

        base_price = 12.0 + (seed_int % 140)
        base_vol = float(45000 + (seed_int % 180000))
        price = base_price
        rows: list[dict] = []

        n = len(trading_days)
        t1_surge_symbols = {"999102.SZ", "999204.SZ", "999304.SH", "999401.BJ"}
        t2_surge_symbols = {"999004.SH", "999201.SZ", "999501.SH", "999601.SZ"}
        shrink_surge_symbols = {"999001.SH", "999106.SZ"}

        for idx, td in enumerate(trading_days):
            daily_ret = rng.gauss(0.0005, 0.021)
            vol_mult = rng.uniform(0.75, 1.32)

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
                    daily_ret += 0.006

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
                        vol_mult = 2.65 + (seed_int % 4) * 0.18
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

            if norm == "999999.SH" and idx == n - 1:
                open_p = high_p = low_p = close = pre_close
                pct_chg = 0.0
                vol = 0.0
                is_susp = True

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

    async def fetch_valuation_bars(
        self,
        symbol: str,
        start_date: dt.date,
        end_date: dt.date,
    ) -> pl.DataFrame:
        """确定性生成 999xxx 模拟标的的日频估值与市值序列 / Deterministically generate daily valuation and market cap series for 999xxx seed symbols."""
        norm = symbol.strip().upper()
        if not norm.startswith("999"):
            return pl.DataFrame()
        bars = await self.fetch_daily_bars(norm, start_date, end_date)
        if bars.is_empty():
            return pl.DataFrame()
        seed_int = int(hashlib.sha256(norm.encode()).hexdigest()[:8], 16)
        base_pe = 12.0 + (seed_int % 38)
        base_pb = 1.0 + ((seed_int >> 4) % 40) * 0.1
        base_ps = 1.5 + ((seed_int >> 8) % 60) * 0.12
        base_pcf = 8.0 + ((seed_int >> 12) % 25)
        total_shares_yi = 3.0 + ((seed_int >> 16) % 35)
        circ_ratio = 0.65 + ((seed_int >> 20) % 30) * 0.01

        first_close = float(bars["close"][0]) or 10.0
        rows: list[dict[str, object]] = []
        for r in bars.iter_rows(named=True):
            ratio = float(r["close"]) / first_close if first_close > 0 else 1.0
            total_mv = round(float(r["close"]) * total_shares_yi, 4)
            circ_mv = round(total_mv * circ_ratio, 4)
            rows.append(
                {
                    "symbol": norm,
                    "trade_date": r["trade_date"],
                    "pe_ttm": round(base_pe * ratio, 2),
                    "pb_mrq": round(base_pb * ratio, 2),
                    "ps_ttm": round(base_ps * ratio, 2),
                    "pcf_ttm": round(base_pcf * ratio, 2),
                    "total_mv": total_mv,
                    "circ_mv": circ_mv,
                    "source": "seed",
                }
            )
        return pl.DataFrame(rows)

    async def fetch_index_bars(
        self,
        index_symbol: str,
        start_date: dt.date,
        end_date: dt.date,
    ) -> pl.DataFrame:
        """确定性生成基准指数的模拟日线行情 / Deterministically generate simulated daily bars for benchmark indices."""
        norm = index_symbol.strip().upper()
        names = {
            "000300.SH": "沪深300",
            "000905.SH": "中证500",
            "000001.SH": "上证指数",
            "399006.SZ": "创业板指",
        }
        trading_days = _generate_trading_days(start_date, min(end_date, self.end_date))
        if not trading_days:
            return pl.DataFrame()
        seed_int = int(hashlib.sha256(norm.encode()).hexdigest()[:8], 16)
        rng = random.Random(seed_int)
        level = 3600.0 if norm == "000300.SH" else 5200.0
        rows: list[dict[str, object]] = []
        for td in trading_days:
            ret = rng.gauss(0.0003, 0.011)
            open_p = round(level * (1.0 + rng.uniform(-0.004, 0.004)), 2)
            close_p = round(max(500.0, level * (1.0 + ret)), 2)
            high_p = round(max(open_p, close_p) * (1.0 + abs(rng.gauss(0.003, 0.003))), 2)
            low_p = round(min(open_p, close_p) * (1.0 - abs(rng.gauss(0.003, 0.003))), 2)
            pct = round((close_p / level - 1.0) * 100.0, 2)
            rows.append(
                {
                    "symbol": norm,
                    "name": names.get(norm, norm),
                    "trade_date": td,
                    "open": open_p,
                    "high": high_p,
                    "low": low_p,
                    "close": close_p,
                    "pct_chg": pct,
                    "volume": round(1.2e8 * rng.uniform(0.8, 1.4), 2),
                    "amount": round(2.5e11 * rng.uniform(0.8, 1.4), 2),
                    "source": "seed",
                }
            )
            level = close_p
        return pl.DataFrame(rows)
