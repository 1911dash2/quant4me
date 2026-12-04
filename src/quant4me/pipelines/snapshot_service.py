"""
本地行情快照归档与导入服务 / Local market snapshot archive export and import service.

支持将本地股票与大宗商品行情打包为 tar.gz 快照、安全校验解压导入以及流式下载导入 /
Supports exporting clean stocks/bars and commodities into tar.gz snapshots, safe archive import, and streaming download import.
"""

from __future__ import annotations

import asyncio
import datetime as dt
import io
import json
import os
import tarfile
import tempfile
from collections.abc import Callable
from pathlib import Path
from typing import Any

import polars as pl

from quant4me.providers.http_client import create_ipv4_client
from quant4me.providers.validator import audit_repository_quality
from quant4me.storage.repository import MarketRepository, STOCKS_SCHEMA

SNAPSHOT_FILENAME = "quant4me-data-snapshot.tar.gz"
_ALLOWED_ARCHIVE_FILES = {
    "stocks.parquet",
    "bars.parquet",
    "commodities.parquet",
    "commodity_bars.parquet",
    "manifest.json",
}


def export_snapshot_archive(
    repo: MarketRepository,
    output_path: Path | None = None,
    strict_quality: bool = False,
) -> dict[str, Any]:
    """将本地清洗后的真实股票与可选大宗商品日线数据导出为压缩 tar.gz 快照包 / Export clean real stocks/bars (and optional commodities) into a compressed tar.gz."""
    repo.clean_invalid_and_seed_data(purge_seed=True, purge_truncated_max_bars=0)
    summary = repo.get_storage_summary()
    if summary["synced_stocks"] <= 0 or not repo.bars_path.exists():
        raise ValueError("本地暂无可导出的真实日线数据，请先同步行情")

    if strict_quality:
        quality = audit_repository_quality(repo)
        max_zero_turn = max(50, int(quality["total_stocks"] * 0.05))
        if (
            quality["false_adj_jump_stocks"] > 0
            or quality["ohlc_anomalies"] > 0
            or quality["zero_turnover_stocks"] > max_zero_turn
        ):
            raise ValueError(
                "严格质量门禁未通过，拒绝导出快照："
                f"虚假复权跳变={quality['false_adj_jump_stocks']}只, "
                f"OHLC异常={quality['ohlc_anomalies']}条, "
                f"零换手={quality['zero_turnover_stocks']}只"
            )

    state_map = repo.get_sync_state_map()
    comm_summary = repo.get_commodity_storage_summary()
    has_comm_bars = comm_summary["total_bars"] > 0 and repo.commodity_bars_path.exists()
    comm_state_map = repo.get_commodity_sync_state_map() if has_comm_bars else {}

    created_at = dt.datetime.now().isoformat(timespec="seconds")
    manifest = {
        "schema_version": 2 if has_comm_bars else 1,
        "created_at": created_at,
        "total_meta_stocks": summary["total_meta_stocks"],
        "synced_stocks": summary["synced_stocks"],
        "total_bars": summary["total_bars"],
        "min_date": summary["min_date"],
        "max_date": summary["max_date"],
        "sources": {sym: info.get("source") or "snapshot" for sym, info in state_map.items()},
        "commodity_bars": comm_summary["total_bars"] if has_comm_bars else 0,
        "commodity_sources": {
            sym: info.get("source") or "snapshot" for sym, info in comm_state_map.items()
        },
    }

    target = output_path or repo.default_snapshot_path()
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = target.with_suffix(".tar.gz.tmp")

    with tarfile.open(tmp_path, "w:gz", compresslevel=6) as tar:
        if repo.stocks_path.exists():
            tar.add(repo.stocks_path, arcname="stocks.parquet")
        tar.add(repo.bars_path, arcname="bars.parquet")
        if has_comm_bars:
            if repo.commodities_path.exists():
                tar.add(repo.commodities_path, arcname="commodities.parquet")
            tar.add(repo.commodity_bars_path, arcname="commodity_bars.parquet")

        manifest_bytes = json.dumps(manifest, ensure_ascii=False, indent=2).encode("utf-8")
        info = tarfile.TarInfo(name="manifest.json")
        info.size = len(manifest_bytes)
        tar.addfile(info, io.BytesIO(manifest_bytes))

    os.replace(tmp_path, target)
    size_bytes = target.stat().st_size
    return {
        **summary,
        "commodity_bars": comm_summary["total_bars"] if has_comm_bars else 0,
        "path": str(target),
        "size_bytes": size_bytes,
        "size_mb": round(size_bytes / (1024 * 1024), 2),
        "created_at": created_at,
    }


