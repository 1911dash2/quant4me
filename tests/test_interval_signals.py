"""
区间选股与多信号 K 线标记测试 / Tests for interval screening and multi-signal K-line inspection.

验证现有策略及动态注册新策略对区间扫描、个股评估及多信号 K 线接口的自动支持 /
Verifies interval screening, single-symbol evaluation, and multi-signal K-line inspection for existing and newly registered strategies.
"""

from __future__ import annotations

import datetime as dt
import re
import shutil
from pathlib import Path

import polars as pl
from fastapi.testclient import TestClient
from pydantic import BaseModel, Field

from quant4me.api.app import create_app
from quant4me.core.models import UniverseConfig
from quant4me.evaluator.signal_evaluator import SignalEvaluator
from quant4me.factors.window import FollowupRuleSpec, evaluate_anchor_followup
from quant4me.pipelines.screen_service import ScreeningService
from quant4me.storage.repository import MarketRepository
from quant4me.strategies.base import BaseStrategy
from quant4me.strategies.registry import _REGISTRY, register_strategy
from quant4me.universe.filter import apply_universe_filter, attach_stock_meta


def _build_multi_event_bars() -> tuple[pl.DataFrame, pl.DataFrame]:
    """构造包含多次缩量与倍量事件的 30 个工作日测试数据 / Build 30 weekdays of synthetic bars containing multiple shrink/surge events."""
    # 从 2026-10-05 起连续 30 个工作日 / 30 consecutive weekdays starting 2026-10-05
    days: list[dt.date] = []
    cur = dt.date(2026, 10, 5)
    while len(days) < 30:
        if cur.weekday() < 5:
            days.append(cur)
        cur += dt.timedelta(days=1)

    rows = []
    for sym, base_close in (("600001.SH", 10.0), ("000002.SZ", 20.0)):
        prev_c = base_close
        for i, d in enumerate(days):
            vol = 1000.0
            pct = 0.5
            # 600001.SH 事件 1：i=10 缩量，i=11 (T+1) 放量 2.6 倍 / Event 1 on 600001.SH: shrink on i=10, T+1 surge 2.6x on i=11
            if sym == "600001.SH":
                if i == 10:
                    vol = 400.0
                    pct = 0.2
                elif i == 11:
                    vol = 1040.0  # 相对 i=10 放量 2.6 倍 / 2.6x vs i=10
                    pct = 4.2
                # 600001.SH 事件 2：i=20 基准日，i=22 (T+2) 放量 3.4 倍 / Event 2 on 600001.SH: T on i=20, T+2 surge 3.4x on i=22
                elif i == 20:
                    vol = 1000.0
                    pct = 0.4
                elif i == 21:
                    vol = 1200.0
                    pct = 0.5
                elif i == 22:
                    vol = 3400.0  # 相对 i=20 放量 3.4 倍（相对 i=21 为 2.83 倍） / 3.4x vs i=20 (and 2.83x vs i=21)
                    pct = 5.5
            else:
                if i == 15:
                    vol = 2500.0  # 相对 i=14 放量 2.5 倍 / 2.5x vs i=14
                    pct = 3.0

            c = round(prev_c * (1 + pct / 100.0), 2)
            rows.append(
                {
                    "symbol": sym,
                    "trade_date": d,
                    "open": prev_c,
                    "high": round(c * 1.01, 2),
                    "low": round(prev_c * 0.99, 2),
                    "close": c,
                    "pre_close": prev_c,
                    "pct_chg": pct,
                    "volume": vol,
                    "amount": round(vol * c * 100.0, 2),
                    "turnover": 1.5,
                    "adj_factor": 1.0,
                    "is_suspended": False,
                }
            )
            prev_c = c

    stocks = pl.DataFrame(
        [
            {
                "symbol": "600001.SH",
                "code": "600001",
                "name": "测试甲",
                "board": "sh_main",
                "list_date": "2015-01-01",
                "is_st": False,
            },
            {
                "symbol": "000002.SZ",
                "code": "000002",
                "name": "测试乙",
                "board": "sz_main",
                "list_date": "2015-01-01",
                "is_st": False,
            },
        ]
    )
    return pl.DataFrame(rows), stocks


