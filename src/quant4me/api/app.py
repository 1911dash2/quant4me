from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any, Literal

from fastapi import FastAPI, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from quant4me.config import (
    get_project_root,
    load_settings,
    resolve_data_dir,
    resolve_snapshot_url,
    should_auto_load_snapshot,
)
from quant4me.core.models import (
    CommodityStockLink,
    KlinePeriod,
    SignalHit,
    SpreadLeg,
    SpreadRecipe,
    UniverseConfig,
)
from quant4me.evaluator.signal_evaluator import SignalEvaluator
from quant4me.pipelines.commodity_service import CommodityService
from quant4me.pipelines.exporter import export_csv, export_tdx_txt
from quant4me.pipelines.screen_service import ScreeningService
from quant4me.pipelines.snapshot_service import export_snapshot_archive
from quant4me.pipelines.sync_service import DataSyncService
from quant4me.providers.base import DataProvider
from quant4me.providers.validator import audit_repository_quality
from quant4me.storage.repository import MarketRepository
from quant4me.strategies.registry import (
    delete_preset,
    list_strategies,
    load_preset,
    load_presets,
    save_preset,
)


class SyncStartRequest(BaseModel):
    mode: Literal["symbols", "sample", "backfill", "progressive"] = "backfill"
    symbols: list[str] = Field(default_factory=list)
    sample_size: int = Field(default=30, ge=1, le=500)
    years: float = Field(default=1.0, gt=0.0, le=10.0)
    start_date: str | None = None
    end_date: str | None = None


class BackfillRequest(BaseModel):
    years: float = Field(default=1.0, gt=0.0, le=10.0)
    start_date: str | None = None
    end_date: str | None = None


class SnapshotImportRequest(BaseModel):
    url: str | None = None


class ScreenRequest(BaseModel):
    strategy_id: str = "volume_surge"
    params: dict[str, Any] = Field(default_factory=dict)
    universe: dict[str, Any] = Field(default_factory=dict)
    target_date: str | None = None
    start_date: str | None = None
    end_date: str | None = None
    symbols: list[str] = Field(default_factory=list)
    limit: int = Field(default=1000, ge=1, le=5000)
    period: KlinePeriod | None = None


class EvaluateRequest(BaseModel):
    strategy_id: str = "volume_surge"
    params: dict[str, Any] = Field(default_factory=dict)
    universe: dict[str, Any] = Field(default_factory=dict)
    start_date: str | None = None
    end_date: str | None = None
    symbols: list[str] = Field(default_factory=list)
    limit: int = Field(default=500, ge=1, le=2000)
    period: KlinePeriod | None = None


class StockSignalsKlineRequest(BaseModel):
    strategy_id: str = "volume_surge"
    params: dict[str, Any] = Field(default_factory=dict)
    universe: dict[str, Any] = Field(default_factory=dict)
    adjust: Literal["none", "qfq"] = "none"
    period: KlinePeriod | None = None
    start_date: str | None = None
    end_date: str | None = None
    center_date: str | None = None
    limit: int = Field(default=2500, ge=20, le=5000)


class PresetSaveRequest(BaseModel):
    strategy_id: str | None = None
    name: str | None = None
    description: str | None = None
    universe: dict[str, Any] | None = None
    params: dict[str, Any] | None = None


class ExportRequest(BaseModel):
    hits: list[SignalHit]


class CommoditySyncRequest(BaseModel):
    mode: Literal["seed", "all", "symbols"] = "all"
    symbols: list[str] = Field(default_factory=list)
    years: float = Field(default=3.0, gt=0.0, le=10.0)
    start_date: str | None = None
    end_date: str | None = None


class CommodityCsvImportRequest(BaseModel):
    filename: str = "import.csv"
    content_text: str
    symbol: str | None = None
    encoding: str | None = None


class CommodityMappingRequest(BaseModel):
    commodity_symbol: str
    stock_symbol: str
    stock_name: str = ""
    role: Literal["product", "raw_material"] = "product"
    direction: Literal["positive", "cost"] = "positive"
    weight: float = Field(default=1.0, ge=0.0, le=1.0)
    note: str = ""


