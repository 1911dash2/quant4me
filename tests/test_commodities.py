"""
大宗/化工品景气雷达、价差配方与股票联动测试 / Tests for commodity cycle radar, spread recipes, and stock linkage.

验证商品代码归一化与表隔离、CSV/在线解析器、价差陈旧度截断、零未来函数共振回测、v1/v2 快照兼容及 API/UI 闭环 /
Verifies symbol normalization, table isolation, CSV/provider parsers, spread staleness cutoff, zero-lookahead backtest, v1/v2 snapshot compatibility, and API/UI end-to-end.
"""

from __future__ import annotations

import asyncio
import datetime as dt
import shutil
import subprocess
from pathlib import Path

import polars as pl
import pytest
from fastapi.testclient import TestClient

from quant4me.api.app import create_app
from quant4me.core.models import (
    SpreadLeg,
    SpreadRecipe,
    StrategyContext,
    UniverseConfig,
    normalize_commodity_symbol,
)
from quant4me.evaluator.signal_evaluator import SignalEvaluator
from quant4me.factors.commodity import (
    attach_commodity_features_asof,
    compute_commodity_radar,
    compute_spread_series,
)
from quant4me.pipelines.commodity_service import CommodityService
from quant4me.pipelines.screen_service import ScreeningService
from quant4me.pipelines.snapshot_service import (
    export_snapshot_archive,
    import_snapshot_archive,
)
from quant4me.providers.commodity_csv import CsvCommodityImporter
from quant4me.providers.commodity_eastmoney import (
    parse_eastmoney_spot_futures_rows,
    parse_sina_futures_kline_rows,
)
from quant4me.providers.commodity_sunsirs import parse_sunsirs_html
from quant4me.providers.seed import SeedDataProvider
from quant4me.storage.repository import MarketRepository
from quant4me.strategies.chem_cycle_resonance import (
    ChemCycleParams,
    ChemCycleResonanceStrategy,
)


def test_commodity_symbol_normalization_and_table_isolation(tmp_path: Path):
    """测试商品代码归一化、演示数据加载不污染股票表及真实 CSV 数据保留 / Test commodity symbol normalization, stock table isolation during seed load, and real CSV preservation."""
    assert normalize_commodity_symbol("pta") == "CHEM.PTA.SPOT"
    assert normalize_commodity_symbol("chem.sa.spot") == "CHEM.SA.SPOT"
    assert normalize_commodity_symbol("fut.ta") == "FUT.TA.SPOT"
    with pytest.raises(ValueError):
        normalize_commodity_symbol("")
    with pytest.raises(ValueError):
        normalize_commodity_symbol("BAD$SYM")

    repo = MarketRepository(tmp_path / "data")
    repo.ensure_commodity_baseline()

    # 验证加载商品演示数据时股票表保持完全为空 / Verify stock tables remain completely empty when seeding commodities
    csvc = CommodityService(repo)
    st = asyncio.run(csvc.load_seed_commodities(years=1))
    assert not st.running
    assert st.completed >= 15

    stock_sum = repo.get_storage_summary()
    assert stock_sum["total_meta_stocks"] == 0
    assert stock_sum["total_bars"] == 0

    comm_sum = repo.get_commodity_storage_summary()
    assert comm_sum["synced_commodities"] >= 15
    assert comm_sum["total_bars"] > 1000

    # 插入一条真实 CSV 来源的商品记录，确保清理演示数据时予以保留 / Insert one real CSV-sourced commodity row and ensure clean(purge_seed=True) preserves it
    repo.upsert_commodity_bars(
        pl.DataFrame(
            [
                {
                    "symbol": "CHEM.CUSTOM.SPOT",
                    "trade_date": dt.date(2026, 11, 20),
                    "price": 12345.0,
                    "source": "csv:custom.csv",
                }
            ]
        ),
        source="csv:custom.csv",
    )
    cleaned = repo.clean_invalid_and_seed_data(purge_seed=True, purge_truncated_max_bars=0)
    assert cleaned["removed_seed_commodity_bars"] > 1000
    remaining = repo.load_commodity_bars()
    assert remaining.height == 1
    assert remaining["symbol"][0] == "CHEM.CUSTOM.SPOT"


