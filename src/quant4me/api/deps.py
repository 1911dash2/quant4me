"""
FastAPI 应用依赖容器与注入函数 / FastAPI application service container and dependency provider.

通过 app.state.container 向各个业务 APIRouter 安全共享仓储与编排服务实例 /
Shares repository and pipeline service instances across APIRouters via app.state.container.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from fastapi import Request

from quant4me.config import AppSettings
from quant4me.evaluator.signal_evaluator import SignalEvaluator
from quant4me.pipelines.commodity_service import CommodityService
from quant4me.pipelines.lab_service import StrategyLabService
from quant4me.pipelines.screen_service import ScreeningService
from quant4me.pipelines.sync_service import DataSyncService
from quant4me.storage.repository import MarketRepository


@dataclass
class AppContainer:
    """Web 服务运行时依赖容器 / Runtime dependency container for the FastAPI application."""

    root: Path
    settings: AppSettings
    repo: MarketRepository
    sync_service: DataSyncService
    screen_service: ScreeningService
    evaluator: SignalEvaluator
    commodity_service: CommodityService
    lab_service: StrategyLabService


def get_container(request: Request) -> AppContainer:
    """从 FastAPI 请求上下文获取应用服务容器 / Retrieve the AppContainer instance from FastAPI request.app.state."""
    return request.app.state.container
