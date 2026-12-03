"""多窗口倍量选股策略（支持 T+k 放量规则组合）/ Multi-window volume surge strategy supporting configurable T+k volume ratio rules."""

from __future__ import annotations

from typing import Literal

import polars as pl
from pydantic import BaseModel, Field

from quant4me.core.models import UniverseConfig
from quant4me.factors.volume import volume_to_ma_expr, with_volume_ma
from quant4me.factors.window import FollowupRuleSpec, evaluate_anchor_followup
from quant4me.strategies.base import BaseStrategy
from quant4me.strategies.registry import register_strategy
from quant4me.universe.filter import apply_universe_filter, attach_stock_meta


class VolumeSurgeRule(BaseModel):
    """单个 T+k 放量观察窗口规则配置 / Single T+k volume surge observation rule specification."""

    offset: int = Field(default=1, ge=1, le=20, description="相对基准日T的交易日偏移 (1=T+1, 2=T+2)")
    min_ratio: float = Field(default=2.0, gt=0.0, description="最小放量倍数")
    max_ratio: float | None = Field(default=None, description="可选最大放量倍数上限")
    enabled: bool = Field(default=True, description="是否启用该规则")


class VolumeSurgeParams(BaseModel):
    """多窗口倍量选股策略参数模型 / Parameter model for the multi-window volume surge strategy."""

    metric: Literal["volume", "amount", "turnover"] = Field(
        default="volume",
        description="量能对比口径 (volume=原始成交手数, amount=成交额, turnover=换手率)",
    )
    combine_mode: Literal["or", "and"] = Field(
        default="or",
        description="多规则组合方式 (or=满足任一即选出, and=需同时满足)",
    )
    rules: list[VolumeSurgeRule] = Field(
        default_factory=lambda: [
            VolumeSurgeRule(offset=1, min_ratio=2.0, enabled=True),
            VolumeSurgeRule(offset=2, min_ratio=3.0, enabled=True),
        ],
        description="T+k 放量观察规则列表",
    )
    anchor_enabled: bool = Field(default=False, description="是否对基准日 T 增加附加形态约束")
    anchor_min_pct_chg: float | None = Field(default=None, description="基准日 T 最小涨跌幅(%)")
    anchor_max_pct_chg: float | None = Field(default=None, description="基准日 T 最大涨跌幅(%)")
    anchor_max_vol_to_ma5: float | None = Field(
        default=None, description="基准日 T 最大量比 (相对5日均量，如0.7表示缩量)"
    )
    trigger_min_pct_chg: float | None = Field(default=None, description="触发日最小涨跌幅(%)")


@register_strategy
class VolumeSurgeStrategy(BaseStrategy):
    """多窗口倍量选股策略实现 / Multi-window T+k volume surge strategy.

    Attributes:
        strategy_id: 策略唯一标识 / Unique strategy identifier.
        display_name: 策略展示名称 / Display name.
        description: 策略描述 / Strategy description.
        ParamModel: 参数校验模型 / Parameter validation model.
    """

    strategy_id = "volume_surge"
    display_name = "多窗口倍量选股 (T+k 放量)"
    description = "支持以任意交易日或特定形态日为锚点 T，检测 T+1 放量2倍或 T+2 放量3倍等多窗口放量信号。"
    ParamModel = VolumeSurgeParams

    def scan_signals_df(
        self,
        bars_df: pl.DataFrame,
        stocks_df: pl.DataFrame,
        params: VolumeSurgeParams,
        universe: UniverseConfig,
    ) -> pl.DataFrame:
        """按配置的 T+k 放量规则扫描量能突破信号 / Scan volume surge signals matching the configured T+k followup rules."""
        if bars_df.is_empty():
            return bars_df

        active_rules = [
            FollowupRuleSpec(offset=r.offset, min_ratio=r.min_ratio, max_ratio=r.max_ratio)
            for r in params.rules
            if r.enabled
        ]
        if not active_rules:
            return bars_df.head(0)

        df = attach_stock_meta(bars_df, stocks_df)
        df = apply_universe_filter(df, universe)
        if df.is_empty():
            return df

        df = df.sort(["symbol", "trade_date"])
        df = with_volume_ma(df, metric=params.metric, windows=(5,))

        anchor_expr = pl.lit(True)
        if params.anchor_enabled:
            if params.anchor_min_pct_chg is not None:
                anchor_expr = anchor_expr & (pl.col("pct_chg") >= params.anchor_min_pct_chg)
            if params.anchor_max_pct_chg is not None:
                anchor_expr = anchor_expr & (pl.col("pct_chg") <= params.anchor_max_pct_chg)
            if params.anchor_max_vol_to_ma5 is not None:
                v_ma5 = volume_to_ma_expr(params.metric, 5)
                anchor_expr = anchor_expr & v_ma5.is_not_null() & (v_ma5 <= params.anchor_max_vol_to_ma5)

        trigger_expr = None
        if params.trigger_min_pct_chg is not None:
            trigger_expr = pl.col("pct_chg") >= params.trigger_min_pct_chg

        return evaluate_anchor_followup(
            df=df,
            anchor_expr=anchor_expr,
            rules=active_rules,
            metric=params.metric,
            combine_mode=params.combine_mode,
            trigger_expr=trigger_expr,
            exclude_suspended=universe.exclude_suspended,
        )
