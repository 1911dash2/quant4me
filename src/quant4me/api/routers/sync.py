"""
系统健康检查、存储质量审计、数据同步与基线快照路由 / Health check, storage quality, data sync, and snapshot routes.
"""

from __future__ import annotations

import asyncio
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query

from quant4me.api.deps import AppContainer, get_container
from quant4me.api.schemas import BackfillRequest, SnapshotImportRequest, SyncStartRequest
from quant4me.config import resolve_snapshot_url, should_auto_load_snapshot
from quant4me.pipelines.snapshot_service import export_snapshot_archive
from quant4me.pipelines.sync_service import effective_eod_date
from quant4me.providers.validator import audit_repository_quality

router = APIRouter(tags=["sync"])


@router.get("/api/health")
async def health() -> dict[str, str]:
    """健康检查接口，返回服务状态与版本号 / Health check endpoint returning service status and version."""
    return {"status": "ok", "version": "0.1.0"}


@router.get("/api/storage/summary")
async def storage_summary(container: AppContainer = Depends(get_container)) -> dict[str, Any]:
    """获取本地行情存储概览统计 / Get local market storage summary statistics."""
    return container.repo.get_storage_summary()


@router.get("/api/storage/quality")
async def storage_quality(container: AppContainer = Depends(get_container)) -> dict[str, Any]:
    """审计本地行情数据质量并返回异常明细 / Audit local repository data quality and return anomalies."""
    return audit_repository_quality(container.repo)


@router.post("/api/storage/clean")
async def storage_clean(container: AppContainer = Depends(get_container)) -> dict[str, Any]:
    """清理演示数据与异常截断数据并返回最新质量报告 / Clean seed and invalid truncated bars and return updated quality audit."""
    cleaned = container.repo.clean_invalid_and_seed_data(
        purge_seed=True,
        purge_truncated_max_bars=5,
        max_eod_date=effective_eod_date(),
    )
    return {"cleaned": cleaned, "quality": audit_repository_quality(container.repo)}


@router.get("/api/trade-dates")
async def trade_dates(
    limit: int = Query(default=120, ge=1, le=1000),
    container: AppContainer = Depends(get_container),
) -> dict[str, Any]:
    """查询本地已有行情的最近交易日列表 / List recent available trade dates in local storage."""
    dates = container.repo.list_trade_dates(limit=limit)
    return {"dates": dates, "latest": dates[0] if dates else None}


@router.post("/api/sync/seed")
async def sync_seed(
    years: int = Query(default=3, ge=1, le=5),
    container: AppContainer = Depends(get_container),
) -> dict[str, Any]:
    """加载内置演示股票与商品行情数据 / Load built-in synthetic seed stock and commodity bars."""
    status = await container.sync_service.load_seed_data(years=years)
    return status.model_dump()


@router.post("/api/sync/start")
async def sync_start(
    req: SyncStartRequest,
    container: AppContainer = Depends(get_container),
) -> dict[str, Any]:
    """启动后台股票行情同步任务 / Start a background stock data sync task."""
    try:
        status = await container.sync_service.start_background_sync(
            mode=req.mode,
            symbols=req.symbols,
            sample_size=req.sample_size,
            years=req.years,
            start_date=req.start_date,
            end_date=req.end_date,
        )
        return status.model_dump()
    except RuntimeError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/api/sync/backfill")
async def sync_backfill(
    req: BackfillRequest | None = None,
    container: AppContainer = Depends(get_container),
) -> dict[str, Any]:
    """触发本地已有股票的差量双向补齐任务 / Start smart incremental backfill for existing local stocks."""
    payload = req or BackfillRequest()
    try:
        status = await container.sync_service.start_background_sync(
            mode="backfill",
            years=payload.years,
            start_date=payload.start_date,
            end_date=payload.end_date,
        )
        return status.model_dump()
    except RuntimeError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/api/sync/stop")
async def sync_stop(container: AppContainer = Depends(get_container)) -> dict[str, Any]:
    """暂停当前正在运行的后台同步任务 / Request graceful stop of the running sync task."""
    return container.sync_service.stop_sync().model_dump()


@router.post("/api/sync/repair")
async def sync_repair(
    years: float = Query(default=3.0, ge=0.5, le=10.0),
    container: AppContainer = Depends(get_container),
) -> dict[str, Any]:
    """校准本地复权断层并后台定向重拉异常及缺口股票 / Calibrate local adj_factor seams and run background targeted repair sync."""
    try:
        status = await container.sync_service.start_background_sync(
            mode="repair",
            years=years,
        )
        return status.model_dump()
    except RuntimeError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/api/sync/status")
async def sync_status(container: AppContainer = Depends(get_container)) -> dict[str, Any]:
    """查询当前行情同步任务进度状态 / Get current stock data sync task status."""
    return container.sync_service.get_status().model_dump()


@router.get("/api/sync/snapshot/info")
async def sync_snapshot_info(container: AppContainer = Depends(get_container)) -> dict[str, Any]:
    """查询本地及远程行情快照配置与文件状态 / Get local and remote snapshot availability and configuration."""
    snap_path = container.repo.default_snapshot_path()
    exists = snap_path.exists()
    size_mb = round(snap_path.stat().st_size / (1024 * 1024), 2) if exists else 0.0
    return {
        "default_url": resolve_snapshot_url(container.settings),
        "auto_load_on_startup": should_auto_load_snapshot(container.settings),
        "local_snapshot_exists": exists,
        "local_snapshot_path": str(snap_path),
        "local_snapshot_mb": size_mb,
    }


@router.post("/api/sync/snapshot/export")
async def sync_snapshot_export(container: AppContainer = Depends(get_container)) -> dict[str, Any]:
    """将本地真实行情数据打包导出为快照归档文件 / Export local clean market data into a snapshot tar.gz archive."""
    try:
        return await asyncio.to_thread(export_snapshot_archive, container.repo)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/api/sync/snapshot/import")
async def sync_snapshot_import(
    req: SnapshotImportRequest | None = None,
    container: AppContainer = Depends(get_container),
) -> dict[str, Any]:
    """从本地或远程 URL 导入行情快照归档包 / Import a market data snapshot archive from local file or remote URL."""
    payload = req or SnapshotImportRequest()
    req_url = (payload.url or "").strip()
    local_snap = container.repo.default_snapshot_path()
    try:
        if req_url:
            status = await container.sync_service.start_snapshot_import(url=req_url)
        elif local_snap.exists():
            status = await container.sync_service.start_snapshot_import(file_path=local_snap)
        else:
            default_url = resolve_snapshot_url(container.settings)
            if not default_url:
                raise HTTPException(status_code=400, detail="请提供快照包下载地址或先放置本地快照文件")
            status = await container.sync_service.start_snapshot_import(url=default_url)
        return status.model_dump()
    except RuntimeError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
