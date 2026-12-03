"""
个股 K 线查询、策略信号叠加看盘与关联大宗商品路由 / Stock K-line, strategy signal markers, and linked commodities routes.
"""

from __future__ import annotations

from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Query

from quant4me.api.deps import AppContainer, get_container
from quant4me.api.schemas import StockSignalsKlineRequest
from quant4me.core.models import KlinePeriod

router = APIRouter(tags=["stocks"])


@router.get("/api/stocks/{symbol}/kline")
async def stock_kline(
    symbol: str,
    adjust: Literal["none", "qfq"] = "none",
    period: KlinePeriod = "day",
    limit: int = Query(default=2500, ge=20, le=5000),
    start_date: str | None = None,
    end_date: str | None = None,
    center_date: str | None = None,
    container: AppContainer = Depends(get_container),
) -> dict[str, Any]:
    """查询单只股票的多周期与复权 K 线数据 / Query stock K-line bars with period resampling and adjustment."""
    return container.repo.get_stock_kline(
        symbol=symbol,
        start_date=start_date,
        end_date=end_date,
        center_date=center_date,
        limit=limit,
        adjust=adjust,
        period=period,
    )


@router.post("/api/stocks/{symbol}/signals-kline")
async def stock_signals_kline(
    symbol: str,
    req: StockSignalsKlineRequest,
    container: AppContainer = Depends(get_container),
) -> dict[str, Any]:
    """查询个股 K 线及策略历史买卖信号标记与收益明细 / Query stock K-line along with strategy signal markers and forward returns."""
    try:
        return container.evaluator.inspect_stock_signals_kline(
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


@router.get("/api/stocks/{symbol}/commodities")
async def stock_linked_commodities(
    symbol: str,
    limit: int = Query(default=90, ge=10, le=500),
    container: AppContainer = Depends(get_container),
) -> dict[str, Any]:
    """查询个股关联的大宗商品景气度与价格序列 / Query commodities linked to the given stock symbol."""
    try:
        return container.commodity_service.get_stock_linked_commodities(symbol, limit=limit)
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
