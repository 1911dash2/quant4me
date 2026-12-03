"""
FastAPI Web 应用工厂与 REST API 路由定义 / FastAPI Web application factory and REST API route definitions.

提供行情存储与质量检查、数据同步与快照、选股扫描与回测评估、个股 K 线、大宗商品雷达及策略实验室接口，并挂载前端静态资源 /
Provides endpoints for storage/quality, data sync/snapshots, screening/evaluation, stock K-lines, commodity radar, Strategy Lab, and serves static SPA assets.
"""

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
    resolve_lab_dir,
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
from quant4me.pipelines.lab_service import StrategyLabService, SyncTaskItem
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
    refresh_strategies,
    save_preset,
)


class SyncStartRequest(BaseModel):
    """启动行情数据同步请求参数模型 / Request payload for starting a market data sync task."""

    mode: Literal["symbols", "sample", "backfill", "progressive"] = "backfill"
    symbols: list[str] = Field(default_factory=list)
    sample_size: int = Field(default=30, ge=1, le=500)
    years: float = Field(default=1.0, gt=0.0, le=10.0)
    start_date: str | None = None
    end_date: str | None = None


class BackfillRequest(BaseModel):
    """差量补齐同步请求参数模型 / Request payload for smart incremental backfill sync."""

    years: float = Field(default=1.0, gt=0.0, le=10.0)
    start_date: str | None = None
    end_date: str | None = None


class SnapshotImportRequest(BaseModel):
    """导入行情快照归档请求参数模型 / Request payload for importing a market data snapshot archive."""

    url: str | None = None


class ScreenRequest(BaseModel):
    """策略选股扫描请求参数模型 / Request payload for running a stock screening scan."""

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
    """策略信号胜率与未来收益评估请求参数模型 / Request payload for evaluating strategy signal forward returns."""

    strategy_id: str = "volume_surge"
    params: dict[str, Any] = Field(default_factory=dict)
    universe: dict[str, Any] = Field(default_factory=dict)
    start_date: str | None = None
    end_date: str | None = None
    symbols: list[str] = Field(default_factory=list)
    limit: int = Field(default=500, ge=1, le=2000)
    period: KlinePeriod | None = None


class StockSignalsKlineRequest(BaseModel):
    """个股 K 线叠加策略信号标记请求参数模型 / Request payload for inspecting stock K-line with strategy signal markers."""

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
    """保存策略调参预设请求参数模型 / Request payload for saving a strategy parameter preset."""

    strategy_id: str | None = None
    name: str | None = None
    description: str | None = None
    universe: dict[str, Any] | None = None
    params: dict[str, Any] | None = None


class ExportRequest(BaseModel):
    """导出选股命中结果请求参数模型 / Request payload for exporting screening signal hits."""

    hits: list[SignalHit]


class CommoditySyncRequest(BaseModel):
    """大宗商品行情同步请求参数模型 / Request payload for syncing commodity bar series."""

    mode: Literal["seed", "all", "symbols"] = "all"
    symbols: list[str] = Field(default_factory=list)
    years: float = Field(default=3.0, gt=0.0, le=10.0)
    start_date: str | None = None
    end_date: str | None = None


class CommodityCsvImportRequest(BaseModel):
    """大宗商品 CSV 文本导入请求参数模型 / Request payload for importing commodity bars from CSV text."""

    filename: str = "import.csv"
    content_text: str
    symbol: str | None = None
    encoding: str | None = None


class CommodityMappingRequest(BaseModel):
    """商品-股票联动映射保存请求参数模型 / Request payload for saving a commodity-to-stock linkage mapping."""

    commodity_symbol: str
    stock_symbol: str
    stock_name: str = ""
    role: Literal["product", "raw_material"] = "product"
    direction: Literal["positive", "cost"] = "positive"
    weight: float = Field(default=1.0, ge=0.0, le=1.0)
    note: str = ""