def test_interval_screen_and_multi_signal_kline_for_existing_strategies(tmp_path):
    """测试内置策略的区间扫描、单日向后兼容及多信号 K 线标记功能 / Test interval screen, single-day compatibility, and multi-signal K-line for built-in strategies."""
    repo = MarketRepository(tmp_path / "data")
    bars, stocks = _build_multi_event_bars()
    repo.upsert_stocks(stocks)
    repo.upsert_daily_bars(bars, source="test")

    days = sorted(bars.filter(pl.col("symbol") == "600001.SH")["trade_date"].to_list())
    d_start = days[0].isoformat()
    d_end = days[-1].isoformat()

    screener = ScreeningService(repo)
    # 1. 限定 600001.SH 的区间扫描应捕获全部两次历史触发 / 1. Interval screen scoped to 600001.SH captures BOTH historical triggers
    interval_res = screener.run_screen(
        strategy_id="volume_surge",
        start_date=d_start,
        end_date=d_end,
        symbols=["600001.SH"],
    )
    assert interval_res.start_date == d_start
    assert interval_res.end_date == d_end
    assert interval_res.hit_count >= 2
    assert {h.symbol for h in interval_res.hits} == {"600001.SH"}
    hit_dates = {h.trade_date for h in interval_res.hits}
    assert days[11].isoformat() in hit_dates
    assert days[22].isoformat() in hit_dates

    # 2. 单日模式保持精确匹配以向后兼容 / 2. Single-day mode remains exact for backward compatibility
    single_res = screener.run_screen(
        strategy_id="volume_surge",
        target_date=days[11].isoformat(),
    )
    assert single_res.hit_count == 1
    assert single_res.hits[0].trade_date == days[11].isoformat()

    # 3. inspect_stock_signals_kline 返回两个策略在 K 线区间内的全部信号 / 3. inspect_stock_signals_kline returns ALL signals in the K-line interval for both strategies
    ev = SignalEvaluator(repo)
    kline_vs = ev.inspect_stock_signals_kline(
        symbol="600001.SH",
        strategy_id="volume_surge",
        start_date=d_start,
        end_date=d_end,
    )
    assert len(kline_vs["bars"]) == 30
    assert kline_vs["signal_count"] >= 2
    vs_dates = {s["trade_date"] for s in kline_vs["signals"]}
    assert days[11].isoformat() in vs_dates
    assert days[22].isoformat() in vs_dates
    first_sig = next(s for s in kline_vs["signals"] if s["trade_date"] == days[11].isoformat())
    assert first_sig["fwd_ret_1"] is not None

    kline_ss = ev.inspect_stock_signals_kline(
        symbol="600001.SH",
        strategy_id="shrink_surge",
        start_date=d_start,
        end_date=d_end,
        params_dict={"require_above_ma20": False},
    )
    assert kline_ss["signal_count"] >= 1
    assert any(s["trade_date"] == days[11].isoformat() for s in kline_ss["signals"])


