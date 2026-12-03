"""
多周期 K 线重采样与前复权除权一致性测试 / Tests for multi-period K-line resampling and split-adjusted QFQ consistency.

验证股票日/周/月/季/年重采样、跨周除权连续性、大宗商品周/月重采样及端到端 API 与 UI 控件 /
Verifies stock OHLCV resampling across periods, mid-week split QFQ continuity, commodity resampling, and end-to-end API/UI integration.
"""

from __future__ import annotations

import datetime as dt
import re
import shutil
from pathlib import Path

import polars as pl
from fastapi.testclient import TestClient

from quant4me.api.app import create_app
from quant4me.core.resample import resample_commodity_bars_df, resample_stock_bars_df


def _build_synthetic_stock_bars() -> pl.DataFrame:
    """构造跨越 2025-11 至 2026-01 且含周中 10 送 10 除权与停牌日的测试日线 / Build daily bars spanning 2025-11 through 2026-01 with a mid-week 10-for-10 split and a suspended day."""
    rows: list[dict] = []
    # 第 1 周：2025-11-03(周一) ~ 2025-11-07(周五)，原始价 20.0 -> 21.0，复权因子 1.0 / Week 1: Mon 2025-11-03 .. Fri 2025-11-07 (raw price 20.0 -> 21.0, adj_factor = 1.0)
    # 第 2 周：2025-11-10(周一) 原始价 20.0 因子 1.0，11-11(周二) 停牌量能 0，11-12..14 10送10除权后 ~10.0 因子 2.0 / Week 2: Mon 2025-11-10 (raw 20.0, adj 1.0), Tue 2025-11-11 (suspended, vol=0), Wed 2025-11-12 .. Fri 2025-11-14 (10-for-10 ex-dividend split: raw ~10.0, adj_factor = 2.0)
    # 2026 年 1 月未完结周：2026-01-05(周一) ~ 2026-01-07(周三) / Unfinished Week in Jan 2026: Mon 2026-01-05 .. Wed 2026-01-07
    schedule = [
        (dt.date(2025, 11, 3), 20.0, 20.5, 19.8, 20.2, 20.0, 100.0, 202000.0, 1.0, 1.0, False),
        (dt.date(2025, 11, 4), 20.2, 20.8, 20.1, 20.6, 20.2, 120.0, 247200.0, 1.2, 1.0, False),
        (dt.date(2025, 11, 5), 20.6, 21.2, 20.4, 21.0, 20.6, 150.0, 315000.0, 1.5, 1.0, False),
        (dt.date(2025, 11, 6), 21.0, 21.3, 20.5, 20.8, 21.0, 110.0, 228800.0, 1.1, 1.0, False),
        (dt.date(2025, 11, 7), 20.8, 21.1, 20.3, 20.4, 20.8, 130.0, 265200.0, 1.3, 1.0, False),
        # Mid-week split week
        (dt.date(2025, 11, 10), 20.4, 20.6, 20.0, 20.2, 20.4, 140.0, 282800.0, 1.4, 1.0, False),
        (dt.date(2025, 11, 11), 20.2, 20.2, 20.2, 20.2, 20.2, 0.0, 0.0, 0.0, 1.0, True),
        (dt.date(2025, 11, 12), 10.1, 10.4, 10.0, 10.2, 10.1, 200.0, 204000.0, 1.0, 2.0, False),
        (dt.date(2025, 11, 13), 10.2, 10.5, 10.1, 10.3, 10.2, 180.0, 185400.0, 0.9, 2.0, False),
        (dt.date(2025, 11, 14), 10.3, 10.6, 10.2, 10.5, 10.3, 220.0, 231000.0, 1.1, 2.0, False),
        # Quarter 4 / December continuation
        (dt.date(2025, 12, 1), 10.5, 10.8, 10.4, 10.7, 10.5, 210.0, 224700.0, 1.05, 2.0, False),
        (dt.date(2025, 12, 15), 10.7, 11.2, 10.6, 11.0, 10.7, 250.0, 275000.0, 1.25, 2.0, False),
        # Unfinished week + new quarter + new year 2026
        (dt.date(2026, 1, 5), 11.0, 11.3, 10.9, 11.1, 11.0, 190.0, 210900.0, 0.95, 2.0, False),
        (dt.date(2026, 1, 6), 11.1, 11.5, 11.0, 11.4, 11.1, 230.0, 262200.0, 1.15, 2.0, False),
        (dt.date(2026, 1, 7), 11.4, 11.6, 11.2, 11.5, 11.4, 240.0, 276000.0, 1.2, 2.0, False),
    ]
    for td, o, h, l, c, pc, vol, amt, tr, adj, susp in schedule:
        rows.append(
            {
                "symbol": "600519.SH",
                "trade_date": td,
                "open": o,
                "high": h,
                "low": l,
                "close": c,
                "pre_close": pc,
                "pct_chg": round((c / pc - 1.0) * 100.0, 2) if not susp else 0.0,
                "volume": vol,
                "amount": amt,
                "turnover": tr,
                "adj_factor": adj,
                "is_suspended": susp,
            }
        )
    return pl.DataFrame(rows)