def test_csv_importer_long_and_wide_and_provider_parsers(tmp_path: Path):
    """测试长表/宽表 CSV 导入及东财、新浪期货、生意社 HTML 解析器 / Test long/wide CSV importer and Eastmoney, Sina futures, and SunSirs HTML parsers."""
    repo = MarketRepository(tmp_path / "data")
    repo.ensure_commodity_baseline()
    meta_df = repo.load_commodities()

    # 1. Long-format CSV with thousand separators and missing pct_chg
    long_csv = (
        "日期,品种代码,现货价,期货价\n"
        "2026-11-20,CHEM.MDI.SPOT,\"17,500\",\n"
        "2026-11-21,CHEM.MDI.SPOT,\"18,200\",\n"
        "2026-11-21,PTA,\"5,400\",\"5,300\"\n"
    ).encode("utf-8-sig")
    bars_long, new_meta_long = CsvCommodityImporter.parse_csv_bytes(long_csv, meta_df)
    assert new_meta_long == []
    assert bars_long.height == 3
    pta_row = bars_long.filter(pl.col("symbol") == "CHEM.PTA.SPOT").row(0, named=True)
    assert pta_row["price"] == 5400.0
    assert pta_row["ref_futures_price"] == 5300.0

    # 2. Multi-column Wind/Baichuan wide-format CSV matching Chinese names & new custom col
    wide_csv = (
        "时间,聚合MDI,纯碱,自定义酚酮\n"
        "2026-11-24,17800,1920,7650\n"
        "2026-11-25,18050,1960,7700\n"
    ).encode("gbk")
    bars_wide, new_meta_wide = CsvCommodityImporter.parse_csv_bytes(wide_csv, meta_df)
    assert bars_wide.height == 6
    syms = set(bars_wide["symbol"].to_list())
    assert "CHEM.MDI.SPOT" in syms
    assert "CHEM.SA.SPOT" in syms
    assert len(new_meta_wide) == 1

    # 3. Eastmoney, Sina futures (dict & list), and SunSirs HTML parsers
    em_df = parse_eastmoney_spot_futures_rows(
        [
            {
                "TRADE_DATE": "2026-11-20 00:00:00",
                "SPOT_PRICE": 5500,
                "SETTLE_PRICE": 5400,
            }
        ],
        symbol="CHEM.PTA.SPOT",
        start_date=dt.date(2026, 11, 1),
        end_date=dt.date(2026, 11, 30),
    )
    assert em_df.height == 1
    assert em_df["basis"][0] == 100.0

    sina_df_dict = parse_sina_futures_kline_rows(
        [{"d": "2026-11-20", "o": "5380", "h": "5420", "l": "5360", "c": "5410", "v": "100000", "p": "500000"}],
        symbol="CHEM.PTA.SPOT",
        start_date=dt.date(2026, 11, 1),
        end_date=dt.date(2026, 11, 30),
    )
    assert sina_df_dict.height == 1
    assert sina_df_dict["price"][0] == 5410.0

    sina_df_list = parse_sina_futures_kline_rows(
        [["2026-11-21", "5410", "5450", "5400", "5440", "120000", "510000"]],
        symbol="CHEM.PTA.SPOT",
        start_date=dt.date(2026, 11, 1),
        end_date=dt.date(2026, 11, 30),
    )
    assert sina_df_list.height == 1
    assert sina_df_list["price"][0] == 5440.0

    sunsirs_html = """
    <table>
      <tr><th>商品名称</th><th>价格</th><th>日期</th></tr>
      <tr><td>聚合MDI</td><td>18250.00</td><td>2026-11-25</td></tr>
      <tr><td>聚合MDI</td><td>18350.00</td><td>2026-11-26</td></tr>
    </table>
    """
    ss_df = parse_sunsirs_html(
        sunsirs_html,
        symbol="CHEM.MDI.SPOT",
        start_date=dt.date(2026, 11, 1),
        end_date=dt.date(2026, 11, 30),
    )
    assert ss_df.height == 2
    assert ss_df["price"].to_list() == [18250.0, 18350.0]


