"""
行情快照导出、安全导入与启动自动加载测试 / Tests for snapshot export, safe archive import, and startup auto-loading.

验证演示数据剔除与用户预设保留、路径穿越防护、流式下载、生命周期自动加载及环境变量覆盖 /
Verifies seed exclusion and preset preservation, path traversal rejection, streaming download, lifespan auto-load, and env overrides.
"""

from __future__ import annotations

import asyncio
import datetime as dt
import io
import tarfile
import time
from pathlib import Path

import httpx
import polars as pl
import pytest
import yaml
from fastapi.testclient import TestClient

from quant4me.api.app import create_app
from quant4me.config import get_project_root, load_settings
from quant4me.pipelines.snapshot_service import (
    download_and_import_snapshot,
    export_snapshot_archive,
    import_snapshot_archive,
)
from quant4me.storage.repository import MarketRepository
from quant4me.strategies.registry import load_presets, save_preset


def _sample_stocks_df() -> pl.DataFrame:
    """构造含真实股与演示股的测试股票元数据表 / Build sample stocks metadata DataFrame with real and seed symbols."""
    now_iso = dt.datetime.now().isoformat(timespec="seconds")
    return pl.DataFrame(
        [
            {
                "symbol": "000001.SZ",
                "code": "000001",
                "name": "平安银行",
                "board": "sz_main",
                "list_date": "1991-04-03",
                "is_st": False,
                "updated_at": now_iso,
            },
            {
                "symbol": "999001.SZ",
                "code": "999001",
                "name": "演示股票",
                "board": "sz_main",
                "list_date": "2020-01-01",
                "is_st": False,
                "updated_at": now_iso,
            },
        ]
    )


def _sample_bars_df() -> pl.DataFrame:
    """构造测试日线行情 DataFrame / Build sample daily bars DataFrame."""
    rows = []
    for sym in ("000001.SZ", "999001.SZ"):
        for i in range(5):
            td = dt.date(2026, 11, 20) + dt.timedelta(days=i)
            rows.append(
                {
                    "symbol": sym,
                    "trade_date": td,
                    "open": 10.0,
                    "high": 10.5,
                    "low": 9.8,
                    "close": 10.2,
                    "pre_close": 10.0,
                    "pct_chg": 2.0,
                    "volume": 1000.0 + i,
                    "amount": 1020000.0,
                    "turnover": 1.2,
                    "adj_factor": 1.0,
                    "is_suspended": False,
                }
            )
    return pl.DataFrame(rows)


def test_export_and_import_snapshot_roundtrip_excludes_seed_and_preserves_presets(tmp_path: Path):
    """测试快照导出导入往返自动剔除演示数据并保留用户自定义预设 / Test snapshot export/import roundtrip excludes seed data and preserves user presets."""
    src_repo = MarketRepository(tmp_path / "src_data")
    src_repo.upsert_stocks(_sample_stocks_df())
    all_bars = _sample_bars_df()
    src_repo.upsert_daily_bars(all_bars.filter(pl.col("symbol") == "000001.SZ"), source="eastmoney")
    src_repo.upsert_daily_bars(all_bars.filter(pl.col("symbol") == "999001.SZ"), source="seed")

    out = export_snapshot_archive(src_repo)
    assert out["synced_stocks"] == 1
    assert out["total_bars"] == 5
    archive_path = Path(out["path"])
    assert archive_path.exists()

    dst_repo = MarketRepository(tmp_path / "dst_data")
    # 导入快照前先保存一条自定义预设，导入后必须保持完整 / Save a custom preset before importing snapshot — must stay intact
    save_preset(
        dst_repo,
        "custom_keep",
        {"strategy_id": "volume_surge", "name": "我的自定义预设", "params": {"lookback_days": 5}},
    )

    imported = import_snapshot_archive(dst_repo, archive_path)
    assert imported["synced_stocks"] == 1
    assert imported["total_bars"] == 5
    assert dst_repo.get_sync_state_map()["000001.SZ"]["source"] == "eastmoney"
    assert any(p["preset_name"] == "custom_keep" for p in load_presets(dst_repo))


def test_import_snapshot_rejects_path_traversal(tmp_path: Path):
    """测试快照导入拒绝包含路径穿越（..）的恶意压缩包 / Test snapshot import rejects tar archives containing path traversal entries."""
    bad_tar = tmp_path / "bad.tar.gz"
    with tarfile.open(bad_tar, "w:gz") as tar:
        payload = b"evil"
        info = tarfile.TarInfo(name="../evil.txt")
        info.size = len(payload)
        tar.addfile(info, io.BytesIO(payload))

    repo = MarketRepository(tmp_path / "data")
    with pytest.raises(ValueError, match="不安全路径"):
        import_snapshot_archive(repo, bad_tar)