def test_resample_stock_bars_ohclv_split_qfq_and_periods():
    """测试股票多周期重采样在周中除权、停牌剔除及前复权/不复权模式下的准确性 / Test stock bar resampling across week/month/quarter/year with mid-week split QFQ and suspension handling."""
    raw = _build_synthetic_stock_bars()

    # 周线重采样（多日周期默认前复权 adjust=qfq） / Week resampling (default adjust=qfq for multi-day periods)
    weekly = resample_stock_bars_df(raw, period="week")
    # 共 5 个周期桶：11月W1、11月W2、12月1日、12月15日、1月5-7日（保留未完结周） / 5 buckets: Nov W1, Nov W2, Dec 1, Dec 15, Jan 5-7 (unfinished week preserved)
    assert weekly.height == 5
    dates = weekly["trade_date"].to_list()
    assert dates == [
        dt.date(2025, 11, 7),
        dt.date(2025, 11, 14),
        dt.date(2025, 12, 1),
        dt.date(2025, 12, 15),
        dt.date(2026, 1, 7),
    ]

    # 校验第 1 周前复权 OHLCV（原始因子 1.0 相对最新因子 2.0 需除以 2） / Check Week 1 QFQ OHLCV (raw adj_factor=1.0 vs latest 2.0 -> divided by 2)
    w1 = weekly.row(0, named=True)
    assert w1["open"] == 10.0  # 20.0 * (1/2)
    assert w1["high"] == 10.65  # 21.3 * (1/2)
    assert w1["low"] == 9.9  # 19.8 * (1/2)
    assert w1["close"] == 10.2  # 20.4 * (1/2)
    assert w1["volume"] == 610.0  # 100+120+150+110+130
    assert w1["amount"] == 1258200.0
    assert w1["turnover"] == 6.1

    # 校验周中除权周：周一因子 1.0(原始20.4->前复权10.2)，周二停牌忽略，周三至周五因子 2.0 / Check mid-week split week: Mon adj 1.0 (raw 20.4 -> qfq 10.2), Tue suspended ignored, Wed-Fri adj 2.0
    w2 = weekly.row(1, named=True)
    assert w2["open"] == 10.2
    assert w2["high"] == 10.6
    assert w2["low"] == 10.0  # 20.0 * 0.5 == 10.0
    assert w2["close"] == 10.5
    assert w2["volume"] == 740.0  # 140 + 0(停牌忽略) + 200 + 180 + 220 / 140 + 0(ignored) + 200 + 180 + 220
    # 涨跌幅平滑无假性 -50% 暴跌 / Smooth return without fake -50% crash
    assert abs(w2["pct_chg"] - round((10.5 / 10.2 - 1.0) * 100.0, 2)) < 0.05

    # 对比不复权 adjust="none"：未除权导致第 2 周收盘价相对第 1 周 20.4 跌至 10.5 / Compare with adjust="none": raw mid-week split drops close to 10.5 from w1 close 20.4
    weekly_raw = resample_stock_bars_df(raw, period="week", adjust="none")
    assert weekly_raw.row(0, named=True)["close"] == 20.4
    assert weekly_raw.row(1, named=True)["close"] == 10.5
    assert weekly_raw.row(1, named=True)["pct_chg"] < -45.0

    # Month resampling: 2025-11 (last active 2025-11-14), 2025-12 (2025-12-15), 2026-01 (2026-01-07)
    monthly = resample_stock_bars_df(raw, period="month")
    assert monthly["trade_date"].to_list() == [
        dt.date(2025, 11, 14),
        dt.date(2025, 12, 15),
        dt.date(2026, 1, 7),
    ]

    # Quarter resampling: Q4 2025 (2025-12-15), Q1 2026 (2026-01-07)
    quarterly = resample_stock_bars_df(raw, period="quarter")
    assert quarterly["trade_date"].to_list() == [
        dt.date(2025, 12, 15),
        dt.date(2026, 1, 7),
    ]

    # Year resampling: 2025 (2025-12-15), 2026 (2026-01-07)
    yearly = resample_stock_bars_df(raw, period="year")
    assert yearly["trade_date"].to_list() == [
        dt.date(2025, 12, 15),
        dt.date(2026, 1, 7),
    ]
    assert yearly.row(1, named=True)["volume"] == 660.0  # 190 + 230 + 240


