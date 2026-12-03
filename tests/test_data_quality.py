"""
行情数据校验与仓库质量审计测试 / Tests for bar data validation and repository quality auditing.

验证异常 OHLCV 行剔除、演示数据与截断数据清理及 999 演示代码隔离 /
Verifies invalid OHLCV row filtering, seed/truncated bar purging, and isolated 999 seed codes.
"""

from __future__ import annotations

import datetime as dt

import polars as pl

from quant4me.providers.seed import SeedDataProvider
from quant4me.providers.validator import audit_repository_quality, validate_bars_df
from quant4me.storage.repository import MarketRepository


def test_validate_bars_df_drops_invalid_and_fixes_wick_bounds():
    """测试 validate_bars_df 剔除无效价格与高低点倒挂行 / Test validate_bars_df drops invalid price and inverted high/low rows."""
    raw = pl.DataFrame(
        [
            {
                "symbol": "920799.BJ",
                "trade_date": dt.date(2026, 11, 26),
                "open": 22.13,
                "high": 23.45,
                "low": 21.96,
                "close": 22.70,
                "pre_close": 21.85,
                "pct_chg": 3.89,
                "volume": 40896.0,
                "amount": 92721332.87,
                "turnover": 3.41,
                "adj_factor": 1.0,
                "is_suspended": False,
            },
            {
                # Invalid row: close <= 0 and high < low
                "symbol": "920799.BJ",
                "trade_date": dt.date(2026, 11, 27),
                "open": 10.0,
                "high": 9.0,
                "low": 11.0,
                "close": -1.0,
                "pre_close": 22.70,
                "pct_chg": 0.0,
                "volume": 100.0,
                "amount": 1000.0,
                "turnover": 1.0,
                "adj_factor": 1.0,
                "is_suspended": False,
            },
        ]
    )
    cleaned = validate_bars_df(raw)
    assert cleaned.height == 1
    assert cleaned["trade_date"][0] == dt.date(2026, 11, 26)


def test_audit_and_clean_purges_seed_and_truncated_bars(tmp_path):
    """测试质量审计与清理功能移除演示股及截断残缺标的 / Test audit and clean purges seed and truncated bar symbols."""
    repo = MarketRepository(tmp_path / "data")
    stocks = pl.DataFrame(
        [
            {
                "symbol": "999001.SH",
                "code": "999001",
                "name": "[演示]沪主龙头A",
                "board": "sh_main",
                "list_date": "2010-01-01",
                "is_st": False,
            },
            {
                "symbol": "920799.BJ",
                "code": "920799",
                "name": "艾融软件",
                "board": "bse",
                "list_date": "2020-07-27",
                "is_st": False,
            },
            {
                "symbol": "920663.BJ",
                "code": "920663",
                "name": "残缺北交",
                "board": "bse",
                "list_date": "2021-05-01",
                "is_st": False,
            },
        ]
    )
    repo.upsert_stocks(stocks)

    # 1. Insert seed stock
    repo.upsert_daily_bars(
        pl.DataFrame(
            [
                {
                    "symbol": "999001.SH",
                    "trade_date": dt.date(2026, 11, 26),
                    "open": 10.0,
                    "high": 10.5,
                    "low": 9.8,
                    "close": 10.2,
                    "pre_close": 10.0,
                    "pct_chg": 2.0,
                    "volume": 5000.0,
                    "amount": 5000000.0,
                    "turnover": 1.0,
                    "adj_factor": 1.0,
                    "is_suspended": False,
                }
            ]
        ),
        source="seed",
    )

    # 2. Insert 1-bar truncated tencent stock (920663.BJ)
    repo.upsert_daily_bars(
        pl.DataFrame(
            [
                {
                    "symbol": "920663.BJ",
                    "trade_date": dt.date(2026, 11, 27),
                    "open": 15.0,
                    "high": 15.5,
                    "low": 14.8,
                    "close": 15.2,
                    "pre_close": 15.0,
                    "pct_chg": 1.33,
                    "volume": 2000.0,
                    "amount": 3000000.0,
                    "turnover": 1.0,
                    "adj_factor": 1.0,
                    "is_suspended": False,
                }
            ]
        ),
        source="tencent",
    )

    # 3. Insert healthy 10-bar eastmoney stock (920799.BJ)
    healthy_rows = [
        {
            "symbol": "920799.BJ",
            "trade_date": dt.date(2026, 11, 10 + i),
            "open": 22.0,
            "high": 23.0,
            "low": 21.8,
            "close": 22.5,
            "pre_close": 22.5,
            "pct_chg": 0.0,
            "volume": 30000.0,
            "amount": 67500000.0,
            "turnover": 2.5,
            "adj_factor": 1.0,
            "is_suspended": False,
        }
        for i in range(10)
    ]
    repo.upsert_daily_bars(pl.DataFrame(healthy_rows), source="eastmoney")

    before = audit_repository_quality(repo)
    assert before["seed_stocks"] == 1
    assert before["truncated_count"] == 1
    assert before["is_clean"] is False

    cleaned = repo.clean_invalid_and_seed_data(purge_seed=True, purge_truncated_max_bars=5)
    assert cleaned["removed_seed_symbols"] == 1
    assert cleaned["removed_truncated_symbols"] == 1

    after = audit_repository_quality(repo)
    assert after["is_clean"] is True
    assert after["total_stocks"] == 1
    assert after["total_bars"] == 10


def test_seed_provider_uses_isolated_999_codes():
    """测试演示数据源使用隔离的 999 前缀代码与演示名称前缀 / Test SeedDataProvider uses isolated 999 codes and demo name prefixes."""
    import asyncio

    seed = SeedDataProvider()
    df = asyncio.run(seed.fetch_stock_list())
    assert df.height == 36
    assert all(sym.startswith("999") for sym in df["symbol"].to_list())
    assert all(name.startswith("[演示]") for name in df["name"].to_list())