class SpreadRecipeSaveRequest(BaseModel):
    """商品价差配方保存请求参数模型 / Request payload for saving a commodity spread recipe."""

    name: str
    category: str = "化工价差"
    unit: str = "元/吨"
    legs: list[SpreadLeg]
    constant_offset: float = 0.0
    max_stale_days: int = Field(default=10, ge=1, le=90)
    description: str = ""


class LabGenerateRequest(BaseModel):
    """策略实验室自然语言生成策略请求参数模型 / Request payload for generating a strategy from natural language in Lab."""

    prompt: str
    provider_id: str = "rule_local"
    ignore_unsupported: bool = False
    universe: dict[str, Any] | None = None
    symbols: list[str] = Field(default_factory=list)
    start_date: str | None = None
    end_date: str | None = None
    benchmark_symbol: str = "000300.SH"


class LabCheckDataRequest(BaseModel):
    """策略实验室数据完备性检查请求参数模型 / Request payload for checking data sufficiency in Strategy Lab."""

    dsl: dict[str, Any] | None = None
    universe: dict[str, Any] | None = None
    symbols: list[str] = Field(default_factory=list)
    start_date: str | None = None
    end_date: str | None = None
    benchmark_symbol: str = "000300.SH"


class LabSyncStartRequest(BaseModel):
    """策略实验室按需数据同步启动请求参数模型 / Request payload for starting on-demand data sync in Strategy Lab."""

    tasks: list[SyncTaskItem] = Field(default_factory=list)


class LabBacktestRequest(BaseModel):
    """策略实验室双轨回测请求参数模型 / Request payload for running dual backtest in Strategy Lab."""

    dsl: dict[str, Any]
    param_overrides: dict[str, Any] = Field(default_factory=dict)
    universe: dict[str, Any] | None = None
    symbols: list[str] = Field(default_factory=list)
    start_date: str | None = None
    end_date: str | None = None
    backtest_config: dict[str, Any] = Field(default_factory=dict)


class LabSaveStrategyRequest(BaseModel):
    """策略实验室保存草稿策略请求参数模型 / Request payload for saving a draft strategy in Strategy Lab."""

    dsl: dict[str, Any]
    display_name: str | None = None
    description: str | None = None
    param_overrides: dict[str, Any] = Field(default_factory=dict)


class LabConfigUpdateRequest(BaseModel):
    """策略实验室配置更新请求参数模型 / Request payload for updating Strategy Lab configuration."""

    enable_in_main: bool


