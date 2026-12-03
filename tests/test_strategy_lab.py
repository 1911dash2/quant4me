"""
策略实验室全流程测试 / End-to-end tests for Strategy Lab.

验证技术与估值因子无未来函数泄露、独立策略代码生成、OpenAI/Anthropic/本地规则适配器及密钥隐私、热重载过滤、按需自动同步、双轨回测与策略晋升 /
Verifies zero-lookahead factors, standalone codegen, LLM/local adapters & key privacy, reload options, auto-sync, dual backtesting, and promotion.
"""

from __future__ import annotations

import ast
import asyncio
import datetime as dt
import json
import os
import shutil
import subprocess
import time
from pathlib import Path

import httpx
import polars as pl
from fastapi.testclient import TestClient

from quant4me.api.app import create_app
from quant4me.cli import main as cli_main
from quant4me.core.models import UniverseConfig
from quant4me.factors.technical import (
    cross_up_col_expr,
    ema_expr,
    ensure_boll_cols,
    ensure_kdj_cols,
    ensure_macd_cols,
    ensure_rsi_cols,
    ma_expr,
    wrap_temporal_col_expr,
)
from quant4me.factors.valuation import attach_valuation_features_asof
from quant4me.providers.seed import SeedDataProvider
from quant4me.storage.repository import BARS_SCHEMA
from quant4me.strategies.registry import refresh_strategies
from quant4me.strategy_lab.codegen import render_standalone_strategy_py
from quant4me.strategy_lab.compiler import compile_dsl_to_strategy_cls
from quant4me.strategy_lab.dsl import ConditionGroup, LeafCondition, OperandSpec, StrategyDSL
from quant4me.strategy_lab.llm import generate_strategy_from_prompt


def _setup_isolated_root(tmp_path: Path) -> Path:
    """在临时目录构建隔离的项目根目录与配置 / Set up an isolated project root directory with configs for testing."""
    import yaml

    project_root = Path(__file__).resolve().parent.parent
    shutil.copytree(project_root / "configs", tmp_path / "configs")
    settings_file = tmp_path / "configs" / "settings.yaml"
    if settings_file.exists():
        cfg = yaml.safe_load(settings_file.read_text(encoding="utf-8")) or {}
        cfg.setdefault("lab", {})["enable_in_main"] = False
        settings_file.write_text(yaml.safe_dump(cfg, allow_unicode=True), encoding="utf-8")
    (tmp_path / "lab_strategies").mkdir(parents=True, exist_ok=True)
    (tmp_path / "src" / "quant4me" / "strategies").mkdir(parents=True, exist_ok=True)
    return tmp_path


def test_technical_and_valuation_factors_no_future_leak():
    """测试技术因子与估值 as-of 拼接不存在未来函数泄露 / Test technical indicators and valuation as-of join have zero future leak."""
    dates = [dt.date(2026, 1, 1) + dt.timedelta(days=i) for i in range(40)]
    df = pl.DataFrame(
        {
            "symbol": ["000001.SZ"] * 40,
            "trade_date": dates,
            "open": [10.0 + i * 0.1 for i in range(40)],
            "high": [10.3 + i * 0.1 for i in range(40)],
            "low": [9.8 + i * 0.1 for i in range(40)],
            "close": [10.1 + i * 0.12 for i in range(40)],
            "pre_close": [10.0 + i * 0.12 for i in range(40)],
            "pct_chg": [1.0] * 40,
            "volume": [1000.0 + i * 20 for i in range(40)],
            "amount": [1e7] * 40,
            "turnover": [2.5] * 40,
        }
    )
    df = df.with_columns(
        ma_expr("close", 5).alias("ma5"),
        ema_expr("close", 10).alias("ema10"),
    )
    df, (dif_c, dea_c, _) = ensure_macd_cols(df)
    df, (k_c, d_c, j_c) = ensure_kdj_cols(df)
    df, rsi_c = ensure_rsi_cols(df)
    df, (m_c, u_c, l_c, w_c) = ensure_boll_cols(df)
    df = df.with_columns(cross_up_col_expr("ma5", "ema10").alias("cu"))
    df = df.with_columns(wrap_temporal_col_expr("cu", within_days=5).alias("cu_within5"))
    assert dif_c in df.columns and dea_c in df.columns
    assert k_c in df.columns and d_c in df.columns and j_c in df.columns
    assert rsi_c in df.columns
    assert m_c in df.columns and u_c in df.columns and l_c in df.columns and w_c in df.columns
    assert float(df[rsi_c].tail(1)[0]) > 50.0

    # 估值向后 join_asof 绝不能匹配到未来交易日的估值行 / Valuation backward join_asof must never match future valuation rows
    val_df = pl.DataFrame(
        {
            "symbol": ["000001.SZ", "000001.SZ"],
            "trade_date": [dates[5], dates[30]],
            "pe_ttm": [20.0, 99.0],
            "pb_mrq": [2.0, 9.9],
            "ps_ttm": [3.0, 8.0],
            "pcf_ttm": [10.0, 25.0],
            "total_mv": [150.0, 300.0],
            "circ_mv": [100.0, 200.0],
        }
    )
    joined = attach_valuation_features_asof(df, val_df, max_stale_days=15)
    assert joined.filter(pl.col("trade_date") == dates[4])["pe_ttm"][0] is None
    assert joined.filter(pl.col("trade_date") == dates[10])["pe_ttm"][0] == 20.0
    assert joined.filter(pl.col("trade_date") == dates[29])["pe_ttm"][0] is None  # >15d stale
    assert joined.filter(pl.col("trade_date") == dates[31])["pe_ttm"][0] == 99.0