def test_new_registered_strategy_automatically_supports_interval_and_kline(tmp_path):
    """测试新注册的自定义策略自动支持区间扫描、评估与多信号 K 线 / Test newly registered strategy automatically supports interval screen, evaluation, and signals K-line."""
    class _DummyParams(BaseModel):
        """测试用虚拟策略参数模型 / Dummy parameter model for interval strategy test."""

        min_pct: float = Field(default=3.5, description="最小涨幅")

    @register_strategy
    class _DummyStrategy(BaseStrategy):
        """测试用动态注册策略 / Dummy registered strategy for interval & K-line support verification."""

        strategy_id = "_test_dummy_interval"
        display_name = "测试自定义策略"
        description = "验证任意新策略自动具备区间异动标记"
        ParamModel = _DummyParams

        def scan_signals_df(
            self,
            bars_df: pl.DataFrame,
            stocks_df: pl.DataFrame,
            params: _DummyParams,
            universe: UniverseConfig,
        ) -> pl.DataFrame:
            """按最小涨幅阈值扫描信号 / Scan signals matching minimum pct_chg threshold."""
            df = apply_universe_filter(attach_stock_meta(bars_df, stocks_df), universe)
            return evaluate_anchor_followup(
                df=df,
                anchor_expr=pl.lit(True),
                rules=[FollowupRuleSpec(offset=1, min_ratio=1.0)],
                trigger_expr=pl.col("pct_chg") >= params.min_pct,
                exclude_suspended=universe.exclude_suspended,
            )

    try:
        repo = MarketRepository(tmp_path / "data")
        bars, stocks = _build_multi_event_bars()
        repo.upsert_stocks(stocks)
        repo.upsert_daily_bars(bars, source="test")
        days = sorted(bars.filter(pl.col("symbol") == "600001.SH")["trade_date"].to_list())

        screener = ScreeningService(repo)
        scr = screener.run_screen(
            strategy_id="_test_dummy_interval",
            start_date=days[0].isoformat(),
            end_date=days[-1].isoformat(),
            symbols=["600001.SH"],
        )
        assert scr.hit_count == 2

        ev = SignalEvaluator(repo)
        ev_res = ev.evaluate(
            strategy_id="_test_dummy_interval",
            params_dict={},
            universe_config=UniverseConfig(),
            symbols=["600001.SH"],
        )
        assert ev_res.total_signals == 2

        kline_res = ev.inspect_stock_signals_kline(
            symbol="600001.SH",
            strategy_id="_test_dummy_interval",
            start_date=days[0].isoformat(),
            end_date=days[-1].isoformat(),
        )
        assert kline_res["signal_count"] == 2
    finally:
        _REGISTRY.pop("_test_dummy_interval", None)


def test_api_interval_screen_symbol_eval_and_signals_kline(tmp_path):
    """测试区间选股、单股评估与多信号 K 线 REST API 及 UI 标记元素 / Test REST API endpoints and UI markers for interval screen, symbol eval, and signals K-line."""
    project_root = Path(__file__).resolve().parent.parent
    shutil.copytree(project_root / "configs", tmp_path / "configs")

    client = TestClient(create_app(project_root=tmp_path))
    html = client.get("/").text
    asset_match = re.search(r"/assets/index-[^\"]+\.js", html)
    assert asset_match is not None
    bundle_res = client.get(asset_match.group(0))
    assert bundle_res.status_code == 200
    assert "signals-kline" in bundle_res.text

    assert client.post("/api/sync/seed?years=1").status_code == 200
    dates = client.get("/api/trade-dates?limit=120").json()["dates"]
    end_d = dates[0]
    start_d = dates[min(80, len(dates) - 1)]

    # 对演示标的执行 80 个交易日的区间扫描 / Interval screen over 80 trading days on a seed symbol
    scr = client.post(
        "/api/screen",
        json={
            "strategy_id": "volume_surge",
            "start_date": start_d,
            "end_date": end_d,
            "symbols": ["999001.SH"],
        },
    )
    assert scr.status_code == 200
    scr_json = scr.json()
    assert scr_json["start_date"] == start_d
    assert scr_json["end_date"] == end_d
    assert scr_json["hit_count"] >= 1
    assert all(h["symbol"] == "999001.SH" for h in scr_json["hits"])

    # 按股票代码过滤的信号评估 / Symbol-filtered evaluate
    ev = client.post(
        "/api/evaluate",
        json={
            "strategy_id": "volume_surge",
            "symbols": ["999001.SH"],
        },
    )
    assert ev.status_code == 200
    ev_json = ev.json()
    assert ev_json["total_signals"] >= 1
    assert all(s["symbol"] == "999001.SH" for s in ev_json["recent_signals"])

    # 多信号 K 线检查接口 / Multi-signal K-line inspection endpoint
    kl = client.post(
        "/api/stocks/999001.SH/signals-kline",
        json={
            "strategy_id": "volume_surge",
            "limit": 180,
        },
    )
    assert kl.status_code == 200
    kl_json = kl.json()
    assert len(kl_json["bars"]) > 60
    assert kl_json["signal_count"] >= 1
    assert len(kl_json["signals"]) == kl_json["signal_count"]
