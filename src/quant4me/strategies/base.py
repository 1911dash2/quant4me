"""选股策略抽象基类与信号输出规范化模块 / Abstract base class for strategies and signal DataFrame normalization."""

from __future__ import annotations

import inspect
from abc import ABC, abstractmethod
from typing import Any, ClassVar

import polars as pl
from pydantic import BaseModel

from quant4me.core.models import StrategyContext, UniverseConfig


def normalize_strategy_signals_df(df: pl.DataFrame) -> pl.DataFrame:
    """补全可选的量能维度信号列，确保非量能强依赖策略输出格式一致 / Ensure optional volume-centric signal columns exist so non-volume strategies stay compatible."""
    if df.is_empty():
        return df
    exprs: list[pl.Expr] = []
    if "anchor_date" not in df.columns:
        exprs.append(pl.col("trade_date").alias("anchor_date"))
    if "offset_days" not in df.columns:
        exprs.append(pl.lit(0).cast(pl.Int32).alias("offset_days"))
    if "matched_rule" not in df.columns:
        exprs.append(pl.lit("").cast(pl.Utf8).alias("matched_rule"))
    if "anchor_volume" not in df.columns:
        exprs.append(pl.lit(0.0).cast(pl.Float64).alias("anchor_volume"))
    if "trigger_volume" not in df.columns:
        col_expr = (
            pl.col("volume").cast(pl.Float64)
            if "volume" in df.columns
            else pl.lit(0.0).cast(pl.Float64)
        )
        exprs.append(col_expr.alias("trigger_volume"))
    if "volume_ratio" not in df.columns:
        exprs.append(pl.lit(0.0).cast(pl.Float64).alias("volume_ratio"))
    if "score" not in df.columns:
        exprs.append(pl.lit(0.0).cast(pl.Float64).alias("score"))
    return df.with_columns(exprs) if exprs else df


class BaseStrategy(ABC):
    """可组合向量化 A 股选股策略插件基类 / Base plugin class for composable vectorized A-share strategies.

    Attributes:
        strategy_id: 策略唯一标识符 / Unique strategy identifier.
        display_name: 策略前端展示名称 / Human-readable strategy display name.
        description: 策略逻辑说明 / Strategy description.
        ParamModel: Pydantic 参数校验模型类 / Pydantic parameter schema class.
    """

    strategy_id: ClassVar[str]
    display_name: ClassVar[str]
    description: ClassVar[str]
    ParamModel: ClassVar[type[BaseModel]]

    @classmethod
    def default_params(cls) -> dict[str, Any]:
        """返回策略默认参数字典 / Return default strategy parameters as a dict."""
        return cls.ParamModel().model_dump()

    @classmethod
    def param_schema(cls) -> dict[str, Any]:
        """返回策略参数的 JSON Schema / Return JSON Schema of the strategy parameters."""
        return cls.ParamModel.model_json_schema()

    def run_scan(
        self,
        bars_df: pl.DataFrame,
        stocks_df: pl.DataFrame,
        params: BaseModel,
        universe: UniverseConfig,
        context: StrategyContext | None = None,
    ) -> pl.DataFrame:
        """调用 scan_signals_df（若支持则传入 context）并规范化输出列 / Invoke scan_signals_df (passing context if accepted) and normalize output columns."""
        sig = inspect.signature(self.scan_signals_df)
        if "context" in sig.parameters:
            df = self.scan_signals_df(
                bars_df=bars_df,
                stocks_df=stocks_df,
                params=params,
                universe=universe,
                context=context,  # type: ignore[call-arg]
            )
        else:
            df = self.scan_signals_df(
                bars_df=bars_df,
                stocks_df=stocks_df,
                params=params,
                universe=universe,
            )
        return normalize_strategy_signals_df(df)

    @abstractmethod
    def scan_signals_df(
        self,
        bars_df: pl.DataFrame,
        stocks_df: pl.DataFrame,
        params: BaseModel,
        universe: UniverseConfig,
    ) -> pl.DataFrame:
        """扫描输入行情并返回包含全部命中信号的 Polars DataFrame / Return a Polars DataFrame containing all signal hits across the provided bars.

        核心输出列 / Core output columns:
          symbol, code, name, board, is_st, trade_date, close, pct_chg,
          volume, amount, turnover, matched_rule
        可选量能窗口列（缺省时自动补全）/ Optional volume-window columns (auto-defaulted if omitted):
          anchor_date, offset_days, anchor_volume, trigger_volume, volume_ratio
        """