def test_resample_commodity_bars_week_and_month():
    """测试大宗商品周线与月线重采样聚合结果 / Test commodity bar resampling into weekly and monthly periods."""
    rows = []
    for day_offset, p in enumerate([5000.0, 5050.0, 5100.0, 5080.0, 5120.0]):
        rows.append(
            {
                "symbol": "CHEM.PTA.SPOT",
                "trade_date": dt.date(2026, 1, 5) + dt.timedelta(days=day_offset),
                "price": p,
                "ref_futures_price": p - 20.0,
                "basis": 20.0,
                "basis_rate": 0.4,
                "open": p - 10.0,
                "high": p + 15.0,
                "low": p - 25.0,
                "volume": 1000.0,
                "open_interest": 50000.0,
                "pct_chg": 0.5,
                "source": "seed",
            }
        )
    # Next week
    rows.append(
        {
            "symbol": "CHEM.PTA.SPOT",
            "trade_date": dt.date(2026, 1, 12),
            "price": 5200.0,
            "ref_futures_price": 5180.0,
            "basis": 20.0,
            "basis_rate": 0.39,
            "open": 5150.0,
            "high": 5250.0,
            "low": 5140.0,
            "volume": 1500.0,
            "open_interest": 52000.0,
            "pct_chg": 1.56,
            "source": "seed",
        }
    )
    df = pl.DataFrame(rows)

    wk = resample_commodity_bars_df(df, period="week")
    assert wk.height == 2
    assert wk["trade_date"].to_list() == [dt.date(2026, 1, 9), dt.date(2026, 1, 12)]
    assert wk.row(0, named=True)["open"] == 4990.0
    assert wk.row(0, named=True)["high"] == 5135.0
    assert wk.row(0, named=True)["price"] == 5120.0
    assert wk.row(0, named=True)["volume"] == 5000.0

    mo = resample_commodity_bars_df(df, period="month")
    assert mo.height == 1
    assert mo.row(0, named=True)["trade_date"] == dt.date(2026, 1, 12)
    assert mo.row(0, named=True)["price"] == 5200.0


