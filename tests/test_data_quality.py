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


def test_sanitize_bars_adj_factor_fixes_false_jump_and_preserves_real_split():
    """测试复权自愈算子消除无除权伪跳变与算术抖动，同时保留真实 10 送 10 除权 / Test sanitize_bars_adj_factor removes false jumps/drift while preserving true splits."""
    from quant4me.core.resample import resample_stock_bars_df, sanitize_bars_adj_factor

    # 1. 构造类似中泰化学的虚假跨源跳变 + 算术抖动（无除权缺口但 adj 从 1.0 跳至 4.043/4.058/4.041）
    rows_false = []
    for i in range(6):
        td = dt.date(2026, 11, 25) + dt.timedelta(days=i)
        c = 3.65 + i * 0.01
        pc = 3.65 + max(0, i - 1) * 0.01
        adj = 1.0 if i < 3 else (4.043478 if i == 3 else (4.057851 if i == 4 else 4.040650))
        rows_false.append(
            {
                "symbol": "002092.SZ",
                "trade_date": td,
                "open": pc,
                "high": c + 0.02,
                "low": pc - 0.02,
                "close": c,
                "pre_close": pc,
                "pct_chg": round((c / pc - 1.0) * 100.0, 2),
                "volume": 300000.0,
                "amount": 1.1e8,
                "turnover": 1.5,
                "adj_factor": adj,
                "is_suspended": False,
            }
        )
    # 2. 构造真实 10 送 10 除权股票（第 2 天收盘 20.0 -> 第 3 天除权 pre_close=10.0, adj=2.0）
    rows_split = [
        {
            "symbol": "600519.SH",
            "trade_date": dt.date(2026, 11, 25),
            "open": 20.0,
            "high": 20.2,
            "low": 19.8,
            "close": 20.0,
            "pre_close": 20.0,
            "pct_chg": 0.0,
            "volume": 5000.0,
            "amount": 1.0e7,
            "turnover": 1.2,
            "adj_factor": 1.0,
            "is_suspended": False,
        },
        {
            "symbol": "600519.SH",
            "trade_date": dt.date(2026, 11, 26),
            "open": 10.0,
            "high": 10.3,
            "low": 9.9,
            "close": 10.2,
            "pre_close": 10.0,
            "pct_chg": 2.0,
            "volume": 10000.0,
            "amount": 1.02e7,
            "turnover": 2.4,
            "adj_factor": 2.0,
            "is_suspended": False,
        },
    ]

    sanitized = sanitize_bars_adj_factor(pl.DataFrame(rows_false + rows_split))
    false_adj = sanitized.filter(pl.col("symbol") == "002092.SZ")["adj_factor"].to_list()
    assert all(abs(a - 1.0) < 1e-6 for a in false_adj)

    qfq = resample_stock_bars_df(pl.DataFrame(rows_false), period="day", adjust="qfq")
    assert qfq["close"][0] > 3.5  # 不会被除成 0.91 元 / Not compressed to 0.91

    split_adj = sanitized.filter(pl.col("symbol") == "600519.SH")["adj_factor"].to_list()
    assert split_adj == [1.0, 2.0]


def test_eastmoney_geometric_adj_factor_and_throttled_fallback(monkeypatch):
    """测试东方财富单次 fqt=0 等比复权因子推导及软限流抛错降级 / Test Eastmoney geometric adj_factor calculation and empty-data throttling error."""
    import asyncio
    import httpx
    from quant4me.providers.eastmoney import EastmoneyProvider

    klines = [
        "2026-11-24,20.00,20.00,20.20,19.80,5000,10000000,2.0,0.0,0.0,1.0",
        "2026-11-25,20.00,20.40,20.50,19.90,5200,10500000,3.0,2.0,0.40,1.1",
        # 10送10 除权日：pre_close = 10.40 - 0.20 = 10.20（上一日收盘为 20.40，除权比 2.0）
        "2026-11-26,10.20,10.40,10.50,10.10,9000,9360000,3.92,1.96,0.20,1.8",
        "2026-11-27,10.40,10.50,10.60,10.30,8500,8900000,2.88,0.96,0.10,1.7",
    ]

    def _ok_handler(request: httpx.Request) -> httpx.Response:
        assert request.url.params.get("fqt") == "0"
        return httpx.Response(200, json={"data": {"klines": klines}})

    monkeypatch.setattr(
        "quant4me.providers.eastmoney.create_ipv4_client",
        lambda headers=None, timeout=10.0: httpx.AsyncClient(
            transport=httpx.MockTransport(_ok_handler), headers=headers, timeout=timeout
        ),
    )
    df = asyncio.run(
        EastmoneyProvider(timeout=5.0).fetch_daily_bars(
            "600519.SH", dt.date(2026, 11, 24), dt.date(2026, 11, 27)
        )
    )
    adjs = df["adj_factor"].to_list()
    assert adjs == [1.0, 1.0, 2.0, 2.0]

    # 软限流返回 {"data": null} 时应抛错触发上层回退 / Soft throttling (data=null) must raise to trigger fallback
    monkeypatch.setattr(
        "quant4me.providers.eastmoney.create_ipv4_client",
        lambda headers=None, timeout=10.0: httpx.AsyncClient(
            transport=httpx.MockTransport(lambda _r: httpx.Response(200, json={"data": None})),
            headers=headers,
            timeout=timeout,
        ),
    )
    import pytest

    with pytest.raises(RuntimeError, match="throttled"):
        asyncio.run(
            EastmoneyProvider(timeout=5.0).fetch_daily_bars(
                "600519.SH", dt.date(2026, 10, 1), dt.date(2026, 11, 27)
            )
        )