def test_codegen_standalone_zero_lab_dependency_and_no_negative_shift():
    """测试生成的独立策略 Python 代码不依赖 strategy_lab 且无负偏移 / Test generated standalone strategy Python code has zero strategy_lab dependency and no negative shift."""
    dsl = StrategyDSL(
        strategy_id="low_pe_ma_surge",
        display_name="低PE放量站上20日线",
        description="市盈率小于30且放量站上20日线",
        explanation=["PE(TTM) <= 30", "量比 >= 2.0", "收盘 > MA20"],
        root=ConditionGroup(
            logic="and",
            conditions=[
                LeafCondition(
                    id="c1",
                    label="PE <= 30",
                    op="lte",
                    left=OperandSpec(kind="indicator", name="pe_ttm"),
                    right=OperandSpec(kind="constant", value=30.0, param_key="max_pe", param_title="最大PE"),
                ),
                LeafCondition(
                    id="c2",
                    label="5日量比 >= 2.0",
                    op="gte",
                    left=OperandSpec(kind="indicator", name="vol_ratio", params={"metric": "volume", "window": 5}),
                    right=OperandSpec(kind="constant", value=2.0, param_key="min_vol_ratio", param_title="最小量比"),
                ),
                LeafCondition(
                    id="c3",
                    label="收盘价站上20日均线",
                    op="gt",
                    left=OperandSpec(kind="indicator", name="close"),
                    right=OperandSpec(kind="indicator", name="ma", params={"field": "close", "window": 20}),
                ),
            ],
        ),
    )
    compiled_cls = compile_dsl_to_strategy_cls(dsl)
    assert "max_pe" in compiled_cls.default_params()
    assert "min_vol_ratio" in compiled_cls.default_params()

    py_code = render_standalone_strategy_py(dsl)
    assert "strategy_lab" not in py_code
    assert "shift(-" not in py_code
    ast.parse(py_code)