def test_spread_recipe_staleness_cutoff_prevents_stale_distortion():
    """测试价差配方陈旧度截断防止过期腿价格扭曲价差序列 / Test spread recipe staleness cutoff prevents stale leg quotes from distorting spread series."""
    # PTA 在 11 月 1、5、10、20 日更新；PX 在 11 月 1 日后停更（11 月 20 日陈旧天数 > 10） / PTA updates on Nov 1, 5, 10, 20; PX stops updating after Nov 1 (stale > 10 days on Nov 20!)
    bars = pl.DataFrame(
        [
            {"symbol": "CHEM.PTA.SPOT", "trade_date": dt.date(2026, 11, 1), "price": 5000.0},
            {"symbol": "CHEM.PTA.SPOT", "trade_date": dt.date(2026, 11, 5), "price": 5100.0},
            {"symbol": "CHEM.PTA.SPOT", "trade_date": dt.date(2026, 11, 10), "price": 5200.0},
            {"symbol": "CHEM.PTA.SPOT", "trade_date": dt.date(2026, 11, 20), "price": 5500.0},
            {"symbol": "CHEM.PX.SPOT", "trade_date": dt.date(2026, 11, 1), "price": 7000.0},
        ]
    )
    recipe = SpreadRecipe(
        symbol="CHEM.PTA_MARGIN.SPREAD",
        name="PTA加工费",
        legs=[
            SpreadLeg(symbol="CHEM.PTA.SPOT", coef=1.0),
            SpreadLeg(symbol="CHEM.PX.SPOT", coef=-0.655),
        ],
        constant_offset=0.0,
        max_stale_days=10,
    )
    sp = compute_spread_series(bars, recipe)
    dates = sp["trade_date"].to_list()
    # 11月1日(陈旧0天)、5日(4天)、10日(9天)有效；20日(19天 > 10)必须剔除 / Nov 1 (stale=0), Nov 5 (stale=4), Nov 10 (stale=9) are valid; Nov 20 (stale=19 > 10) must be dropped
    assert dates == [dt.date(2026, 11, 1), dt.date(2026, 11, 5), dt.date(2026, 11, 10)]
    assert sp["price"][0] == round(5000.0 - 0.655 * 7000.0, 2)


def test_zero_lookahead_asof_and_chem_cycle_resonance_backtest(tmp_path: Path):
    """测试零前视偏差 as-of 关联及化工周期共振策略选股与评估闭环 / Test zero-lookahead as-of join and ChemCycleResonanceStrategy screening/evaluation loop."""
    repo = MarketRepository(tmp_path / "data")
    repo.ensure_commodity_baseline()

    # Build 40 trading days of stock 999007.SH (mapped to CHEM.SA.SPOT)
    dates = [dt.date(2026, 10, 1) + dt.timedelta(days=i) for i in range(45)]
    stock_rows = []
    comm_rows = []
    for i, d in enumerate(dates):
        # Stock steadily trends above MA20 with +2.0% daily gain every day from day 25..44
        close_p = 10.0 + i * 0.25
        stock_rows.append(
            {
                "symbol": "999007.SH",
                "trade_date": d,
                "open": close_p * 0.98,
                "high": close_p * 1.01,
                "low": close_p * 0.97,
                "close": close_p,
                "pre_close": close_p / 1.02,
                "pct_chg": 2.0,
                "volume": 10000.0,
                "amount": 1000000.0,
                "turnover": 1.5,
                "adj_factor": 1.0,
                "is_suspended": False,
            }
        )
        # Commodity CHEM.SA.SPOT falls slowly until day 35, THEN surges +30% starting day 36
        if i <= 35:
            c_price = 2000.0 - i * 5.0  # strictly falling -> 0% percentile & negative return
        else:
            c_price = 1825.0 + (i - 35) * 120.0
        comm_rows.append(
            {
                "symbol": "CHEM.SA.SPOT",
                "trade_date": d,
                "price": c_price,
                "source": "test",
            }
        )

    repo.upsert_stocks(
        pl.DataFrame(
            [
                {
                    "symbol": "999007.SH",
                    "code": "999007",
                    "name": "[演示]沪主资源G",
                    "board": "sh_main",
                    "list_date": "2010-01-01",
                    "is_st": False,
                }
            ]
        )
    )
    repo.upsert_daily_bars(pl.DataFrame(stock_rows), source="test")
    repo.upsert_commodity_bars(pl.DataFrame(comm_rows), source="test")

    strat = ChemCycleResonanceStrategy()
    ctx = repo.build_strategy_context()
    sigs = strat.run_scan(
        bars_df=repo.load_bars(),
        stocks_df=repo.load_stocks(),
        params=ChemCycleParams(
            comm_lookback_days=20,
            min_comm_pct_chg=3.0,
            max_comm_pctile=30.0,
            ma_window=20,
            min_stock_pct_chg=1.5,
        ),
        universe=UniverseConfig(boards=["sh_main"]),
        context=ctx,
    )
    hit_dates = sigs["trade_date"].to_list()
    # 第 36 天起商品暴涨 +30%，但第 35 天及之前绝不可提前触发信号！ / Must NEVER trigger on or before day 35 despite the massive +30% commodity surge starting on day 36!
    assert all(d >= dates[36] for d in hit_dates)
    assert len(hit_dates) > 0

    # 完整的选股服务 + 信号评估 + K 线标记闭环测试 / Full ScreeningService + SignalEvaluator + K-line inspection closed loop
    screen_res = ScreeningService(repo).run_screen(
        strategy_id="chem_cycle_resonance",
        target_date=dates[-1].isoformat(),
        universe_dict={"boards": ["sh_main"]},
    )
    assert screen_res.hit_count == 1
    assert screen_res.hits[0].symbol == "999007.SH"
    assert screen_res.hits[0].volume_ratio == 0.0

    eval_res = SignalEvaluator(repo).evaluate(
        strategy_id="chem_cycle_resonance",
        params_dict={},
        universe_config=UniverseConfig(boards=["sh_main"]),
    )
    assert eval_res.total_signals == len(hit_dates)
    kline_res = SignalEvaluator(repo).inspect_stock_signals_kline(
        symbol="999007.SH",
        strategy_id="chem_cycle_resonance",
    )
    assert kline_res["signal_count"] > 0


