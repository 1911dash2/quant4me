"""
智能水位线增量补齐与同步窗口测试 / Tests for smart min/max watermark backfill and sync window resolution.

验证默认与自定义同步窗口计算、向历史/向最新单双侧精准补齐以及 API/UI 控制项 /
Verifies sync window resolution, forward/backward/both-side incremental backfill planning, and API/UI controls.
"""

from __future__ import annotations

import asyncio
import datetime as dt
import re
import shutil
from pathlib import Path

import polars as pl
import pytest
from fastapi.testclient import TestClient

from quant4me.api.app import create_app
from quant4me.core.models import infer_board, normalize_symbol
from quant4me.pipelines.sync_service import DataSyncService, resolve_sync_window
from quant4me.providers.base import DataProvider
from quant4me.storage.repository import MarketRepository


def _make_bars_between(symbol: str, start_d: dt.date, end_d: dt.date) -> pl.DataFrame:
    """生成指定日期区间内所有工作日的测试日线 / Build synthetic weekday daily bars between start_d and end_d."""
    rows = []
    cur = start_d
    while cur <= end_d:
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
                    "volume": 5000.0,
                    "amount": 5100000.0,
                    "turnover": 1.2,
                    "adj_factor": 1.0,
                    "is_suspended": False,
                }
            )
        cur += dt.timedelta(days=1)
    return pl.DataFrame(rows)


def _make_bars_dates(symbol: str, dates: list[dt.date]) -> pl.DataFrame:
    """按给定日期列表生成测试日线 DataFrame / Build synthetic daily bars DataFrame for explicit dates."""
    return pl.DataFrame(
        [
            {
                "symbol": symbol,
                "trade_date": d,
                "open": 10.0,
                "high": 10.4,
                "low": 9.8,
                "close": 10.2,
                "pre_close": 10.0,
                "pct_chg": 2.0,
                "volume": 5000.0,
                "amount": 5100000.0,
                "turnover": 1.2,
                "adj_factor": 1.0,
                "is_suspended": False,
            }
            for d in dates
        ]
    )


def _make_stocks(items: list[tuple[str, str | None]]) -> pl.DataFrame:
    """根据代码与上市日期列表构造股票元数据表 / Build stocks metadata DataFrame from (symbol, list_date) pairs."""
    now_iso = dt.datetime.now().isoformat(timespec="seconds")
    rows = []
    for sym, list_date in items:
        norm = normalize_symbol(sym)
        rows.append(
            {
                "symbol": norm,
                "code": norm.split(".", 1)[0],
                "name": f"测试_{norm}",
                "board": infer_board(norm),
                "list_date": list_date,
                "is_st": False,
                "updated_at": now_iso,
            }
        )
    return pl.DataFrame(rows)


class _RecordingProvider(DataProvider):
    """记录每次拉取日期区间的模拟数据源 / Mock DataProvider recording every requested date range."""

    name = "mock_delta"

    def __init__(self) -> None:
        """初始化调用记录列表 / Initialize call log list."""
        self.calls: list[tuple[str, dt.date, dt.date]] = []

    async def fetch_stock_list(self) -> pl.DataFrame:
        """返回空股票清单 / Return empty stock list."""
        return pl.DataFrame()

    async def fetch_daily_bars(
        self,
        symbol: str,
        start_date: dt.date,
        end_date: dt.date,
    ) -> pl.DataFrame:
        """记录拉取区间并返回合成工作日日线 / Record fetch range and return synthetic weekday bars."""
        self.calls.append((symbol, start_date, end_date))
        return _make_bars_between(symbol, start_date, end_date)


def test_resolve_sync_window_defaults_to_recent_1_year_and_supports_custom():
    """测试 resolve_sync_window 默认 1 年窗口及自定义起止日期校验 / Test resolve_sync_window defaults to 1 year and validates custom ranges."""
    ref = dt.date(2026, 11, 30)
    s1, e1 = resolve_sync_window(reference_today=ref)
    assert e1 == ref
    assert s1 == dt.date(2025, 11, 30)

    s_half, e_half = resolve_sync_window(years=0.5, reference_today=ref)
    assert e_half == ref
    assert s_half == ref - dt.timedelta(days=182)

    s_3y, e_3y = resolve_sync_window(years=3.0, reference_today=ref)
    assert e_3y == ref
    assert s_3y == ref - dt.timedelta(days=1095)

    sc, ec = resolve_sync_window(start_date="2025-01-01", end_date="2026-06-30")
    assert sc == dt.date(2025, 1, 1)
    assert ec == dt.date(2026, 6, 30)

    with pytest.raises(ValueError, match="起始日不能晚于截止日"):
        resolve_sync_window(start_date="2026-12-01", end_date="2026-11-30")