def test_download_and_import_snapshot_streams_tarball(tmp_path: Path, monkeypatch):
    """测试从 URL 流式下载快照包并回调进度且完成导入 / Test streaming snapshot tarball download with progress callbacks and import."""
    src_repo = MarketRepository(tmp_path / "src_data")
    src_repo.upsert_stocks(_sample_stocks_df().filter(pl.col("symbol") == "000001.SZ"))
    src_repo.upsert_daily_bars(
        _sample_bars_df().filter(pl.col("symbol") == "000001.SZ"), source="sina"
    )
    exported = export_snapshot_archive(src_repo)
    archive_bytes = Path(exported["path"]).read_bytes()

    transport = httpx.MockTransport(
        lambda _req: httpx.Response(
            200,
            content=archive_bytes,
            headers={"content-length": str(len(archive_bytes))},
        )
    )
    monkeypatch.setattr(
        "quant4me.pipelines.snapshot_service.create_ipv4_client",
        lambda timeout=300.0: httpx.AsyncClient(transport=transport, timeout=timeout),
    )

    dst_repo = MarketRepository(tmp_path / "dst_data")
    progress_calls: list[tuple[int, int]] = []
    res = asyncio.run(
        download_and_import_snapshot(
            dst_repo,
            "https://example.com/quant4me-data-snapshot.tar.gz",
            on_progress=lambda d, t: progress_calls.append((d, t)),
        )
    )
    assert res["synced_stocks"] == 1
    assert progress_calls and progress_calls[-1][0] == len(archive_bytes)
    assert dst_repo.default_snapshot_path().exists()


def test_app_lifespan_auto_loads_local_snapshot_and_handles_missing_remote(tmp_path: Path, monkeypatch):
    """测试应用启动时自动加载本地快照并在远程 404 时优雅降级为空闲状态 / Test app lifespan auto-loads local snapshot and gracefully degrades on remote 404."""
    # 先从临时源仓库导出一个干净快照包 / First create a clean snapshot from a temp source repo
    src_repo = MarketRepository(tmp_path / "src")
    src_repo.upsert_stocks(_sample_stocks_df().filter(pl.col("symbol") == "000001.SZ"))
    src_repo.upsert_daily_bars(
        _sample_bars_df().filter(pl.col("symbol") == "000001.SZ"), source="eastmoney"
    )
    exported = export_snapshot_archive(src_repo)
    snap_bytes = Path(exported["path"]).read_bytes()

    # 场景 A：data/ 为空时启动自动加载本地快照 / Case A: Local snapshot exists on startup with empty data/
    proj_a = tmp_path / "proj_a"
    (proj_a / "configs").mkdir(parents=True)
    (proj_a / "configs" / "settings.yaml").write_text(
        "storage:\n  data_dir: data\nsync:\n  auto_load_snapshot_on_startup: true\n",
        encoding="utf-8",
    )
    local_snap = proj_a / "data" / "snapshots" / "quant4me-data-snapshot.tar.gz"
    local_snap.parent.mkdir(parents=True, exist_ok=True)
    local_snap.write_bytes(snap_bytes)

    app_a = create_app(project_root=proj_a)
    with TestClient(app_a) as client_a:
        for _ in range(30):
            st = client_a.get("/api/sync/status").json()
            if not st["running"]:
                break
            time.sleep(0.05)
        td = client_a.get("/api/trade-dates").json()
        assert td["latest"] == "2026-11-24"
        assert client_a.get("/api/sync/snapshot/info").json()["local_snapshot_exists"] is True

    # 场景 B：远程快照返回 404 时启动优雅降级为 idle 且无报错 / Case B: Remote snapshot 404 on startup degrades gracefully to idle with no errors
    proj_b = tmp_path / "proj_b"
    (proj_b / "configs").mkdir(parents=True)
    (proj_b / "configs" / "settings.yaml").write_text(
        (
            "storage:\n  data_dir: data\n"
            "sync:\n  auto_load_snapshot_on_startup: true\n"
            "  snapshot_url: https://example.com/missing.tar.gz\n"
        ),
        encoding="utf-8",
    )
    monkeypatch.setattr(
        "quant4me.pipelines.snapshot_service.create_ipv4_client",
        lambda timeout=300.0: httpx.AsyncClient(
            transport=httpx.MockTransport(lambda _r: httpx.Response(404)),
            timeout=timeout,
        ),
    )
    app_b = create_app(project_root=proj_b)
    with TestClient(app_b) as client_b:
        for _ in range(30):
            st = client_b.get("/api/sync/status").json()
            if not st["running"]:
                break
            time.sleep(0.05)
        st = client_b.get("/api/sync/status").json()
        assert st["mode"] == "idle"
        assert st["errors"] == []
        assert client_b.get("/api/health").status_code == 200


def test_env_overrides_provider_priority_and_workflow_yaml_valid(monkeypatch):
    """测试环境变量覆盖数据源优先级与并发数及 GitHub Actions 快照工作流 YAML 合法性 / Test env overrides for provider priority/concurrency and snapshot workflow YAML validity."""
    monkeypatch.setenv("QUANT4ME_PROVIDER_PRIORITY", "sina, tencent, eastmoney")
    monkeypatch.setenv("QUANT4ME_SYNC_CONCURRENCY", "16")
    settings = load_settings(get_project_root())
    assert settings.sync.provider_priority == ["sina", "tencent", "eastmoney"]
    assert settings.sync.concurrency == 16

    wf_path = get_project_root() / ".github" / "workflows" / "snapshot.yml"
    assert wf_path.exists()
    wf = yaml.safe_load(wf_path.read_text(encoding="utf-8"))
    assert wf["permissions"]["contents"] == "write"
    assert "build-snapshot" in wf["jobs"]
