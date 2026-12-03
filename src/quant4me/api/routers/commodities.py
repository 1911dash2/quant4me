"""
大宗商品与化工景气雷达、行情同步、CSV 导入、股商映射与价差配方路由 / Commodity radar, sync, CSV import, stock linkages, and spread recipes routes.
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query

from quant4me.api.deps import AppContainer, get_container
from quant4me.api.schemas import (
    CommodityCsvImportRequest,
    CommodityMappingRequest,
    CommoditySyncRequest,
    SpreadRecipeSaveRequest,
)
from quant4me.core.models import CommodityStockLink, KlinePeriod, SpreadRecipe

router = APIRouter(tags=["commodities"])


@router.get("/api/commodities/overview")
async def commodities_overview(
    category: str | None = None,
    signal: str | None = None,
    search: str | None = None,
    container: AppContainer = Depends(get_container),
) -> dict[str, Any]:
    """获取大宗商品景气雷达总览列表 / Get commodity cycle radar overview."""
    return container.commodity_service.get_overview(
        category=category, signal_tag=signal, search=search
    )


@router.get("/api/commodities/sync/status")
async def commodities_sync_status(
    container: AppContainer = Depends(get_container),
) -> dict[str, Any]:
    """查询大宗商品同步任务状态 / Get commodity sync task status."""
    return container.commodity_service.get_sync_status().model_dump()


@router.post("/api/commodities/sync")
async def commodities_sync_start(
    req: CommoditySyncRequest,
    container: AppContainer = Depends(get_container),
) -> dict[str, Any]:
    """启动大宗商品行情同步任务 / Start commodity data sync task."""
    try:
        st = await container.commodity_service.start_sync_task(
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


@router.post("/api/commodities/import-csv")
async def commodities_import_csv(
    req: CommodityCsvImportRequest,
    container: AppContainer = Depends(get_container),
) -> dict[str, Any]:
    """从 CSV 文本导入大宗商品价格序列 / Import commodity price series from CSV text."""
    try:
        raw_bytes = req.content_text.encode(req.encoding or "utf-8")
        return container.commodity_service.import_csv_bytes(
            raw_bytes=raw_bytes,
            filename=req.filename,
            default_symbol=req.symbol,
            encoding=req.encoding,
        )
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/api/commodities/mappings")
async def list_commodity_mappings(
    commodity_symbol: str | None = None,
    stock_symbol: str | None = None,
    container: AppContainer = Depends(get_container),
) -> dict[str, Any]:
    """查询商品与股票的关联映射列表 / List commodity-to-stock linkage mappings."""
    container.repo.ensure_commodity_baseline()
    links = container.repo.list_commodity_stock_links(
        commodity_symbol=commodity_symbol,
        stock_symbol=stock_symbol,
    )
    return {"mappings": [link.model_dump() for link in links]}


@router.put("/api/commodities/mappings")
async def save_commodity_mapping(
    req: CommodityMappingRequest,
    container: AppContainer = Depends(get_container),
) -> dict[str, Any]:
    """新增或更新商品与股票的关联映射 / Create or update a commodity-to-stock linkage mapping."""
    try:
        saved = container.repo.upsert_commodity_stock_link(
            CommodityStockLink.model_validate(req.model_dump())
        )
        return saved.model_dump()
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.delete("/api/commodities/mappings")
async def remove_commodity_mapping(
    commodity_symbol: str = Query(...),
    stock_symbol: str = Query(...),
    container: AppContainer = Depends(get_container),
) -> dict[str, Any]:
    """删除指定的商品-股票关联映射 / Delete a commodity-to-stock linkage mapping."""
    deleted = container.repo.delete_commodity_stock_link(commodity_symbol, stock_symbol)
    if not deleted:
        raise HTTPException(status_code=404, detail="映射记录不存在")
    return {"deleted": True}


@router.get("/api/commodities/spreads")
async def list_commodity_spreads(
    container: AppContainer = Depends(get_container),
) -> dict[str, Any]:
    """列出所有大宗商品价差组合配方 / List all commodity spread recipes."""
    container.repo.ensure_commodity_baseline()
    return {"recipes": [r.model_dump() for r in container.repo.list_spread_recipes()]}


@router.put("/api/commodities/spreads/{symbol}")
async def save_commodity_spread(
    symbol: str,
    req: SpreadRecipeSaveRequest,
    container: AppContainer = Depends(get_container),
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
        saved = container.repo.upsert_spread_recipe(recipe)
        return saved.model_dump()
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.delete("/api/commodities/spreads/{symbol}")
async def remove_commodity_spread(
    symbol: str,
    container: AppContainer = Depends(get_container),
) -> dict[str, Any]:
    """删除指定的大宗商品价差配方 / Delete a commodity spread recipe by symbol."""
    if not container.repo.delete_spread_recipe(symbol):
        raise HTTPException(status_code=404, detail="价差配方不存在")
    return {"deleted": True}


@router.get("/api/commodities/{symbol}/series")
async def commodity_series(
    symbol: str,
    start_date: str | None = None,
    end_date: str | None = None,
    limit: int = Query(default=1500, ge=20, le=5000),
    period: KlinePeriod = "day",
    container: AppContainer = Depends(get_container),
) -> dict[str, Any]:
    """查询单个商品或价差组合的历史价格序列与分位数 / Query historical price series and percentiles for a commodity or spread."""
    try:
        return container.commodity_service.get_commodity_series(
            symbol=symbol,
            start_date=start_date,
            end_date=end_date,
            limit=limit,
            period=period,
        )
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
