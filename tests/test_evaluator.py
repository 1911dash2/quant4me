"""
信号评估器未来收益与胜率测试 / Tests for SignalEvaluator forward returns and win rate calculation.
"""

from __future__ import annotations

import datetime as dt

import polars as pl
import pytest

from quant4me.core.models import UniverseConfig
from quant4me.evaluator.signal_evaluator import SignalEvaluator
from quant4me.storage.repository import MarketRepository
from quant4me.strategies.volume_surge import VolumeSurgeParams, VolumeSurgeRule


def test_signal_evaluator_forward_returns_and_win_rate(tmp_path):
    """测试信号评估器对 T+1/T+3/T+5/T+10 未来收益率与胜率的统计准确性 / Test SignalEvaluator forward return and win rate accuracy across horizons."""
    repo = MarketRepository(tmp_path / "data")
    stocks = pl.DataFrame(
        [
            {
                "symbol": "600000.SH",
                "code": "600000",
                "name": "浦发银行",
                "board": "sh_main",
                "list_date": "2000-01-01",
                "is_st": False,
            }
        ]
    )
    repo.upsert_stocks(stocks)

    # Create 15 days; signal triggers on index 1 (day 2: vol 2500 vs 1000 = 2.5x, close=10.0)
    # Index 2 (T+1): close=11.0 (+10%)
    # Index 4 (T+3): close=12.0 (+20%)
    # Index 6 (T+5): close=9.0 (-10%)
    # Index 11 (T+10): close=13.0 (+30%)
    closes = [10.0, 10.0, 11.0, 11.5, 12.0, 9.5, 9.0, 10.0, 10.5, 11.0, 12.0, 13.0]
    vols = [1000.0, 2500.0, 1200.0, 1100.0, 1000.0, 1000.0, 1000.0, 1000.0, 1000.0, 1000.0, 1000.0, 1000.0]

    start = dt.date(2026, 11, 2)
    rows = []
    cur = start
    for c, v in zip(closes, vols):
        while cur.weekday() >= 5:
            cur += dt.timedelta(days=1)
        rows.append(
            {
                "symbol": "600000.SH",
                "trade_date": cur,
                "open": c,
                "high": c,
                "low": c,
                "close": c,
                "pre_close": c,
                "pct_chg": 0.0,
                "volume": v,
                "amount": v * c * 100.0,
                "turnover": 1.0,
                "adj_factor": 1.0,
                "is_suspended": False,
            }
        )
        cur += dt.timedelta(days=1)

    repo.upsert_daily_bars(pl.DataFrame(rows), source="test")

    ev = SignalEvaluator(repo)
    params = VolumeSurgeParams(rules=[VolumeSurgeRule(offset=1, min_ratio=2.0)]).model_dump()
    res = ev.evaluate("volume_surge", params, UniverseConfig())

    assert res.total_signals == 1
    by_h = {h.horizon: h for h in res.horizon_stats}
    assert by_h["T+1"].avg_return == pytest.approx(10.0, abs=0.01)
    assert by_h["T+1"].win_rate == 100.0
    assert by_h["T+3"].avg_return == pytest.approx(20.0, abs=0.01)
    assert by_h["T+5"].avg_return == pytest.approx(-10.0, abs=0.01)
    assert by_h["T+5"].win_rate == 0.0
    assert by_h["T+10"].avg_return == pytest.approx(30.0, abs=0.01)