def test_llm_adapters_openai_anthropic_and_key_privacy(tmp_path: Path, monkeypatch):
    """测试 OpenAI/Anthropic 适配器请求头鉴权、两阶段解析及 API 密钥不泄露至前端 / Test OpenAI/Anthropic adapters, two-stage parsing, and API key privacy."""
    root = _setup_isolated_root(tmp_path)
    cfg_path = root / "configs" / "llm.yaml"

    monkeypatch.setenv("DEEPSEEK_API_KEY", "sk-secret-test-key")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-secret-test")

    sample_dsl_json = json.dumps(
        {
            "strategy_id": "llm_ma_cross",
            "display_name": "LLM均线金叉",
            "description": "5日均线上穿10日均线",
            "explanation": ["5日均线金叉10日均线"],
            "universe": {"exclude_suspended": True, "exclude_st": True, "min_listed_days": 0, "boards": ["sh_main", "sz_main"]},
            "root": {
                "logic": "and",
                "conditions": [
                    {
                        "id": "c1",
                        "label": "MA5金叉MA10",
                        "op": "cross_up",
                        "left": {"kind": "indicator", "name": "ma", "params": {"field": "close", "window": 5}},
                        "right": {"kind": "indicator", "name": "ma", "params": {"field": "close", "window": 10}},
                    }
                ],
            },
        },
        ensure_ascii=False,
    )
    stage1_json = json.dumps(
        {"required_domains": ["bars"], "estimated_lookback_days": 20, "unsupported_items": [], "cleaned_prompt": "5日均线上穿10日均线"},
        ensure_ascii=False,
    )

    oa_calls = [0]

    def oa_handler(request: httpx.Request) -> httpx.Response:
        """模拟 OpenAI 兼容接口响应 / Mock OpenAI-compatible HTTP response."""
        assert request.headers.get("Authorization") == "Bearer sk-secret-test-key"
        oa_calls[0] += 1
        content = stage1_json if oa_calls[0] == 1 else sample_dsl_json
        return httpx.Response(200, json={"choices": [{"message": {"content": content}}]})

    res_oa = asyncio.run(
        generate_strategy_from_prompt(
            prompt="5日均线上穿10日均线",
            provider_id="deepseek",
            config_path=cfg_path,
            transport=httpx.MockTransport(oa_handler),
        )
    )
    assert res_oa.dsl is not None
    assert res_oa.dsl.strategy_id == "llm_ma_cross"

    ant_calls = [0]

    def ant_handler(request: httpx.Request) -> httpx.Response:
        """模拟 Anthropic Messages 接口响应 / Mock Anthropic Messages HTTP response."""
        assert request.headers.get("x-api-key") == "sk-ant-secret-test"
        ant_calls[0] += 1
        content = stage1_json if ant_calls[0] == 1 else sample_dsl_json
        return httpx.Response(200, json={"content": [{"type": "text", "text": content}]})

    res_ant = asyncio.run(
        generate_strategy_from_prompt(
            prompt="5日均线上穿10日均线",
            provider_id="anthropic",
            config_path=cfg_path,
            transport=httpx.MockTransport(ant_handler),
        )
    )
    assert res_ant.dsl is not None
    assert res_ant.dsl.display_name == "LLM均线金叉"

    # API 接口绝不可将环境变量中的密钥泄露给前端 / API must never leak env secrets to frontend
    client = TestClient(create_app(project_root=root))
    prov_resp = client.get("/api/lab/providers")
    assert prov_resp.status_code == 200
    assert "sk-secret-test-key" not in prov_resp.text
    assert "sk-ant-secret-test" not in prov_resp.text


def test_local_rule_adapter_handles_recent_days_red_close_and_t_minus_offset():
    """测试本地规则适配器正确解析近 N 日窗口、收红及 T-1 放量倍数 / Test LocalRuleAdapter parses recent-N-days, red close, and T-1 volume ratio offset."""
    res = asyncio.run(
        generate_strategy_from_prompt(
            prompt="最近 5 天涨停破板且收盘红，且T-1 日放量 2 倍+",
            provider_id="rule_local",
        )
    )
    assert res.dsl is not None
    leaves = res.dsl.iter_leaves()
    assert len(leaves) == 3
    assert leaves[0].left.name == "is_limit_up"
    assert leaves[0].within_days == 5
    assert leaves[1].left.name == "pct_chg"
    assert leaves[1].op == "gt"
    assert leaves[2].left.name == "vol_ratio"
    assert leaves[2].right is not None and leaves[2].right.value == 2.0


def test_serve_reload_options_watch_only_code_and_configs(tmp_path: Path):
    """测试 uvicorn 热重载仅监听源码与配置目录而不监听数据或实验室目录 / Test serve reload options watch only src and configs directories."""
    from quant4me.cli import _resolve_reload_options

    root = _setup_isolated_root(tmp_path)
    (root / "src" / "quant4me").mkdir(parents=True, exist_ok=True)
    (root / "data").mkdir(parents=True, exist_ok=True)
    dirs, includes = _resolve_reload_options(root)
    assert str(root / "src" / "quant4me") in dirs
    assert str(root / "configs") in dirs
    assert all("data" not in d and "lab_strategies" not in d for d in dirs)
    assert set(includes) == {"*.py", "*.yaml", "*.html"}


