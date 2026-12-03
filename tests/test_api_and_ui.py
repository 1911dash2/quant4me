"""
Web 看板与核心 REST API 端到端测试 / End-to-end tests for Web dashboard HTML and core REST API endpoints.

验证前端页面渲染、健康检查、演示数据初始化、预设管理、选股扫描、K 线、信号评估及导出接口 /
Verifies dashboard HTML rendering, health check, seed sync, preset CRUD, screening, K-line, evaluation, and export endpoints.
"""

from __future__ import annotations

import re
import shutil
from pathlib import Path

from fastapi.testclient import TestClient

from quant4me.api.app import create_app


def test_dashboard_html_and_core_api_endpoints(tmp_path):
    """测试 Web 看板页面与核心 API 接口全流程 / Test Web dashboard HTML and core API endpoints end-to-end."""
    project_root = Path(__file__).resolve().parent.parent
    shutil.copytree(project_root / "configs", tmp_path / "configs")

    client = TestClient(create_app(project_root=tmp_path))

    # 1. 根路径返回 React SPA 且加载前端 JS 产物 / 1. Root serves React SPA HTML and loads built JS bundle
    root_res = client.get("/")
    assert root_res.status_code == 200
    assert "Quant4Mine" in root_res.text
    assert '<div id="root"></div>' in root_res.text
    assert "yamlEditor" not in root_res.text
    asset_match = re.search(r"/assets/index-[^\"]+\.js", root_res.text)
    assert asset_match is not None
    js_res = client.get(asset_match.group(0))
    assert js_res.status_code == 200
    assert "/api/evaluate" in js_res.text

    # 2. 健康检查与隔离测试库演示数据初始化 / 2. Health & Seed isolated test repo
    assert client.get("/api/health").status_code == 200
    seed_res = client.post("/api/sync/seed?years=1")
    assert seed_res.status_code == 200

    summary = client.get("/api/storage/summary").json()
    assert summary["synced_stocks"] == 36
    assert summary["total_bars"] > 5000

    quality = client.get("/api/storage/quality").json()
    assert quality["seed_stocks"] == 36
    assert quality["is_clean"] is False

    # 3. 策略列表与预设读取 / 3. Strategies & Presets
    strats_res = client.get("/api/strategies")
    assert strats_res.status_code == 200
    strats = strats_res.json()
    assert len(strats["strategies"]) >= 2
    assert len(strats["presets"]) >= 2

    preset = client.get("/api/presets/volume_surge").json()
    assert preset["strategy_id"] == "volume_surge"
    assert preset["is_builtin"] is True

    # 3b. DuckDB 自定义预设保存与删除 / 3b. Save-as & Delete custom preset in DuckDB
    put_res = client.put(
        "/api/presets/custom_surge",
        json={
            "strategy_id": "volume_surge",
            "name": "双创倍量测试",
            "universe": {
                "exclude_suspended": True,
                "exclude_st": True,
                "min_listed_days": 30,
                "boards": ["chinext", "star"],
            },
            "params": {
                "metric": "amount",
                "combine_mode": "or",
                "rules": [{"offset": 1, "min_ratio": 2.5, "enabled": True}],
            },
        },
    )
    assert put_res.status_code == 200
    assert put_res.json()["is_builtin"] is False

    got_custom = client.get("/api/presets/custom_surge")
    assert got_custom.status_code == 200
    assert got_custom.json()["params"]["metric"] == "amount"

    del_builtin = client.delete("/api/presets/volume_surge")
    assert del_builtin.status_code == 400

    del_custom = client.delete("/api/presets/custom_surge")
    assert del_custom.status_code == 200
    assert all(p["preset_name"] != "custom_surge" for p in del_custom.json()["presets"])

    # 4. 选股扫描 / 4. Screen
    scr_res = client.post(
        "/api/screen",
        json={
            "strategy_id": "volume_surge",
            "params": preset["params"],
            "universe": preset["universe"],
        },
    )
    assert scr_res.status_code == 200
    scr = scr_res.json()
    assert scr["hit_count"] >= 8
    rules_text = " ".join(h["matched_rule"] for h in scr["hits"])
    assert "T+1" in rules_text and "T+2" in rules_text

    # 5. K 线查询（原始价与前复权） / 5. K-line (raw & qfq)
    hit0 = scr["hits"][0]
    kline_res = client.get(f"/api/stocks/{hit0['symbol']}/kline?adjust=qfq&limit=80")
    assert kline_res.status_code == 200
    kline = kline_res.json()
    assert len(kline["bars"]) > 40

    # 6. 信号评估 / 6. Evaluate
    ev_res = client.post(
        "/api/evaluate",
        json={
            "strategy_id": "volume_surge",
            "params": preset["params"],
            "universe": preset["universe"],
        },
    )
    assert ev_res.status_code == 200
    ev = ev_res.json()
    assert ev["total_signals"] > 10
    assert len(ev["horizon_stats"]) == 4

    # 7. 结果导出（CSV 与通达信 TXT） / 7. Exporters (CSV & Tongdaxin)
    csv_res = client.post("/api/export/csv", json={"hits": scr["hits"]})
    assert csv_res.status_code == 200
    assert "股票代码" in csv_res.text

    tdx_res = client.post("/api/export/tdx", json={"hits": scr["hits"]})
    assert tdx_res.status_code == 200
    assert len(tdx_res.text.strip().splitlines()) == scr["hit_count"]

    # 8. 数据清理接口彻底清除演示标的 / 8. Clean API removes seed symbols cleanly
    clean_res = client.post("/api/storage/clean")
    assert clean_res.status_code == 200
    assert clean_res.json()["quality"]["is_clean"] is True