def import_snapshot_archive(
    repo: MarketRepository,
    archive_path: Path,
) -> dict[str, Any]:
    """安全校验路径并解压导入快照归档文件至本地数据仓库 / Safely extract and import a snapshot archive into the local repository."""
    if not archive_path.exists():
        raise FileNotFoundError(f"快照文件不存在: {archive_path}")

    with tempfile.TemporaryDirectory() as tmp_dir_str:
        tmp_dir = Path(tmp_dir_str)
        extracted_names: set[str] = set()

        with tarfile.open(archive_path, "r:gz") as tar:
            for member in tar.getmembers():
                if not member.isfile():
                    continue
                member_path = Path(member.name)
                if member_path.is_absolute() or ".." in member_path.parts:
                    raise ValueError(f"快照包包含不安全路径: {member.name}")
                base_name = member_path.name
                if base_name not in _ALLOWED_ARCHIVE_FILES:
                    continue
                src_file = tar.extractfile(member)
                if src_file is None:
                    continue
                with src_file:
                    (tmp_dir / base_name).write_bytes(src_file.read())
                extracted_names.add(base_name)

        if "bars.parquet" not in extracted_names:
            raise ValueError("快照包缺少 bars.parquet")

        bars_df = pl.read_parquet(tmp_dir / "bars.parquet")
        stocks_df = (
            pl.read_parquet(tmp_dir / "stocks.parquet")
            if "stocks.parquet" in extracted_names
            else pl.DataFrame(schema=STOCKS_SCHEMA)
        )
        commodities_df = (
            pl.read_parquet(tmp_dir / "commodities.parquet")
            if "commodities.parquet" in extracted_names
            else None
        )
        commodity_bars_df = (
            pl.read_parquet(tmp_dir / "commodity_bars.parquet")
            if "commodity_bars.parquet" in extracted_names
            else None
        )
        manifest: dict[str, Any] = {}
        if "manifest.json" in extracted_names:
            manifest = json.loads((tmp_dir / "manifest.json").read_text(encoding="utf-8"))

    summary = repo.replace_snapshot_data(
        stocks_df=stocks_df,
        bars_df=bars_df,
        source_map=manifest.get("sources"),
        commodities_df=commodities_df,
        commodity_bars_df=commodity_bars_df,
        commodity_source_map=manifest.get("commodity_sources"),
    )
    return {
        **summary,
        "manifest_created_at": manifest.get("created_at"),
    }


async def download_and_import_snapshot(
    repo: MarketRepository,
    url: str,
    on_progress: Callable[[int, int], None] | None = None,
    timeout: float = 300.0,
) -> dict[str, Any]:
    """从指定 URL 流式下载快照 tar.gz 包并导入本地数据仓库 / Stream-download snapshot tar.gz from URL and import into repository."""
    dest = repo.default_snapshot_path()
    dest.parent.mkdir(parents=True, exist_ok=True)
    part = dest.with_suffix(".tar.gz.part")

    try:
        async with create_ipv4_client(timeout=timeout) as client:
            async with client.stream("GET", url) as resp:
                resp.raise_for_status()
                total = int(resp.headers.get("content-length") or 0)
                downloaded = 0
                with part.open("wb") as f:
                    async for chunk in resp.aiter_bytes(chunk_size=262144):
                        f.write(chunk)
                        downloaded += len(chunk)
                        if on_progress is not None:
                            on_progress(downloaded, total)
        os.replace(part, dest)
    except Exception:
        if part.exists():
            part.unlink(missing_ok=True)
        raise

    return await asyncio.to_thread(import_snapshot_archive, repo, dest)
