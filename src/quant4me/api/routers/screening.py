"""
选股策略列表、调参预设管理、选股扫描、历史评估与导出路由 / Strategy registry, preset CRUD, screening, signal evaluation, and export routes.
"""

from __future__ import annotations

from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import Response

from quant4me.api.deps import AppContainer, get_container
from quant4me.api.schemas import (
    EvaluateRequest,
    ExportRequest,
    PresetSaveRequest,
    ScreenRequest,
)
from quant4me.core.models import UniverseConfig
from quant4me.pipelines.exporter import export_csv, export_tdx_txt
from quant4me.strategies.registry import (
    delete_preset,
    list_strategies,
    load_preset,
    load_presets,
    save_preset,
)

router = APIRouter(tags=["screening"])


@router.get("/api/strategies")
async def get_strategies(container: AppContainer = Depends(get_container)) -> dict[str, Any]:
    """获取所有已注册策略元信息与已保存的参数预设 / List all registered strategies and saved parameter presets."""
    return {
        "strategies": list_strategies(),
        "presets": load_presets(container.repo),
    }


@router.get("/api/presets/{preset_name}")
async def get_preset(
    preset_name: str,
    container: AppContainer = Depends(get_container),
) -> dict[str, Any]:
    """读取指定名称的策略参数预设详情 / Load a saved strategy parameter preset by name."""
    try:
        return load_preset(container.repo, preset_name)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.put("/api/presets/{preset_name}")
async def put_preset(
    preset_name: str,
    req: PresetSaveRequest,
    container: AppContainer = Depends(get_container),
) -> dict[str, Any]:
    """创建或更新指定名称的策略参数预设 / Create or update a strategy parameter preset."""
    try:
        return save_preset(
            container.repo,
            preset_name,
            payload=req.model_dump(exclude_none=True),
        )
    except Exception as exc:
        raise HTTPException(status_code=400, detail=f"配置校验失败: {exc}") from exc


@router.delete("/api/presets/{preset_name}")
async def remove_preset(
    preset_name: str,
    container: AppContainer = Depends(get_container),
) -> dict[str, Any]:
    """删除指定名称的用户策略参数预设 / Delete a user-defined strategy parameter preset."""
    try:
        delete_preset(container.repo, preset_name)
        return {"deleted": preset_name, "presets": load_presets(container.repo)}
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/api/screen")
async def screen(
    req: ScreenRequest,
    container: AppContainer = Depends(get_container),
) -> dict[str, Any]:
    """执行选股策略扫描并返回命中列表 / Run stock screening scan for the requested strategy and return hits."""
    try:
        res = container.screen_service.run_screen(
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


@router.post("/api/evaluate")
async def evaluate(
    req: EvaluateRequest,
    container: AppContainer = Depends(get_container),
) -> dict[str, Any]:
    """评估策略历史信号的未来收益与胜率统计 / Evaluate historical strategy signals for forward returns and win rate."""
    try:
        universe = UniverseConfig.model_validate(req.universe or {})
        res = container.evaluator.evaluate(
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


@router.post("/api/export/{fmt}")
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