class SpreadRecipeSaveRequest(BaseModel):
    name: str
    category: str = "化工价差"
    unit: str = "元/吨"
    legs: list[SpreadLeg]
    constant_offset: float = 0.0
    max_stale_days: int = Field(default=10, ge=1, le=90)
    description: str = ""


def create_app(
    project_root: Path | None = None,
    provider: DataProvider | None = None,
) -> FastAPI:
    root = project_root or get_project_root()
    settings = load_settings(root)
    data_dir = resolve_data_dir(settings, root)

    repo = MarketRepository(data_dir)
    sync_service = DataSyncService(
        repo=repo,
        concurrency=settings.sync.concurrency,
        chunk_size=settings.sync.chunk_size,
        provider=provider,
        provider_priority=settings.sync.provider_priority,
    )
    screen_service = ScreeningService(repo=repo)
    evaluator = SignalEvaluator(repo=repo)
    commodity_service = CommodityService(repo=repo)

    @asynccontextmanager
    async def _lifespan(_app: FastAPI):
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
    app.add_middleware(
        CORSMiddleware,
        allow_origins=["*"],
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    @app.get("/api/health")
    async def health() -> dict[str, str]:
        return {"status": "ok", "version": "0.1.0"}

    @app.get("/api/storage/summary")
    async def storage_summary() -> dict[str, Any]:
        return repo.get_storage_summary()

    @app.get("/api/storage/quality")
    async def storage_quality() -> dict[str, Any]:
        return audit_repository_quality(repo)

    @app.post("/api/storage/clean")
    async def storage_clean() -> dict[str, Any]:
        cleaned = repo.clean_invalid_and_seed_data(
            purge_seed=True, purge_truncated_max_bars=5
        )
        return {"cleaned": cleaned, "quality": audit_repository_quality(repo)}

    @app.get("/api/trade-dates")
    async def trade_dates(limit: int = Query(default=120, ge=1, le=1000)) -> dict[str, Any]:
        dates = repo.list_trade_dates(limit=limit)
        return {"dates": dates, "latest": dates[0] if dates else None}

    @app.post("/api/sync/seed")
    async def sync_seed(years: int = Query(default=3, ge=1, le=5)) -> dict[str, Any]:
        status = await sync_service.load_seed_data(years=years)
        return status.model_dump()

    @app.post("/api/sync/start")
    async def sync_start(req: SyncStartRequest) -> dict[str, Any]:
        try:
            status = await sync_service.start_background_sync(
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

    @app.post("/api/sync/backfill")
    async def sync_backfill(req: BackfillRequest | None = None) -> dict[str, Any]:
        payload = req or BackfillRequest()
        try:
            status = await sync_service.start_background_sync(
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

    @app.post("/api/sync/stop")
    async def sync_stop() -> dict[str, Any]:
        return sync_service.stop_sync().model_dump()

    @app.get("/api/sync/status")
    async def sync_status() -> dict[str, Any]:
        return sync_service.get_status().model_dump()

    @app.get("/api/sync/snapshot/info")
    async def sync_snapshot_info() -> dict[str, Any]:
        snap_path = repo.default_snapshot_path()
        exists = snap_path.exists()
        size_mb = round(snap_path.stat().st_size / (1024 * 1024), 2) if exists else 0.0
        return {
            "default_url": resolve_snapshot_url(settings),
            "auto_load_on_startup": should_auto_load_snapshot(settings),
            "local_snapshot_exists": exists,
            "local_snapshot_path": str(snap_path),
            "local_snapshot_mb": size_mb,
        }

    @app.post("/api/sync/snapshot/export")
    async def sync_snapshot_export() -> dict[str, Any]:
        try:
            return await asyncio.to_thread(export_snapshot_archive, repo)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.post("/api/sync/snapshot/import")
    async def sync_snapshot_import(req: SnapshotImportRequest | None = None) -> dict[str, Any]:
        payload = req or SnapshotImportRequest()
        req_url = (payload.url or "").strip()
        local_snap = repo.default_snapshot_path()
        try:
            if req_url:
                status = await sync_service.start_snapshot_import(url=req_url)
            elif local_snap.exists():
                status = await sync_service.start_snapshot_import(file_path=local_snap)
            else:
                default_url = resolve_snapshot_url(settings)
                if not default_url:
                    raise HTTPException(status_code=400, detail="请提供快照包下载地址或先放置本地快照文件")
                status = await sync_service.start_snapshot_import(url=default_url)
            return status.model_dump()
        except RuntimeError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.get("/api/strategies")
    async def get_strategies() -> dict[str, Any]:
        return {
            "strategies": list_strategies(),
            "presets": load_presets(repo),
        }

    @app.get("/api/presets/{preset_name}")
    async def get_preset(preset_name: str) -> dict[str, Any]:
        try:
            return load_preset(repo, preset_name)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @app.put("/api/presets/{preset_name}")
    async def put_preset(preset_name: str, req: PresetSaveRequest) -> dict[str, Any]:
        try:
            return save_preset(
                repo,
                preset_name,
                payload=req.model_dump(exclude_none=True),
            )
        except Exception as exc:
            raise HTTPException(status_code=400, detail=f"配置校验失败: {exc}") from exc

    @app.delete("/api/presets/{preset_name}")
    async def remove_preset(preset_name: str) -> dict[str, Any]:
        try:
            delete_preset(repo, preset_name)
            return {"deleted": preset_name, "presets": load_presets(repo)}
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.post("/api/screen")
    async def screen(req: ScreenRequest) -> dict[str, Any]:
        try:
            res = screen_service.run_screen(
                strategy_id=req.strategy_id,
                params_dict=req.params,
                universe_dict=req.universe,
                target_date=req.target_date,
                start_date=req.start_date,
                end_date=req.end_date,
                symbols=req.symbols or None,
                limit=req.limit,
                period=req.period,
            )
            return res.model_dump()
        except Exception as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.post("/api/evaluate")
    async def evaluate(req: EvaluateRequest) -> dict[str, Any]:
        try:
            universe = UniverseConfig.model_validate(req.universe or {})
            res = evaluator.evaluate(
                strategy_id=req.strategy_id,
                params_dict=req.params,
                universe_config=universe,
                start_date=req.start_date,
                end_date=req.end_date,
                symbols=req.symbols or None,
                limit=req.limit,
                period=req.period,
            )
            return res.model_dump()
        except Exception as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.post("/api/export/{fmt}")
    async def export_hits(fmt: Literal["csv", "tdx"], req: ExportRequest) -> Response:
        if fmt == "csv":
            data = export_csv(req.hits)
            return Response(
                content=data,
                media_type="text/csv; charset=utf-8",
                headers={"Content-Disposition": 'attachment; filename="quant4me_hits.csv"'},
            )
        data = export_tdx_txt(req.hits)
        return Response(
            content=data,
            media_type="text/plain; charset=utf-8",
            headers={"Content-Disposition": 'attachment; filename="quant4me_tdx.txt"'},
        )

    @app.get("/api/stocks/{symbol}/kline")
    async def stock_kline(
        symbol: str,
        adjust: Literal["none", "qfq"] = "none",
        period: KlinePeriod = "day",
        limit: int = Query(default=2500, ge=20, le=5000),
        start_date: str | None = None,
        end_date: str | None = None,
        center_date: str | None = None,
    ) -> dict[str, Any]:
        return repo.get_stock_kline(
            symbol=symbol,
            start_date=start_date,
            end_date=end_date,
            center_date=center_date,
            limit=limit,
            adjust=adjust,
            period=period,
        )

    @app.post("/api/stocks/{symbol}/signals-kline")
    async def stock_signals_kline(
        symbol: str, req: StockSignalsKlineRequest
    ) -> dict[str, Any]:
        try:
            return evaluator.inspect_stock_signals_kline(
                symbol=symbol,
                strategy_id=req.strategy_id,
                params_dict=req.params,
                universe_dict=req.universe,
                start_date=req.start_date,
                end_date=req.end_date,
                center_date=req.center_date,
                limit=req.limit,
                adjust=req.adjust,
                period=req.period,
            )
        except Exception as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.get("/api/stocks/{symbol}/commodities")
    async def stock_linked_commodities(
        symbol: str, limit: int = Query(default=90, ge=10, le=500)
    ) -> dict[str, Any]:
        try:
            return commodity_service.get_stock_linked_commodities(symbol, limit=limit)
        except Exception as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.get("/api/commodities/overview")
    async def commodities_overview(
        category: str | None = None,
        signal: str | None = None,
        search: str | None = None,
    ) -> dict[str, Any]:
        return commodity_service.get_overview(
            category=category, signal_tag=signal, search=search
        )

    @app.get("/api/commodities/sync/status")
    async def commodities_sync_status() -> dict[str, Any]:
        return commodity_service.get_sync_status().model_dump()

    @app.post("/api/commodities/sync")
    async def commodities_sync_start(req: CommoditySyncRequest) -> dict[str, Any]:
        try:
            st = await commodity_service.start_sync_task(
                mode=req.mode,
                symbols=req.symbols or None,
                years=req.years,
                start_date=req.start_date,
                end_date=req.end_date,
            )
            return st.model_dump()
        except RuntimeError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.post("/api/commodities/import-csv")
    async def commodities_import_csv(req: CommodityCsvImportRequest) -> dict[str, Any]:
        try:
            raw_bytes = req.content_text.encode(req.encoding or "utf-8")
            return commodity_service.import_csv_bytes(
                raw_bytes=raw_bytes,
                filename=req.filename,
                default_symbol=req.symbol,
                encoding=req.encoding,
            )
        except Exception as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.get("/api/commodities/mappings")
    async def list_commodity_mappings(
        commodity_symbol: str | None = None,
        stock_symbol: str | None = None,
    ) -> dict[str, Any]:
        repo.ensure_commodity_baseline()
        links = repo.list_commodity_stock_links(
            commodity_symbol=commodity_symbol,
            stock_symbol=stock_symbol,
        )
        return {"mappings": [l.model_dump() for l in links]}

    @app.put("/api/commodities/mappings")
    async def save_commodity_mapping(req: CommodityMappingRequest) -> dict[str, Any]:
        try:
            saved = repo.upsert_commodity_stock_link(
                CommodityStockLink.model_validate(req.model_dump())
            )
            return saved.model_dump()
        except Exception as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.delete("/api/commodities/mappings")
    async def remove_commodity_mapping(
        commodity_symbol: str = Query(...),
        stock_symbol: str = Query(...),
    ) -> dict[str, Any]:
        deleted = repo.delete_commodity_stock_link(commodity_symbol, stock_symbol)
        if not deleted:
            raise HTTPException(status_code=404, detail="映射记录不存在")
        return {"deleted": True}

    @app.get("/api/commodities/spreads")
    async def list_commodity_spreads() -> dict[str, Any]:
        repo.ensure_commodity_baseline()
        return {"recipes": [r.model_dump() for r in repo.list_spread_recipes()]}

    @app.put("/api/commodities/spreads/{symbol}")
    async def save_commodity_spread(
        symbol: str, req: SpreadRecipeSaveRequest
    ) -> dict[str, Any]:
        try:
            recipe = SpreadRecipe(
                symbol=symbol,
                name=req.name,
                category=req.category,
                unit=req.unit,
                legs=req.legs,
                constant_offset=req.constant_offset,
                max_stale_days=req.max_stale_days,
                description=req.description,
            )
            saved = repo.upsert_spread_recipe(recipe)
            return saved.model_dump()
        except Exception as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.delete("/api/commodities/spreads/{symbol}")
    async def remove_commodity_spread(symbol: str) -> dict[str, Any]:
        if not repo.delete_spread_recipe(symbol):
            raise HTTPException(status_code=404, detail="价差配方不存在")
        return {"deleted": True}

    @app.get("/api/commodities/{symbol}/series")
    async def commodity_series(
        symbol: str,
        start_date: str | None = None,
        end_date: str | None = None,
        limit: int = Query(default=1500, ge=20, le=5000),
        period: KlinePeriod = "day",
    ) -> dict[str, Any]:
        try:
            return commodity_service.get_commodity_series(
                symbol=symbol,
                start_date=start_date,
                end_date=end_date,
                limit=limit,
                period=period,
            )
        except Exception as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    dist_dir = root / "web" / "dist"
    static_fallback = Path(__file__).resolve().parent / "static"
    if dist_dir.exists() and (dist_dir / "index.html").exists():
        app.mount("/", StaticFiles(directory=str(dist_dir), html=True), name="spa")
    elif static_fallback.exists() and (static_fallback / "index.html").exists():
        app.mount("/", StaticFiles(directory=str(static_fallback), html=True), name="spa")

    return app


app = create_app()