def test_composite_rejects_zero_turnover_and_falls_back_to_baostock():
    """测试组合数据源质量门禁拦截零换手残缺数据并自动回退至干净备源 / Test CompositeProvider rejects zero-turnover bars and falls back to clean provider."""
    import asyncio
    from quant4me.providers.base import DataProvider
    from quant4me.providers.composite import CompositeProvider

    class _NamedMockProvider(DataProvider):
        def __init__(self, name: str, turnover_val: float) -> None:
            self.name = name
            self._turn = turnover_val

        async def fetch_stock_list(self) -> pl.DataFrame:
            return pl.DataFrame()

        async def fetch_daily_bars(
            self, symbol: str, start_date: dt.date, end_date: dt.date
        ) -> pl.DataFrame:
            return pl.DataFrame(
                [
                    {
                        "symbol": symbol,
                        "trade_date": dt.date(2026, 11, 26),
                        "open": 10.0,
                        "high": 10.5,
                        "low": 9.9,
                        "close": 10.2,
                        "pre_close": 10.0,
                        "pct_chg": 2.0,
                        "volume": 5000.0,
                        "amount": 5100000.0,
                        "turnover": self._turn,
                        "adj_factor": 1.0,
                        "is_suspended": False,
                    }
                    for _ in range(1)
                ]
            )

    dirty_em = _NamedMockProvider("eastmoney", turnover_val=0.0)
    clean_bs = _NamedMockProvider("baostock", turnover_val=1.85)
    comp = CompositeProvider(
        providers=[dirty_em, clean_bs],
        provider_priority=["eastmoney", "baostock"],
    )
    df, hit = asyncio.run(
        comp.fetch_daily_bars_with_source("600000.SH", dt.date(2026, 11, 25), dt.date(2026, 11, 27))
    )
    assert hit == "baostock"
    assert df["turnover"][0] == 1.85


def test_six_dim_audit_and_targeted_repair_sync_end_to_end(tmp_path):
    """测试六维质量体检及定向重拉修复闭环（含 /api/sync/repair 端点） / Test 6-dim quality audit and targeted repair sync end-to-end including /api/sync/repair."""
    import shutil
    import time
    from pathlib import Path
    from fastapi.testclient import TestClient
    from quant4me.api.app import create_app
    from quant4me.providers.base import DataProvider

    class _CleanFixProvider(DataProvider):
        name = "clean_fix"

        async def fetch_stock_list(self) -> pl.DataFrame:
            return pl.DataFrame()

        async def fetch_daily_bars(
            self, symbol: str, start_date: dt.date, end_date: dt.date
        ) -> pl.DataFrame:
            rows = []
            cur = start_date
            while cur <= end_date:
                if cur.weekday() < 5:
                    rows.append(
                        {
                            "symbol": symbol,
                            "trade_date": cur,
                            "open": 10.0,
                            "high": 10.4,
                            "low": 9.8,
                            "close": 10.2,
                            "pre_close": 10.0,
                            "pct_chg": 2.0,
                            "volume": 6000.0,
                            "amount": 6120000.0,
                            "turnover": 2.1,
                            "adj_factor": 1.0,
                            "is_suspended": False,
                        }
                    )
                cur += dt.timedelta(days=1)
            return pl.DataFrame(rows)

    project_root = Path(__file__).resolve().parent.parent
    shutil.copytree(project_root / "configs", tmp_path / "configs")
    repo = MarketRepository(tmp_path / "data")
    repo.upsert_stocks(
        pl.DataFrame(
            [
                {
                    "symbol": "000001.SZ",
                    "code": "000001",
                    "name": "平安银行",
                    "board": "sz_main",
                    "list_date": "1991-04-03",
                    "is_st": False,
                },
                {
                    "symbol": "000002.SZ",
                    "code": "000002",
                    "name": "万科A",
                    "board": "sz_main",
                    "list_date": "1991-01-29",
                    "is_st": False,
                },
            ]
        )
    )
    # 使用固定连续工作日避免周末日期错位 / Use fixed consecutive weekdays to avoid weekend date offsets
    fixed_dates = [
        dt.date(2026, 11, 23),
        dt.date(2026, 11, 24),
        dt.date(2026, 11, 25),
        dt.date(2026, 11, 26),
        dt.date(2026, 11, 27),
        dt.date(2026, 11, 30),
    ]
    bad_rows = [
        {
            "symbol": "000001.SZ",
            "trade_date": d,
            "open": 10.0,
            "high": 10.2,
            "low": 9.9,
            "close": 10.0,
            "pre_close": 10.0,
            "pct_chg": 0.0,
            "volume": 5000.0,
            "amount": 5000000.0,
            "turnover": 0.0,
            "adj_factor": 1.0,
            "is_suspended": False,
        }
        for d in fixed_dates
    ] + [
        {
            "symbol": "000002.SZ",
            "trade_date": d,
            "open": 10.0,
            "high": 10.2,
            "low": 9.9,
            "close": 10.0,
            "pre_close": 10.0,
            "pct_chg": 0.0,
            "volume": 5000.0,
            "amount": 5000000.0,
            "turnover": 1.5,
            "adj_factor": 1.0,
            "is_suspended": False,
        }
        for d in fixed_dates[:5]
    ]
    repo.upsert_daily_bars(pl.DataFrame(bad_rows), source="sina")

    client = TestClient(create_app(project_root=tmp_path, provider=_CleanFixProvider()))
    q_before = client.get("/api/storage/quality").json()
    assert q_before["is_clean"] is False
    assert q_before["zero_turnover_stocks"] == 1
    assert q_before["repair_needed_count"] == 2

    res = client.post("/api/sync/repair?years=0.5")
    assert res.status_code == 200
    for _ in range(40):
        st = client.get("/api/sync/status").json()
        if not st["running"]:
            break
        time.sleep(0.05)

    q_after = client.get("/api/storage/quality").json()
    assert q_after["is_clean"] is True
    assert q_after["zero_turnover_stocks"] == 0
    assert q_after["repair_needed_count"] == 0