def test_end_to_end_multi_period_screen_evaluate_kline_commodity_and_ui(tmp_path):
    """测试多周期预设保存、选股、评估、K 线、商品序列与 UI 控件端到端链路 / Test end-to-end multi-period presets, screening, evaluation, K-line, commodities, and UI controls."""
    project_root = Path(__file__).resolve().parent.parent
    shutil.copytree(project_root / "configs", tmp_path / "configs")

    client = TestClient(create_app(project_root=tmp_path))

    assert client.post("/api/sync/seed?years=2").status_code == 200
    assert (
        client.post(
            "/api/commodities/sync",
            json={"mode": "seed", "years": 2},
        ).status_code
        == 200
    )

    preset = client.get("/api/presets/volume_surge").json()
    weekly_params = {
        **preset["params"],
        "min_pct_chg": 0.0,
        "rules": [{"offset": 1, "min_ratio": 1.1, "enabled": True}],
    }
    weekly_universe = {**preset["universe"], "period": "week"}

    # 1. Preset persistence with period="week"
    put_res = client.put(
        "/api/presets/custom_weekly",
        json={
            "strategy_id": "volume_surge",
            "name": "周线倍量测试",
            "universe": weekly_universe,
            "params": weekly_params,
        },
    )
    assert put_res.status_code == 200
    got_preset = client.get("/api/presets/custom_weekly").json()
    assert got_preset["universe"]["period"] == "week"

    # 2. Weekly Screening
    scr_res = client.post(
        "/api/screen",
        json={
            "strategy_id": "volume_surge",
            "params": weekly_params,
            "universe": weekly_universe,
            "period": "week",
        },
    )
    assert scr_res.status_code == 200
    scr = scr_res.json()
    assert scr["period"] == "week"

    # 3. Weekly Evaluator
    ev_res = client.post(
        "/api/evaluate",
        json={
            "strategy_id": "volume_surge",
            "params": weekly_params,
            "universe": weekly_universe,
            "period": "week",
        },
    )
    assert ev_res.status_code == 200
    ev = ev_res.json()
    assert ev["period"] == "week"
    assert len(ev["horizon_stats"]) == 4
    assert ev["total_signals"] > 0

    # 4. Stock K-line day vs week vs month (use full-history demo symbol 999001.SH)
    sym = "999001.SH"
    day_k = client.get(f"/api/stocks/{sym}/kline?period=day&adjust=qfq&limit=2500").json()
    wk_k = client.get(f"/api/stocks/{sym}/kline?period=week&adjust=qfq&limit=2500").json()
    mo_k = client.get(f"/api/stocks/{sym}/kline?period=month&adjust=qfq&limit=2500").json()

    assert day_k["period"] == "day"
    assert wk_k["period"] == "week"
    assert mo_k["period"] == "month"
    assert len(day_k["bars"]) > len(wk_k["bars"]) * 3
    assert len(wk_k["bars"]) > len(mo_k["bars"]) * 2
    assert wk_k["bars"][-1]["ma5"] is not None
    assert wk_k["bars"][-1]["ma20"] is not None

    # 5. Stock Signals K-line recomputed on weekly bars
    sig_k = client.post(
        f"/api/stocks/{sym}/signals-kline",
        json={
            "strategy_id": "volume_surge",
            "params": weekly_params,
            "universe": weekly_universe,
            "period": "week",
            "adjust": "qfq",
            "limit": 2500,
        },
    )
    assert sig_k.status_code == 200
    assert sig_k.json()["period"] == "week"

    # 6. Commodity series weekly resampling
    comm_day = client.get("/api/commodities/CHEM.PTA.SPOT/series?period=day&limit=1500").json()
    comm_wk = client.get("/api/commodities/CHEM.PTA.SPOT/series?period=week&limit=1500").json()
    assert comm_wk["period"] == "week"
    assert len(comm_day["bars"]) > len(comm_wk["bars"]) * 3

    # 7. Dashboard bundle contains zoom/pan & multi-period UI controls
    html = client.get("/").text
    asset_match = re.search(r"/assets/index-[^\"]+\.js", html)
    assert asset_match is not None
    bundle_res = client.get(asset_match.group(0))
    assert bundle_res.status_code == 200
    for marker in ("dataZoom", "周K", "月K"):
        assert marker in bundle_res.text