def test_lab_end_to_end_data_check_autosync_backtest_save_promote_and_cli(tmp_path: Path):
    """测试策略实验室生成、不支持项剔除、按需同步、双轨回测、保存、晋升与 CLI 全链路 / Test Strategy Lab end-to-end flow: generate, data check, auto-sync, dual backtest, save, promote, and CLI."""
    root = _setup_isolated_root(tmp_path)
    try:
        client = TestClient(create_app(project_root=root, provider=SeedDataProvider()))

        # 1. Built-in dashboard embeds tab-lab & valid JS
        html = client.get("/").text
        assert "tab-lab" in html
        script_code = html.split("<script>")[1].split("</script>")[0]
        js_tmp = tmp_path / "lab_dashboard.js"
        js_tmp.write_text(script_code, encoding="utf-8")
        node_bin = shutil.which("node") or shutil.which("node", path="/usr/local/bin:/opt/homebrew/bin")
        if node_bin:
            proc = subprocess.run([node_bin, "--check", str(js_tmp)], capture_output=True, text=True)
            assert proc.returncode == 0, proc.stderr

        # Seed 1-year bars
        assert client.post("/api/sync/seed?years=1").status_code == 200
        dates_res = client.get("/api/trade-dates").json()
        end_date = dates_res["latest"]
        start_date = (dt.date.fromisoformat(end_date) - dt.timedelta(days=150)).isoformat()

        # 2. Unsupported condition detection & one-click drop regeneration
        gen_unsup = client.post(
            "/api/lab/generate",
            json={
                "prompt": "市盈率小于55，主力资金净流入，放量1.8倍，剔除ST",
                "provider_id": "rule_local",
                "start_date": start_date,
                "end_date": end_date,
            },
        )
        assert gen_unsup.status_code == 200
        unsup_data = gen_unsup.json()
        assert unsup_data["dsl"] is None
        assert unsup_data["data_check"]["status"] == "unsupported"
        assert len(unsup_data["data_check"]["unsupported_items"]) >= 1
        cleaned_prompt = unsup_data["data_check"]["cleaned_prompt"]
        assert "主力资金" not in cleaned_prompt

        # 3. Regenerate after dropping unsupported -> requires valuation & index sync
        gen_ok = client.post(
            "/api/lab/generate",
            json={
                "prompt": cleaned_prompt,
                "provider_id": "rule_local",
                "ignore_unsupported": True,
                "symbols": ["999001.SH", "999002.SH", "999106.SZ"],
                "start_date": start_date,
                "end_date": end_date,
            },
        )
        assert gen_ok.status_code == 200
        ok_data = gen_ok.json()
        assert ok_data["dsl"] is not None
        assert ok_data["data_check"]["status"] == "sync_required"
        tasks = ok_data["data_check"]["missing_sync_tasks"]
        domains_to_sync = {t["domain"] for t in tasks}
        assert "valuation" in domains_to_sync
        assert "index" in domains_to_sync

        # 4. Trigger auto-sync and wait until completion
        st_res = client.post("/api/lab/sync/start", json={"tasks": tasks})
        assert st_res.status_code == 200
        for _ in range(50):
            cur_st = client.get("/api/lab/sync/status").json()
            if not cur_st["running"]:
                break
            time.sleep(0.1)
        assert cur_st["running"] is False
        assert cur_st["stage"] == "done"

        # Verify valuation stored separately without altering BARS_SCHEMA
        assert (root / "data" / "valuation" / "valuation.parquet").exists()
        bars_pq = pl.read_parquet(root / "data" / "daily" / "bars.parquet")
        assert set(bars_pq.columns) == set(BARS_SCHEMA.keys())

        # Re-check data sufficiency -> now ready
        recheck = client.post(
            "/api/lab/check-data",
            json={
                "dsl": ok_data["dsl"],
                "symbols": ["999001.SH", "999002.SH", "999106.SZ"],
                "start_date": start_date,
                "end_date": end_date,
            },
        ).json()
        assert recheck["ready"] is True
        assert recheck["status"] == "ready"

        # 5. Dual Backtest (Signal Stats + Portfolio Backtest + K-line inspection)
        bt_res = client.post(
            "/api/lab/backtest",
            json={
                "dsl": ok_data["dsl"],
                "symbols": ["999001.SH", "999002.SH", "999106.SZ"],
                "start_date": start_date,
                "end_date": end_date,
                "backtest_config": {
                    "hold_days": 5,
                    "take_profit_pct": 12.0,
                    "stop_loss_pct": 6.0,
                    "max_positions": 5,
                },
            },
        )
        assert bt_res.status_code == 200
        bt = bt_res.json()
        assert len(bt["signal_eval"]["horizon_stats"]) == 4
        assert len(bt["portfolio"]["equity_curve"]) > 20
        assert bt["portfolio"]["metrics"]["benchmark_return_pct"] is not None

        kline_res = client.post(
            "/api/stocks/999001.SH/signals-kline",
            json={
                "strategy_id": bt["kline_strategy_id"],
                "params": {},
                "universe": ok_data["dsl"]["universe"],
                "adjust": "qfq",
            },
        )
        assert kline_res.status_code == 200
        assert "bars" in kline_res.json()

        # 6. Save to lab_strategies/ (isolated)
        save_res = client.put(
            "/api/lab/strategies/test_val_surge",
            json={
                "dsl": ok_data["dsl"],
                "display_name": "测试低PE放量",
            },
        )
        assert save_res.status_code == 200
        assert (root / "lab_strategies" / "test_val_surge.json").exists()
        assert (root / "lab_strategies" / "test_val_surge.py").exists()
        assert "strategy_lab" not in (root / "lab_strategies" / "test_val_surge.py").read_text(encoding="utf-8")

        # Main strategies do NOT include it while enable_in_main=False
        main_before = client.get("/api/strategies").json()["strategies"]
        assert all(s["strategy_id"] != "test_val_surge" for s in main_before)

        # Toggle enable_in_main=True -> appears in main catalog
        cfg_res = client.put("/api/lab/config", json={"enable_in_main": True})
        assert cfg_res.status_code == 200 and cfg_res.json()["enable_in_main"] is True
        main_enabled = client.get("/api/strategies").json()["strategies"]
        assert any(s["strategy_id"] == "test_val_surge" for s in main_enabled)

        # Toggle back to False -> removed from main catalog
        client.put("/api/lab/config", json={"enable_in_main": False})
        main_disabled = client.get("/api/strategies").json()["strategies"]
        assert all(s["strategy_id"] != "test_val_surge" for s in main_disabled)

        # 7. Promote into main strategies/ via API -> permanently in main catalog & runnable in /api/screen
        prom_res = client.post("/api/lab/strategies/test_val_surge/promote")
        assert prom_res.status_code == 200
        assert (root / "src" / "quant4me" / "strategies" / "test_val_surge.py").exists()
        main_after = client.get("/api/strategies").json()["strategies"]
        assert any(s["strategy_id"] == "test_val_surge" for s in main_after)

        scr_res = client.post(
            "/api/screen",
            json={
                "strategy_id": "test_val_surge",
                "params": {},
                "universe": ok_data["dsl"]["universe"],
                "start_date": start_date,
                "end_date": end_date,
                "symbols": ["999001.SH", "999002.SH", "999106.SZ"],
            },
        )
        assert scr_res.status_code == 200

        # 8. CLI lab generate / list / promote works in isolated project_root
        cli_main(
            ["lab", "generate", "站上20日均线，换手率大于2%", "--save", "cli_ma_turn"],
            project_root=root,
        )
        assert (root / "lab_strategies" / "cli_ma_turn.py").exists()
        cli_main(["lab", "list"], project_root=root)
        cli_main(["lab", "promote", "cli_ma_turn"], project_root=root)
        assert (root / "src" / "quant4me" / "strategies" / "cli_ma_turn.py").exists()
    finally:
        # 退出时重置模块级策略注册表以免影响后续测试 / Reset module-level strategy registry so subsequent tests see clean project strategies
        refresh_strategies(lab_dir=None, include_lab=False, extra_builtin_dir=None)