def test_effective_eod_date_and_intraday_purge(tmp_path):
    """测试 15:05 收盘门禁及未收盘盘中半截数据清理与水位线回退 / Test 15:05 EOD cutoff date logic and intraday unclosed bar purging with sync_state rollback."""
    from zoneinfo import ZoneInfo
    from quant4me.pipelines.sync_service import effective_eod_date

    bj = ZoneInfo("Asia/Shanghai")
    # 周五 11:09（盘中未收盘）-> 回退至周四 / Friday 11:09 -> Thursday
    assert effective_eod_date(dt.datetime(2026, 12, 4, 11, 9, tzinfo=bj)) == dt.date(2026, 12, 3)
    # 周五 15:05（已收盘）-> 允许周五 / Friday 15:05 -> Friday
    assert effective_eod_date(dt.datetime(2026, 12, 4, 15, 5, tzinfo=bj)) == dt.date(2026, 12, 4)
    # 周一 10:00 -> 回退至上周五 / Monday 10:00 -> previous Friday
    assert effective_eod_date(dt.datetime(2026, 12, 7, 10, 0, tzinfo=bj)) == dt.date(2026, 12, 4)
    # 周六 12:00 -> 回退至周五 / Saturday 12:00 -> Friday
    assert effective_eod_date(dt.datetime(2026, 12, 5, 12, 0, tzinfo=bj)) == dt.date(2026, 12, 4)

    repo = MarketRepository(tmp_path / "data")
    repo.upsert_daily_bars(
        pl.DataFrame(
            [
                {
                    "symbol": "002092.SZ",
                    "trade_date": dt.date(2026, 12, 3),
                    "open": 3.66,
                    "high": 3.70,
                    "low": 3.64,
                    "close": 3.69,
                    "pre_close": 3.63,
                    "pct_chg": 1.65,
                    "volume": 129759.0,
                    "amount": 47800000.0,
                    "turnover": 1.5,
                    "adj_factor": 1.0,
                    "is_suspended": False,
                },
                {
                    "symbol": "002092.SZ",
                    "trade_date": dt.date(2026, 12, 4),
                    "open": 3.69,
                    "high": 3.71,
                    "low": 3.68,
                    "close": 3.70,
                    "pre_close": 3.69,
                    "pct_chg": 0.27,
                    "volume": 40000.0,
                    "amount": 14800000.0,
                    "turnover": 0.4,
                    "adj_factor": 1.0,
                    "is_suspended": False,
                },
            ]
        ),
        source="eastmoney",
    )
    assert repo.get_sync_state_map()["002092.SZ"]["max_date"] == "2026-12-04"
    purged = repo.purge_intraday_unclosed_bars(dt.date(2026, 12, 3))
    assert purged["removed_intraday_bars"] == 1
    assert repo.get_sync_state_map()["002092.SZ"]["max_date"] == "2026-12-03"
    assert repo.load_bars(symbols=["002092.SZ"]).height == 1