def create_app(
    project_root: Path | None = None,
    provider: DataProvider | None = None,
) -> FastAPI:
    """创建并配置 FastAPI 应用实例与全部路由 / Create and configure the FastAPI application instance and all routes."""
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
    screen_service = ScreeningService(repo=repo)
    evaluator = SignalEvaluator(repo=repo)
    commodity_service = CommodityService(repo=repo)
    lab_service = StrategyLabService(
        repo=repo,
        sync_service=sync_service,
        settings=settings,
        project_root=root,
        provider=provider,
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
    app.add_middleware(
        CORSMiddleware,
        allow_origins=["*"],
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    @app.get("/api/health")
    async def health() -> dict[str, str]:
        """健康检查接口，返回服务状态与版本号 / Health check endpoint returning service status and version."""
        return {"status": "ok", "version": "0.1.0"}

    @app.get("/api/storage/summary")
    async def storage_summary() -> dict[str, Any]:
        """获取本地行情存储概览统计 / Get local market storage summary statistics."""
        return repo.get_storage_summary()

    @app.get("/api/storage/quality")
    async def storage_quality() -> dict[str, Any]:
        """审计本地行情数据质量并返回异常明细 / Audit local repository data quality and return anomalies."""
        return audit_repository_quality(repo)

    @app.post("/api/storage/clean")
    async def storage_clean() -> dict[str, Any]:
        """清理演示数据与异常截断数据并返回最新质量报告 / Clean seed and invalid truncated bars and return updated quality audit."""
        cleaned = repo.clean_invalid_and_seed_data(
            purge_seed=True, purge_truncated_max_bars=5
        )
        return {"cleaned": cleaned, "quality": audit_repository_quality(repo)}

    @app.get("/api/trade-dates")
    async def trade_dates(limit: int = Query(default=120, ge=1, le=1000)) -> dict[str, Any]:
        """查询本地已有行情的最近交易日列表 / List recent available trade dates in local storage."""
        dates = repo.list_trade_dates(limit=limit)
        return {"dates": dates, "latest": dates[0] if dates else None}

    @app.post("/api/sync/seed")
    async def sync_seed(years: int = Query(default=3, ge=1, le=5)) -> dict[str, Any]:
        """加载内置演示股票与商品行情数据 / Load built-in synthetic seed stock and commodity bars."""
        status = await sync_service.load_seed_data(years=years)
        return status.model_dump()

    @app.post("/api/sync/start")
    async def sync_start(req: SyncStartRequest) -> dict[str, Any]:
        """启动后台股票行情同步任务 / Start a background stock data sync task."""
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
        """触发本地已有股票的差量双向补齐任务 / Start smart incremental backfill for existing local stocks."""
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
        """暂停当前正在运行的后台同步任务 / Request graceful stop of the running sync task."""
        return sync_service.stop_sync().model_dump()

    @app.get("/api/sync/status")
    async def sync_status() -> dict[str, Any]:
        """查询当前行情同步任务进度状态 / Get current stock data sync task status."""
        return sync_service.get_status().model_dump()

    @app.get("/api/sync/snapshot/info")
    async def sync_snapshot_info() -> dict[str, Any]:
        """查询本地及远程行情快照配置与文件状态 / Get local and remote snapshot availability and configuration."""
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
        """将本地真实行情数据打包导出为快照归档文件 / Export local clean market data into a snapshot tar.gz archive."""
        try:
            return await asyncio.to_thread(export_snapshot_archive, repo)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.post("/api/sync/snapshot/import")
    async def sync_snapshot_import(req: SnapshotImportRequest | None = None) -> dict[str, Any]:
        """从本地或远程 URL 导入行情快照归档包 / Import a market data snapshot archive from local file or remote URL."""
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
        """获取所有已注册策略元信息与已保存的参数预设 / List all registered strategies and saved parameter presets."""
        return {
            "strategies": list_strategies(),
            "presets": load_presets(repo),
        }

    @app.get("/api/presets/{preset_name}")
    async def get_preset(preset_name: str) -> dict[str, Any]:
        """读取指定名称的策略参数预设详情 / Load a saved strategy parameter preset by name."""
        try:
            return load_preset(repo, preset_name)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @app.put("/api/presets/{preset_name}")
    async def put_preset(preset_name: str, req: PresetSaveRequest) -> dict[str, Any]:
        """创建或更新指定名称的策略参数预设 / Create or update a strategy parameter preset."""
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
        """删除指定名称的用户策略参数预设 / Delete a user-defined strategy parameter preset."""
        try:
            delete_preset(repo, preset_name)
            return {"deleted": preset_name, "presets": load_presets(repo)}
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.post("/api/screen")
    async def screen(req: ScreenRequest) -> dict[str, Any]:
        """执行选股策略扫描并返回命中列表 / Run stock screening scan for the requested strategy and return hits."""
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
        """评估策略历史信号的未来收益与胜率统计 / Evaluate historical strategy signals for forward returns and win rate."""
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
        """导出选股命中结果为 CSV 或通达信 TXT 文件 / Export screening hits as CSV or Tongdaxin TXT file."""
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
        """查询单只股票的多周期与复权 K 线数据 / Query stock K-line bars with period resampling and adjustment."""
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
        """查询个股 K 线及策略历史买卖信号标记与收益明细 / Query stock K-line along with strategy signal markers and forward returns."""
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
        """查询个股关联的大宗商品景气度与价格序列 / Query commodities linked to the given stock symbol."""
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
        """获取大宗商品景气雷达总览列表 / Get commodity cycle radar overview."""
        return commodity_service.get_overview(
            category=category, signal_tag=signal, search=search
        )

    @app.get("/api/commodities/sync/status")
    async def commodities_sync_status() -> dict[str, Any]:
        """查询大宗商品同步任务状态 / Get commodity sync task status."""
        return commodity_service.get_sync_status().model_dump()

    @app.post("/api/commodities/sync")
    async def commodities_sync_start(req: CommoditySyncRequest) -> dict[str, Any]:
        """启动大宗商品行情同步任务 / Start commodity data sync task."""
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
        """从 CSV 文本导入大宗商品价格序列 / Import commodity price series from CSV text."""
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
        """查询商品与股票的关联映射列表 / List commodity-to-stock linkage mappings."""
        repo.ensure_commodity_baseline()
        links = repo.list_commodity_stock_links(
            commodity_symbol=commodity_symbol,
            stock_symbol=stock_symbol,
        )
        return {"mappings": [l.model_dump() for l in links]}

    @app.put("/api/commodities/mappings")
    async def save_commodity_mapping(req: CommodityMappingRequest) -> dict[str, Any]:
        """新增或更新商品与股票的关联映射 / Create or update a commodity-to-stock linkage mapping."""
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
        """删除指定的商品-股票关联映射 / Delete a commodity-to-stock linkage mapping."""
        deleted = repo.delete_commodity_stock_link(commodity_symbol, stock_symbol)
        if not deleted:
            raise HTTPException(status_code=404, detail="映射记录不存在")
        return {"deleted": True}

    @app.get("/api/commodities/spreads")
    async def list_commodity_spreads() -> dict[str, Any]:
        """列出所有大宗商品价差组合配方 / List all commodity spread recipes."""
        repo.ensure_commodity_baseline()
        return {"recipes": [r.model_dump() for r in repo.list_spread_recipes()]}

    @app.put("/api/commodities/spreads/{symbol}")
    async def save_commodity_spread(
        symbol: str, req: SpreadRecipeSaveRequest
    ) -> dict[str, Any]:
        """保存或更新大宗商品价差组合配方 / Save or update a commodity spread recipe."""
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
        """删除指定的大宗商品价差配方 / Delete a commodity spread recipe by symbol."""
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
        """查询单个商品或价差组合的历史价格序列与分位数 / Query historical price series and percentiles for a commodity or spread."""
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

    # ------------------------------------------------------------------
    # 策略实验室端点 / Strategy Lab endpoints
    # ------------------------------------------------------------------

    @app.get("/api/lab/providers")
    async def lab_providers() -> dict[str, Any]:
        """获取策略实验室可用的大模型与规则适配器列表 / List available LLM and rule providers for Strategy Lab."""
        return {
            "providers": lab_service.list_providers(),
            "config": lab_service.get_config(),
        }

    @app.get("/api/lab/config")
    async def lab_get_config() -> dict[str, Any]:
        """获取策略实验室配置信息 / Get Strategy Lab configuration."""
        return lab_service.get_config()

    @app.put("/api/lab/config")
    async def lab_update_config(req: LabConfigUpdateRequest) -> dict[str, Any]:
        """更新策略实验室配置（如是否接入主看板） / Update Strategy Lab configuration (e.g., enable_in_main)."""
        return lab_service.update_config(req.enable_in_main)

    @app.post("/api/lab/generate")
    async def lab_generate(req: LabGenerateRequest) -> dict[str, Any]:
        """根据自然语言需求生成策略 DSL 与代码预览 / Generate strategy DSL and Python code preview from natural language prompt."""
        try:
            univ = UniverseConfig.model_validate(req.universe) if req.universe else None
            return await lab_service.generate(
                prompt=req.prompt,
                provider_id=req.provider_id,
                ignore_unsupported=req.ignore_unsupported,
                universe=univ,
                symbols=req.symbols or None,
                start_date=req.start_date,
                end_date=req.end_date,
                benchmark_symbol=req.benchmark_symbol,
            )
        except Exception as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.post("/api/lab/check-data")
    async def lab_check_data(req: LabCheckDataRequest) -> dict[str, Any]:
        """检查策略回测所需的本地数据覆盖度 / Check local data coverage required for Strategy Lab backtest."""
        try:
            from quant4me.strategy_lab.dsl import StrategyDSL

            dsl = StrategyDSL.model_validate(req.dsl) if req.dsl else None
            univ = UniverseConfig.model_validate(req.universe) if req.universe else None
            return lab_service.check_data(
                dsl=dsl,
                universe=univ,
                symbols=req.symbols or None,
                start_date=req.start_date,
                end_date=req.end_date,
                benchmark_symbol=req.benchmark_symbol,
            ).model_dump()
        except Exception as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.post("/api/lab/sync/start")
    async def lab_sync_start(req: LabSyncStartRequest) -> dict[str, Any]:
        """启动策略实验室按需数据补齐任务 / Start on-demand data sync tasks in Strategy Lab."""
        try:
            st = await lab_service.start_sync(req.tasks)
            return st.model_dump()
        except RuntimeError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        except Exception as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.post("/api/lab/sync/stop")
    async def lab_sync_stop() -> dict[str, Any]:
        """取消策略实验室按需数据同步任务 / Cancel running on-demand sync in Strategy Lab."""
        return lab_service.stop_sync().model_dump()

    @app.get("/api/lab/sync/status")
    async def lab_sync_status() -> dict[str, Any]:
        """查询策略实验室按需同步任务状态 / Get Strategy Lab on-demand sync status."""
        return lab_service.get_sync_status().model_dump()

    @app.post("/api/lab/backtest")
    async def lab_backtest(req: LabBacktestRequest) -> dict[str, Any]:
        """在策略实验室中执行信号评估与组合净值双轨回测 / Run dual signal evaluation and portfolio backtest in Strategy Lab."""
        try:
            return lab_service.run_backtest(
                dsl_dict=req.dsl,
                param_overrides=req.param_overrides,
                universe_dict=req.universe,
                symbols=req.symbols or None,
                start_date=req.start_date,
                end_date=req.end_date,
                backtest_config_dict=req.backtest_config,
            )
        except Exception as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.get("/api/lab/strategies")
    async def lab_list_strategies() -> dict[str, Any]:
        """列出策略实验室已保存的草稿策略 / List saved draft strategies in Strategy Lab."""
        return {"strategies": lab_service.list_saved()}

    @app.get("/api/lab/strategies/{strategy_id}")
    async def lab_get_strategy(strategy_id: str) -> dict[str, Any]:
        """读取指定实验室草稿策略详情 / Get a saved Strategy Lab draft by ID."""
        try:
            return lab_service.get_saved(strategy_id)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.put("/api/lab/strategies/{strategy_id}")
    async def lab_save_strategy(strategy_id: str, req: LabSaveStrategyRequest) -> dict[str, Any]:
        """保存或更新实验室草稿策略 / Save or update a Strategy Lab draft."""
        try:
            return lab_service.save_strategy(
                strategy_id=strategy_id,
                dsl_dict=req.dsl,
                display_name=req.display_name,
                description=req.description,
                param_overrides=req.param_overrides,
            )
        except Exception as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.delete("/api/lab/strategies/{strategy_id}")
    async def lab_delete_strategy(strategy_id: str) -> dict[str, Any]:
        """删除指定的实验室草稿策略 / Delete a Strategy Lab draft by ID."""
        try:
            return lab_service.delete_strategy(strategy_id)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.post("/api/lab/strategies/{strategy_id}/promote")
    async def lab_promote_strategy(strategy_id: str) -> dict[str, Any]:
        """将实验室草稿策略晋升为正式内置策略 / Promote a Strategy Lab draft to a built-in strategy."""
        try:
            return lab_service.promote_strategy(strategy_id)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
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
