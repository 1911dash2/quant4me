"""
倍量突破策略与 DuckDB 预设读写测试 / Tests for VolumeSurgeStrategy and DuckDB preset persistence.

验证周末/停牌交易日对齐、OR/AND 组合模式及预设增删改查 /
Verifies weekend/suspension trading-day alignment, OR/AND rule modes, and DuckDB preset roundtrip/delete.
"""

from __future__ import annotations

import datetime as dt

import polars as pl
import pytest

from quant4me.core.models import UniverseConfig
from quant4me.storage.repository import MarketRepository
from quant4me.strategies.registry import delete_preset, load_preset, load_presets, save_preset
from quant4me.strategies.volume_surge import (
    VolumeSurgeParams,
    VolumeSurgeRule,
    VolumeSurgeStrategy,
)


def _make_bars_for_symbol(symbol: str, rows: list[tuple[dt.date, float, float, bool]]) -> pl.DataFrame:
    """为单只股票构造测试日线 DataFrame / Build a synthetic daily bars DataFrame for a single symbol."""
    return pl.DataFrame(
        [
            {
                "symbol": symbol,
                "trade_date": td,
                "open": close,
                "high": close * 1.02,
                "low": close * 0.98,
                "close": close,
                "pre_close": close,
                "pct_chg": 2.0,
                "volume": vol,
                "amount": vol * close * 100.0,
                "turnover": 2.0,
                "adj_factor": 1.0,
                "is_suspended": susp,
            }
            for td, close, vol, susp in rows
        ]
    )


def _make_stocks(symbols: list[str]) -> pl.DataFrame:
    """构造测试股票元数据表 / Build a synthetic stocks metadata DataFrame."""
    return pl.DataFrame(
        [
            {
                "symbol": s,
                "code": s.split(".")[0],
                "name": f"测试{s[:3]}",
                "board": "sh_main" if s.endswith(".SH") else "sz_main",
                "list_date": "2015-01-01",
                "is_st": False,
            }
            for s in symbols
        ]
    )


def test_volume_surge_t1_2x_and_t2_3x_with_weekend_holiday_alignment():
    """测试 T+1 2 倍与 T+2 3 倍放量规则在周末及停牌日跳过对齐下的准确性 / Test T+1 2x and T+2 3x volume surge rules with weekend and suspension alignment."""
    # 周五 2026-11-20 (T) -> 周一 2026-11-23 (T+1) -> 周二 2026-11-24 (T+2) / Friday 2026-11-20 (T) -> Monday 2026-11-23 (T+1) -> Tuesday 2026-11-24 (T+2)
    bars_a = _make_bars_for_symbol(
        "600001.SH",
        [
            (dt.date(2026, 11, 20), 10.0, 1000.0, False),  # T
            (dt.date(2026, 11, 23), 10.2, 2100.0, False),  # T+1: 2.1x vs 11-20 (>=2.0)
            (dt.date(2026, 11, 24), 10.4, 2200.0, False),  # T+1=1.05x, T+2=2.2x (<3.0) -> no hit on 11-24
        ],
    )
    bars_b = _make_bars_for_symbol(
        "000002.SZ",
        [
            (dt.date(2026, 11, 20), 20.0, 1000.0, False),  # T
            (dt.date(2026, 11, 23), 20.1, 1200.0, False),  # T+1: 1.2x (<2.0)
            (dt.date(2026, 11, 24), 21.0, 3200.0, False),  # T+1: 2.67x (>=2.0) AND T+2: 3.2x (>=3.0)
        ],
    )
    bars_c = _make_bars_for_symbol(
        "600003.SH",
        [
            (dt.date(2026, 11, 20), 15.0, 0.0, True),     # Suspended T (must NOT trigger division by zero)
            (dt.date(2026, 11, 23), 15.1, 1000.0, False),
            (dt.date(2026, 11, 24), 15.2, 1100.0, False),  # 1.1x -> no hit
        ],
    )
    bars_d = _make_bars_for_symbol(
        "600004.SH",
        [
            (dt.date(2026, 11, 19), 12.0, 1000.0, False),  # T
            (dt.date(2026, 11, 20), 12.1, 1500.0, False),  # T+1: 1.5x
            (dt.date(2026, 11, 23), 12.2, 1500.0, True),   # suspended gap skipped!
            (dt.date(2026, 11, 24), 12.8, 3100.0, False),  # T+2 active day vs 11-19 -> 3.1x!
        ],
    )

    bars = pl.concat([bars_a, bars_b, bars_c, bars_d], how="vertical")
    stocks = _make_stocks(["600001.SH", "000002.SZ", "600003.SH", "600004.SH"])

    strategy = VolumeSurgeStrategy()
    params = VolumeSurgeParams()  # T+1 >= 2.0 OR T+2 >= 3.0
    hits = strategy.scan_signals_df(bars, stocks, params, UniverseConfig())

    hits_nov23 = hits.filter(pl.col("trade_date") == dt.date(2026, 11, 23))
    assert hits_nov23["symbol"].to_list() == ["600001.SH"]
    assert float(hits_nov23["volume_ratio"][0]) == 2.1

    hits_nov24 = hits.filter(pl.col("trade_date") == dt.date(2026, 11, 24)).sort("symbol")
    assert set(hits_nov24["symbol"].to_list()) == {"000002.SZ", "600004.SH"}