def test_snapshot_roundtrip_and_v1_backward_compatibility(tmp_path: Path):
    """测试 v1 纯股票快照向后兼容导入与 v2 含商品快照往返导出导入 / Test v1 stock-only snapshot backward compatibility and v2 commodity-included snapshot roundtrip."""
    src_repo = MarketRepository(tmp_path / "src")
    src_repo.ensure_commodity_baseline()
    src_repo.upsert_stocks(
        pl.DataFrame(
            [
                {
                    "symbol": "600346.SH",
                    "code": "600346",
                    "name": "恒力石化",
                    "board": "sh_main",
                    "list_date": "2001-08-20",
                    "is_st": False,
                }
            ]
        )
    )
    src_repo.upsert_daily_bars(
        pl.DataFrame(
            [
                {
                    "symbol": "600346.SH",
                    "trade_date": dt.date(2026, 11, 20),
                    "open": 14.0,
                    "high": 14.5,
                    "low": 13.8,
                    "close": 14.2,
                    "pre_close": 14.0,
                    "pct_chg": 1.43,
                    "volume": 50000.0,
                    "amount": 71000000.0,
                    "turnover": 0.8,
                    "adj_factor": 1.0,
                    "is_suspended": False,
                }
            ]
        ),
        source="eastmoney",
    )

    # Export v1 stock-only snapshot (no real commodities yet)
    v1_archive = export_snapshot_archive(src_repo, output_path=tmp_path / "v1.tar.gz")
    assert v1_archive["commodity_bars"] == 0

    # Destination has local real commodity data that must survive importing v1 stock-only snapshot
    dst_repo = MarketRepository(tmp_path / "dst")
    dst_repo.upsert_commodity_bars(
        pl.DataFrame(
            [
                {
                    "symbol": "CHEM.PTA.SPOT",
                    "trade_date": dt.date(2026, 11, 20),
                    "price": 5450.0,
                    "source": "csv:local.csv",
                }
            ]
        ),
        source="csv:local.csv",
    )
    import_snapshot_archive(dst_repo, Path(v1_archive["path"]))
    assert dst_repo.get_storage_summary()["synced_stocks"] == 1
    assert dst_repo.get_commodity_storage_summary()["total_bars"] == 1

    # Now export v2 snapshot WITH real commodity data and restore into fresh repo
    src_repo.upsert_commodity_bars(
        pl.DataFrame(
            [
                {
                    "symbol": "CHEM.PTA.SPOT",
                    "trade_date": dt.date(2026, 11, 20),
                    "price": 5450.0,
                    "source": "eastmoney_spot",
                }
            ]
        ),
        source="eastmoney_spot",
    )
    v2_archive = export_snapshot_archive(src_repo, output_path=tmp_path / "v2.tar.gz")
    assert v2_archive["commodity_bars"] == 1

    fresh_repo = MarketRepository(tmp_path / "fresh")
    import_snapshot_archive(fresh_repo, Path(v2_archive["path"]))
    assert fresh_repo.get_commodity_storage_summary()["total_bars"] == 1
    assert fresh_repo.get_commodity_sync_state_map()["CHEM.PTA.SPOT"]["source"] == "eastmoney_spot"


