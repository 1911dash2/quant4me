"""
AI 策略实验室（自然语言生成、数据检查与按需补齐、双轨回测及晋升管理）路由 / Strategy Lab routes for NLP generation, data checks, on-demand sync, dual backtesting, and promotion.
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException

from quant4me.api.deps import AppContainer, get_container
from quant4me.api.schemas import (
    LabBacktestRequest,
    LabCheckDataRequest,
    LabConfigUpdateRequest,
    LabGenerateRequest,
    LabSaveStrategyRequest,
    LabSyncStartRequest,
)
from quant4me.core.models import UniverseConfig
from quant4me.strategy_lab.dsl import StrategyDSL

router = APIRouter(tags=["lab"])


@router.get("/api/lab/providers")
async def lab_providers(container: AppContainer = Depends(get_container)) -> dict[str, Any]:
    """获取策略实验室可用的大模型与规则适配器列表 / List available LLM and rule providers for Strategy Lab."""
    return {
        "providers": container.lab_service.list_providers(),
        "config": container.lab_service.get_config(),
    }


@router.get("/api/lab/config")
async def lab_get_config(container: AppContainer = Depends(get_container)) -> dict[str, Any]:
    """获取策略实验室配置信息 / Get Strategy Lab configuration."""
    return container.lab_service.get_config()


@router.put("/api/lab/config")
async def lab_update_config(
    req: LabConfigUpdateRequest,
    container: AppContainer = Depends(get_container),
) -> dict[str, Any]:
    """更新策略实验室配置（如是否接入主看板） / Update Strategy Lab configuration (e.g., enable_in_main)."""
    return container.lab_service.update_config(req.enable_in_main)


@router.post("/api/lab/generate")
async def lab_generate(
    req: LabGenerateRequest,
    container: AppContainer = Depends(get_container),
) -> dict[str, Any]:
    """根据自然语言需求生成策略 DSL 与代码预览 / Generate strategy DSL and Python code preview from natural language prompt."""
    try:
        univ = UniverseConfig.model_validate(req.universe) if req.universe else None
        return await container.lab_service.generate(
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


@router.post("/api/lab/check-data")
async def lab_check_data(
    req: LabCheckDataRequest,
    container: AppContainer = Depends(get_container),
) -> dict[str, Any]:
    """检查策略回测所需的本地数据覆盖度 / Check local data coverage required for Strategy Lab backtest."""
    try:
        dsl = StrategyDSL.model_validate(req.dsl) if req.dsl else None
        univ = UniverseConfig.model_validate(req.universe) if req.universe else None
        return container.lab_service.check_data(
            dsl=dsl,
            universe=univ,
            symbols=req.symbols or None,
            start_date=req.start_date,
            end_date=req.end_date,
            benchmark_symbol=req.benchmark_symbol,
        ).model_dump()
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/api/lab/sync/start")
async def lab_sync_start(
    req: LabSyncStartRequest,
    container: AppContainer = Depends(get_container),
) -> dict[str, Any]:
    """启动策略实验室按需数据补齐任务 / Start on-demand data sync tasks in Strategy Lab."""
    try:
        st = await container.lab_service.start_sync(req.tasks)
        return st.model_dump()
    except RuntimeError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/api/lab/sync/stop")
async def lab_sync_stop(container: AppContainer = Depends(get_container)) -> dict[str, Any]:
    """取消策略实验室按需数据同步任务 / Cancel running on-demand sync in Strategy Lab."""
    return container.lab_service.stop_sync().model_dump()


@router.get("/api/lab/sync/status")
async def lab_sync_status(container: AppContainer = Depends(get_container)) -> dict[str, Any]:
    """查询策略实验室按需同步任务状态 / Get Strategy Lab on-demand sync status."""
    return container.lab_service.get_sync_status().model_dump()


@router.post("/api/lab/backtest")
async def lab_backtest(
    req: LabBacktestRequest,
    container: AppContainer = Depends(get_container),
) -> dict[str, Any]:
    """在策略实验室中执行信号评估与组合净值双轨回测 / Run dual signal evaluation and portfolio backtest in Strategy Lab."""
    try:
        return container.lab_service.run_backtest(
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


@router.get("/api/lab/strategies")
async def lab_list_strategies(container: AppContainer = Depends(get_container)) -> dict[str, Any]:
    """列出策略实验室已保存的草稿策略 / List saved draft strategies in Strategy Lab."""
    return {"strategies": container.lab_service.list_saved()}


@router.get("/api/lab/strategies/{strategy_id}")
async def lab_get_strategy(
    strategy_id: str,
    container: AppContainer = Depends(get_container),
) -> dict[str, Any]:
    """读取指定实验室草稿策略详情 / Get a saved Strategy Lab draft by ID."""
    try:
        return container.lab_service.get_saved(strategy_id)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.put("/api/lab/strategies/{strategy_id}")
async def lab_save_strategy(
    strategy_id: str,
    req: LabSaveStrategyRequest,
    container: AppContainer = Depends(get_container),
) -> dict[str, Any]:
    """保存或更新实验室草稿策略 / Save or update a Strategy Lab draft."""
    try:
        return container.lab_service.save_strategy(
            strategy_id=strategy_id,
            dsl_dict=req.dsl,
            display_name=req.display_name,
            description=req.description,
            param_overrides=req.param_overrides,
        )
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.delete("/api/lab/strategies/{strategy_id}")
async def lab_delete_strategy(
    strategy_id: str,
    container: AppContainer = Depends(get_container),
) -> dict[str, Any]:
    """删除指定的实验室草稿策略 / Delete a Strategy Lab draft by ID."""
    try:
        return container.lab_service.delete_strategy(strategy_id)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/api/lab/strategies/{strategy_id}/promote")
async def lab_promote_strategy(
    strategy_id: str,
    container: AppContainer = Depends(get_container),
) -> dict[str, Any]:
    """将实验室草稿策略晋升为正式内置策略 / Promote a Strategy Lab draft to a built-in strategy."""
    try:
        return container.lab_service.promote_strategy(strategy_id)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