def test_plan_and_backfill_forward_only_backward_only_and_both_sides(tmp_path):
    """测试仅向后、仅向前及双向同时补齐的精确区间规划 / Test incremental backfill planning for forward-only, backward-only, and both-side gaps."""
    repo = MarketRepository(tmp_path / "data")
    repo.upsert_stocks(
        _make_stocks(
            [
                ("600001.SH", "2015-01-01"),
                ("600002.SH", "2015-01-01"),
                ("600003.SH", "2015-01-01"),
                ("600004.SH", "2015-01-01"),
                ("301999.SZ", "2026-08-03"),
            ]
        )
    )

    # 预先为每只股票写入 >= 6 条日线并设定明确的 min_date 与 max_date 边界 / Pre-seed >= 6 bars per stock with explicit min_date and max_date boundaries
    bars_600001 = _make_bars_dates(
        "600001.SH",
        [dt.date(2025, 11, 28)]
        + [dt.date(2026, 5, 11) + dt.timedelta(days=i) for i in range(8)]
        + [dt.date(2026, 11, 30)],
    )
    bars_600002 = _make_bars_dates(
        "600002.SH",
        [dt.date(2025, 11, 28)]
        + [dt.date(2026, 5, 11) + dt.timedelta(days=i) for i in range(8)]
        + [dt.date(2026, 11, 24)],
    )
    bars_600003 = _make_bars_dates(
        "600003.SH",
        [dt.date(2026, 6, 1)]
        + [dt.date(2026, 8, 10) + dt.timedelta(days=i) for i in range(8)]
        + [dt.date(2026, 11, 30)],
    )
    bars_600004 = _make_bars_dates(
        "600004.SH",
        [dt.date(2026, 6, 1)]
        + [dt.date(2026, 8, 10) + dt.timedelta(days=i) for i in range(8)]
        + [dt.date(2026, 11, 20)],
    )
    bars_301999 = _make_bars_dates(
        "301999.SZ",
        [dt.date(2026, 8, 3)]
        + [dt.date(2026, 9, 7) + dt.timedelta(days=i) for i in range(8)]
        + [dt.date(2026, 11, 30)],
    )

    repo.upsert_daily_bars(
        pl.concat([bars_600001, bars_600002, bars_600003, bars_600004, bars_301999], how="vertical"),
        source="eastmoney",
    )

    rec = _RecordingProvider()
    svc = DataSyncService(repo=repo, concurrency=2, chunk_size=5, provider=rec)
    status = asyncio.run(svc.sync_backfill(years=1.0, end_date="2026-11-30"))
    assert status.running is False
    assert status.mode == "backfill"
    assert status.completed == 3  # 600002, 600003, 600004 updated; 600001 & 301999 skipped

    calls_by_sym: dict[str, list[tuple[dt.date, dt.date]]] = {}
    for sym, s_dt, e_dt in rec.calls:
        calls_by_sym.setdefault(sym, []).append((s_dt, e_dt))

    # 600001.SH 与 301999.SZ 已覆盖各自 1 年窗口 -> 0 次网络请求 / 600001.SH & 301999.SZ already cover their possible 1y windows -> 0 network calls
    assert "600001.SH" not in calls_by_sym
    assert "301999.SZ" not in calls_by_sym

    # 600002.SH -> 仅向最新日期方向补齐缺失切片 / 600002.SH -> forward-only missing slice
    assert calls_by_sym["600002.SH"] == [(dt.date(2026, 11, 25), dt.date(2026, 11, 30))]

    # 600003.SH -> 仅向历史日期方向补齐缺失切片 / 600003.SH -> backward-only missing slice
    assert calls_by_sym["600003.SH"] == [(dt.date(2025, 12, 1), dt.date(2026, 5, 29))]

    # 600004.SH -> 同时向历史 min_date 与最新 max_date 双向补齐 / 600004.SH -> both backward min_date fill and forward max_date fill
    assert calls_by_sym["600004.SH"] == [
        (dt.date(2025, 12, 1), dt.date(2026, 5, 29)),
        (dt.date(2026, 11, 23), dt.date(2026, 11, 30)),
    ]

    # 验证 sync_state 水位线边界已正确扩展 / Verify sync_state bounds expanded properly
    state = repo.get_sync_state_map()
    assert state["600002.SH"]["max_date"] == "2026-11-30"
    assert state["600003.SH"]["min_date"] == "2025-12-01"
    assert state["600004.SH"]["min_date"] == "2025-12-01"
    assert state["600004.SH"]["max_date"] == "2026-11-30"


def test_api_backfill_endpoint_and_ui_controls(tmp_path):
    """测试差量补齐 API 端点及前端窗口选择控件 / Test /api/sync/backfill endpoint and UI window controls."""
    project_root = Path(__file__).resolve().parent.parent
    shutil.copytree(project_root / "configs", tmp_path / "configs")

    rec = _RecordingProvider()
    client = TestClient(create_app(project_root=tmp_path, provider=rec))

    html = client.get("/").text
    asset_match = re.search(r"/assets/index-[^\"]+\.js", html)
    assert asset_match is not None
    bundle_res = client.get(asset_match.group(0))
    assert bundle_res.status_code == 200
    assert "/api/sync/backfill" in bundle_res.text

    res = client.post("/api/sync/backfill", json={})
    assert res.status_code == 200
    body = res.json()
    assert body["mode"] == "backfill"
