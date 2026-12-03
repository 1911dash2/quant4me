"""
FastAPI Web 应用工厂与服务组装入口 / FastAPI Web application factory and router assembly entrypoint.

负责初始化仓储与编排服务容器、配置生命周期与 CORS、注册五个业务 APIRouter 并挂载静态 SPA 前端 /
Initializes the service container, lifespan hook, CORS middleware, registers the five APIRouters, and mounts static SPA assets.
"""

from __future__ import annotations

from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles

from quant4me.api.deps import AppContainer
from quant4me.api.routers import (
    commodities_router,
    lab_router,
    screening_router,
    stocks_router,
    sync_router,
)
from quant4me.config import (
    get_project_root,
    load_settings,
    resolve_data_dir,
    resolve_lab_dir,
    resolve_snapshot_url,
    should_auto_load_snapshot,
)
from quant4me.evaluator.signal_evaluator import SignalEvaluator
from quant4me.pipelines.commodity_service import CommodityService
from quant4me.pipelines.lab_service import StrategyLabService
from quant4me.pipelines.screen_service import ScreeningService
from quant4me.pipelines.sync_service import DataSyncService
from quant4me.providers.base import DataProvider
from quant4me.storage.repository import MarketRepository
from quant4me.strategies.registry import refresh_strategies


def create_app(
    project_root: Path | None = None,
    provider: DataProvider | None = None,
) -> FastAPI:
    """创建并配置 FastAPI 应用实例、服务容器与全部业务路由 / Create and configure the FastAPI application instance, service container, and routers."""
    root = project_root or get_project_root()
    settings = load_settings(root)
    data_dir = resolve_data_dir(settings, root)
    extra_strat_dir = (
        root / "src" / "quant4me" / "strategies"
        if root != get_project_root()
        else None
    )
    refresh_strategies(
        lab_dir=resolve_lab_dir(settings, root),
        include_lab=bool(settings.lab.enable_in_main),
        extra_builtin_dir=extra_strat_dir,
    )

    repo = MarketRepository(data_dir)
    sync_service = DataSyncService(
        repo=repo,
        concurrency=settings.sync.concurrency,
        chunk_size=settings.sync.chunk_size,
        provider=provider,
        provider_priority=settings.sync.provider_priority,
    )
    container = AppContainer(
        root=root,
        settings=settings,
        repo=repo,
        sync_service=sync_service,
        screen_service=ScreeningService(repo=repo),
        evaluator=SignalEvaluator(repo=repo),
        commodity_service=CommodityService(repo=repo),
        lab_service=StrategyLabService(
            repo=repo,
            sync_service=sync_service,
            settings=settings,
            project_root=root,
            provider=provider,
        ),
    )

    @asynccontextmanager
    async def _lifespan(_app: FastAPI):
        """应用生命周期管理，启动时按需自动加载历史快照 / Application lifespan hook for auto-loading baseline snapshot on startup."""
        if provider is None and should_auto_load_snapshot(settings):
            summary = repo.get_storage_summary()
            if summary["synced_stocks"] == 0:
                local_snap = repo.default_snapshot_path()
                snap_url = resolve_snapshot_url(settings)
                try:
                    if local_snap.exists():
                        await sync_service.start_snapshot_import(
                            file_path=local_snap, auto_startup=True
                        )
                    elif snap_url:
                        await sync_service.start_snapshot_import(
                            url=snap_url, auto_startup=True
                        )
                except Exception:
                    pass
        yield

    app = FastAPI(title="Quant4Mine A-Share Screener API", version="0.1.0", lifespan=_lifespan)
    app.state.container = container
    app.add_middleware(
        CORSMiddleware,
        allow_origins=["*"],
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    app.include_router(sync_router)
    app.include_router(screening_router)
    app.include_router(stocks_router)
    app.include_router(commodities_router)
    app.include_router(lab_router)

    dist_dir = root / "web" / "dist"
    static_dir = Path(__file__).resolve().parent / "static"
    if dist_dir.exists() and (dist_dir / "index.html").exists():
        app.mount("/", StaticFiles(directory=str(dist_dir), html=True), name="spa")
    elif static_dir.exists() and (static_dir / "index.html").exists():
        app.mount("/", StaticFiles(directory=str(static_dir), html=True), name="spa")

    return app


app = create_app()
