"""
REST API 请求参数 Pydantic 模型定义 / Pydantic request payload schemas for REST API endpoints.

集中声明同步、选股评估、K 线查询、大宗商品及策略工坊等接口入参模型 /
Centralizes request models for sync, screening, K-line, commodities, and Strategy Lab APIs.
"""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field

from quant4me.core.models import KlinePeriod, SignalHit, SpreadLeg
from quant4me.pipelines.lab_service import SyncTaskItem


class SyncStartRequest(BaseModel):
    """启动行情数据同步请求参数模型 / Request payload for starting a market data sync task."""

    mode: Literal["symbols", "sample", "backfill", "progressive", "repair"] = "backfill"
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