def test_volume_surge_and_mode_requires_both_rules():
    """测试 AND 组合模式要求所有启用放量规则同时满足 / Test AND combine mode requires all enabled surge rules to match simultaneously."""
    bars = _make_bars_for_symbol(
        "000001.SZ",
        [
            (dt.date(2026, 11, 20), 10.0, 1000.0, False),
            (dt.date(2026, 11, 23), 10.5, 1400.0, False),  # T-1
            (dt.date(2026, 11, 24), 11.0, 3100.0, False),  # vs T-1 = 2.21x (>=2.0) AND vs T-2 = 3.10x (>=3.0)
        ],
    )
    stocks = _make_stocks(["000001.SZ"])
    strategy = VolumeSurgeStrategy()
    params = VolumeSurgeParams(
        combine_mode="and",
        rules=[
            VolumeSurgeRule(offset=1, min_ratio=2.0),
            VolumeSurgeRule(offset=2, min_ratio=3.0),
        ],
    )
    hits = strategy.scan_signals_df(bars, stocks, params, UniverseConfig())
    assert hits.height == 1
    assert hits["trade_date"][0] == dt.date(2026, 11, 24)


def test_duckdb_preset_roundtrip_and_delete(tmp_path):
    """测试 DuckDB 策略预设的保存、读取、删除及内置预设保护 / Test DuckDB preset save, load, delete, and built-in preset protection."""
    repo = MarketRepository(tmp_path / "data")
    presets = load_presets(repo)
    preset_map = {p["preset_name"]: p for p in presets}
    assert "volume_surge" in preset_map and preset_map["volume_surge"]["is_builtin"] is True
    assert "shrink_surge" in preset_map and preset_map["shrink_surge"]["is_builtin"] is True

    saved = save_preset(
        repo,
        "custom_surge",
        payload={
            "strategy_id": "volume_surge",
            "name": "自定义倍量",
            "universe": {"exclude_suspended": True, "exclude_st": True},
            "params": {
                "metric": "amount",
                "combine_mode": "or",
                "rules": [{"offset": 1, "min_ratio": 2.5, "enabled": True}],
            },
        },
    )
    assert saved["is_builtin"] is False

    loaded = load_preset(repo, "custom_surge")
    assert loaded["strategy_id"] == "volume_surge"
    assert loaded["universe"]["exclude_st"] is True
    assert loaded["params"]["metric"] == "amount"
    assert loaded["params"]["rules"][0]["min_ratio"] == 2.5
    assert loaded["is_builtin"] is False

    with pytest.raises(ValueError, match="内置默认预设"):
        delete_preset(repo, "volume_surge")

    delete_preset(repo, "custom_surge")
    with pytest.raises(KeyError, match="Preset not found"):
        load_preset(repo, "custom_surge")
