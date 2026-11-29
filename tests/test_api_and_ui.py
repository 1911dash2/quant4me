from __future__ import annotations

import shutil
from pathlib import Path

from fastapi.testclient import TestClient

from quant4me.api.app import create_app


def test_dashboard_html_and_core_api_endpoints(tmp_path):
    project_root = Path(__file__).resolve().parent.parent
    shutil.copytree(project_root / "configs", tmp_path / "configs")

    client = TestClient(create_app(project_root=tmp_path))

    # 1. Root serves Web Dashboard HTML
    root_res = client.get("/")
    assert root_res.status_code == 200
    assert "quant4me" in root_res.text

    # 2. Health & Seed isolated test repo
    assert client.get("/api/health").status_code == 200
    seed_res = client.post("/api/sync/seed?years=1")
    assert seed_res.status_code == 200

    summary = client.get("/api/storage/summary").json()
    assert summary["synced_stocks"] == 36
    assert summary["total_bars"] > 5000

    quality = client.get("/api/storage/quality").json()
    assert quality["seed_stocks"] == 36
    assert quality["is_clean"] is False

    # 3. Strategies & Presets
    strats_res = client.get("/api/strategies")
    assert strats_res.status_code == 200
    strats = strats_res.json()
    assert len(strats["strategies"]) >= 2
    assert len(strats["presets"]) >= 2

    preset = client.get("/api/presets/volume_surge").json()
    assert preset["strategy_id"] == "volume_surge"

    # 4. Screen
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

    # 5. K-line (raw & qfq)
    hit0 = scr["hits"][0]
    kline_res = client.get(f"/api/stocks/{hit0['symbol']}/kline?adjust=qfq&limit=80")
    assert kline_res.status_code == 200
    kline = kline_res.json()
    assert len(kline["bars"]) > 40

    # 6. Evaluate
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

    # 7. Exporters (CSV & Tongdaxin)
    csv_res = client.post("/api/export/csv", json={"hits": scr["hits"]})
    assert csv_res.status_code == 200
    assert "股票代码" in csv_res.text

    tdx_res = client.post("/api/export/tdx", json={"hits": scr["hits"]})
    assert tdx_res.status_code == 200
    assert len(tdx_res.text.strip().splitlines()) == scr["hit_count"]

    # 8. Clean API removes seed symbols cleanly
    clean_res = client.post("/api/storage/clean")
    assert clean_res.status_code == 200
    assert clean_res.json()["quality"]["is_clean"] is True
