"""本地确定性化工与大宗商品模拟价格提供器，用于离线演示与测试 / Deterministic chemical & commodity price simulator for offline demos and testing."""

from __future__ import annotations

import datetime as dt
import hashlib
import math
import random
from typing import Any

import polars as pl

from quant4me.core.models import CommodityMeta
from quant4me.providers.commodity_base import CommodityProvider

_BASE_PRICES: dict[str, float] = {
    "CHEM.PTA.SPOT": 5400.0,
    "CHEM.MEG.SPOT": 4500.0,
    "CHEM.PF.SPOT": 7200.0,
    "CHEM.PX.SPOT": 7900.0,
    "CHEM.SA.SPOT": 1950.0,
    "CHEM.FG.SPOT": 1520.0,
    "CHEM.PVC.SPOT": 5650.0,
    "CHEM.SH.SPOT": 2850.0,
    "CHEM.MA.SPOT": 2520.0,
    "CHEM.UR.SPOT": 2180.0,
    "CHEM.PP.SPOT": 7550.0,
    "CHEM.LLDPE.SPOT": 8300.0,
    "CHEM.EB.SPOT": 8850.0,
    "CHEM.MDI.SPOT": 17600.0,
    "CHEM.TIO2.SPOT": 15400.0,
    "CHEM.GLYPHOSATE.SPOT": 26800.0,
    "CHEM.DMC.SPOT": 13800.0,
    "CHEM.RU.SPOT": 15600.0,
}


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


class SeedCommodityProvider(CommodityProvider):
    """用于离线演示与测试的确定性化工及大宗商品价格模拟器 / Deterministic chemical & commodity price simulator for offline demos and testing."""

    name = "seed"

    def __init__(self, reference_end_date: dt.date | None = None) -> None:
        """初始化模拟提供器并对齐最近工作日作为基准截止日 / Initialize seed provider and align reference end date to latest weekday."""
        today = reference_end_date or dt.date.today()
        while today.weekday() >= 5:
            today -= dt.timedelta(days=1)
        self.end_date = today

    async def fetch_commodity_bars(
        self,
        meta: CommodityMeta,
        start_date: dt.date,
        end_date: dt.date,
    ) -> pl.DataFrame:
        """确定性生成指定大宗商品的周期性现货与基差模拟行情 / Deterministically generate cyclical spot and basis simulation bars for a commodity."""
        days = _generate_trading_days(start_date, min(end_date, self.end_date))
        if not days:
            return pl.DataFrame()

        seed_int = int(hashlib.md5(meta.symbol.encode()).hexdigest()[:8], 16)
        rng = random.Random(seed_int)
        base = _BASE_PRICES.get(meta.symbol, 5000.0)
        n = len(days)

        prices: list[float] = []
        # 构造确定性的周期走势，使雷达标签与化工周期共振稳定触发 / Deterministic cyclical regimes so radar tags & chem_cycle_resonance trigger reliably
        for i in range(n):
            t = i / max(1, n - 1)
            wave = math.sin(t * 4.5 * math.pi + (seed_int % 7)) * 0.16
            noise = rng.uniform(-0.005, 0.005)

            if meta.symbol in {"CHEM.SA.SPOT", "CHEM.MDI.SPOT", "CHEM.PTA.SPOT"}:
                # 经历较长低谷后在最后 18 个交易日走出清晰的底部反转反弹 / Prolonged trough followed by clean bottom-reversal rally over final 18 trading days
                if i < n - 25:
                    regime = -0.18 * math.sin(t * 2.2 * math.pi) - 0.10 * t
                elif i < n - 15:
                    regime = -0.24
                else:
                    step = i - (n - 15)
                    regime = -0.24 + step * 0.011
                p = base * (1.0 + regime + noise * 0.35)
            elif meta.symbol == "CHEM.PX.SPOT":
                # 临近末尾 PX 小幅走弱而 PTA 上行，形成清晰的 PTA 加工价差走阔 / PX softens slightly near end while PTA rises -> PTA processing spread widens cleanly
                if i >= n - 18:
                    regime = 0.04 - (i - (n - 18)) * 0.004
                else:
                    regime = wave * 0.6
                p = base * (1.0 + regime + noise * 0.35)
            elif meta.symbol in {"CHEM.PP.SPOT", "CHEM.TIO2.SPOT"}:
                # 稳步上行突破并创 60 日新高 / Steady upward breakout hitting 60-day highs
                regime = 0.08 * math.sin(t * 3.0 * math.pi) + (0.14 if i > n - 30 else 0.0) * (
                    max(0, i - (n - 30)) / 30.0
                )
                p = base * (1.0 + regime + noise * 0.4)
            else:
                p = base * (1.0 + wave + noise)

            prices.append(round(max(base * 0.4, p), 2))

        rows: list[dict[str, Any]] = []
        has_fut = bool(meta.sina_fut or meta.em_code)
        for i, td in enumerate(days):
            p = prices[i]
            prev = prices[i - 1] if i > 0 else p
            pct = round((p / prev - 1.0) * 100.0, 2) if i > 0 and prev > 0 else 0.0
            if has_fut:
                # 现货升贴水周期 / Spot premium/discount cycle
                basis_pct = 0.025 * math.sin(i / 25.0 + (seed_int % 5))
                if meta.symbol == "CHEM.SA.SPOT" and i >= n - 10:
                    basis_pct = 0.062  # 临近末尾保持较高现货升水 / High spot premium near end
                fut_p = round(p / (1.0 + basis_pct), 2)
                basis = round(p - fut_p, 2)
                basis_rate = round(basis / p * 100.0, 2)
            else:
                fut_p = None
                basis = None
                basis_rate = None

            rows.append(
                {
                    "symbol": meta.symbol,
                    "trade_date": td,
                    "price": p,
                    "ref_futures_price": fut_p,
                    "basis": basis,
                    "basis_rate": basis_rate,
                    "open": round(p * 0.996, 2) if has_fut else None,
                    "high": round(p * 1.008, 2) if has_fut else None,
                    "low": round(p * 0.992, 2) if has_fut else None,
                    "volume": round(12000.0 + rng.uniform(0, 8000.0), 1) if has_fut else None,
                    "open_interest": round(85000.0 + rng.uniform(0, 15000.0), 1) if has_fut else None,
                    "pct_chg": pct,
                    "source": "seed",
                }
            )
        return pl.DataFrame(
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