def test_commodity_api_and_ui_end_to_end(tmp_path: Path):
    """测试大宗商品雷达、序列、CSV 导入、映射/价差增删改查及前端页面 JS 语法 / Test commodity radar API, series, CSV import, mapping/spread CRUD, and UI JS syntax."""
    project_root = Path(__file__).resolve().parent.parent
    shutil.copytree(project_root / "configs", tmp_path / "configs")
    client = TestClient(create_app(project_root=tmp_path))

    # 1. HTML dashboard preserves existing IDs and embeds tab-commodities + valid JS
    html = client.get("/").text
    assert "evaluatorActionBox" in html
    assert "tab-commodities" in html
    script_code = html.split("<script>")[1].split("</script>")[0]
    js_tmp = tmp_path / "dashboard_check.js"
    js_tmp.write_text(script_code, encoding="utf-8")
    node_bin = shutil.which("node") or shutil.which("node", path="/usr/local/bin:/opt/homebrew/bin")
    if node_bin:
        proc = subprocess.run([node_bin, "--check", str(js_tmp)], capture_output=True, text=True)
        assert proc.returncode == 0, proc.stderr

    # 2. Seed stocks + commodities via /api/sync/seed
    assert client.post("/api/sync/seed?years=1").status_code == 200

    # 3. Overview & radar filtering (including spread CHEM.PTA_MARGIN.SPREAD)
    ov = client.get("/api/commodities/overview").json()
    assert ov["summary"]["synced_commodities"] >= 15
    assert ov["summary"]["spread_count"] >= 3
    syms = {it["symbol"]: it for it in ov["items"]}
    assert "CHEM.PTA_MARGIN.SPREAD" in syms
    assert syms["CHEM.PTA_MARGIN.SPREAD"]["bar_count"] > 100

    # 4. Series endpoint (raw + spread)
    s_pta = client.get("/api/commodities/CHEM.PTA.SPOT/series?limit=60").json()
    assert len(s_pta["bars"]) == 60
    assert s_pta["percentiles"]["p20"] is not None
    assert len(s_pta["linked_stocks"]) >= 1

    s_spread = client.get("/api/commodities/CHEM.PTA_MARGIN.SPREAD/series?limit=60").json()
    assert len(s_spread["bars"]) == 60

    # 5. Stock-commodity linkage endpoint for 999007.SH
    sc = client.get("/api/stocks/999007.SH/commodities").json()
    assert sc["stock_symbol"] == "999007.SH"
    assert len(sc["commodities"]) >= 2

    # 6. CSV import endpoint
    imp = client.post(
        "/api/commodities/import-csv",
        json={
            "filename": "mdi_patch.csv",
            "symbol": "CHEM.MDI.SPOT",
            "content_text": "date,price\n2026-11-28,18900\n2026-11-29,19100\n",
        },
    )
    assert imp.status_code == 200
    assert imp.json()["imported_rows"] == 2

    # 7. Custom mapping & custom spread CRUD
    put_map = client.put(
        "/api/commodities/mappings",
        json={
            "commodity_symbol": "CHEM.SA.SPOT",
            "stock_symbol": "600000.SH",
            "stock_name": "测试化工股",
            "role": "product",
            "direction": "positive",
            "weight": 0.8,
        },
    )
    assert put_map.status_code == 200
    assert client.delete(
        "/api/commodities/mappings?commodity_symbol=CHEM.SA.SPOT&stock_symbol=600000.SH"
    ).status_code == 200

    put_sp = client.put(
        "/api/commodities/spreads/CHEM.TEST_SPREAD.SPREAD",
        json={
            "name": "测试自定义价差",
            "legs": [{"symbol": "CHEM.PTA.SPOT", "coef": 1.0}, {"symbol": "CHEM.MEG.SPOT", "coef": -0.5}],
            "constant_offset": 100.0,
            "max_stale_days": 10,
        },
    )
    assert put_sp.status_code == 200
    assert client.delete("/api/commodities/spreads/CHEM.TEST_SPREAD.SPREAD").status_code == 200
