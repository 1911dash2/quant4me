from __future__ import annotations

from typing import Literal

import polars as pl
from pydantic import BaseModel, Field

from quant4me.core.models import UniverseConfig
from quant4me.factors.price import amplitude_pct_expr, with_price_ma
from quant4me.factors.volume import volume_to_ma_expr, with_volume_ma
from quant4me.factors.window import FollowupRuleSpec, evaluate_anchor_followup
from quant4me.strategies.base import BaseStrategy
from quant4me.strategies.registry import register_strategy
from quant4me.universe.filter import apply_universe_filter, attach_stock_meta


class ShrinkSurgeParams(BaseModel):
    metric: Literal["volume", "amount", "turnover"] = Field(default="volume", description="量能对比口径")
    anchor_max_vol_to_ma10: float = Field(
        default=0.65, gt=0.0, description="锚点日 T 量能不超过10日均量的倍数"
    )
    anchor_max_amplitude_pct: float = Field(
        default=4.0, gt=0.0, description="锚点日 T 最大振幅(%)"
    )
    min_surge_ratio: float = Field(
        default=2.0, gt=0.0, description="后续相对锚点日 T 的最小放量倍数"
    )
    max_offset_days: int = Field(
        default=3, ge=1, le=10, description="锚点后观察窗口天数 (T+1 .. T+N)"
    )
    require_above_ma20: bool = Field(default=True, description="触发日收盘价需站上20日均线")
    require_positive_close: bool = Field(default=True, description="触发日需上涨收红(涨幅>0)")


@register_strategy
class ShrinkSurgeStrategy(BaseStrategy):
    strategy_id = "shrink_surge"
    display_name = "缩量锚点 + 倍量突破"
    description = "先定位极度缩量企稳的基准日 T，再在 T+1~T+N 观察窗口捕捉倍量突破信号。"
    ParamModel = ShrinkSurgeParams

    def scan_signals_df(
        self,
        bars_df: pl.DataFrame,
        stocks_df: pl.DataFrame,
        params: ShrinkSurgeParams,
        universe: UniverseConfig,
    ) -> pl.DataFrame:
        if bars_df.is_empty():
            return bars_df

        df = attach_stock_meta(bars_df, stocks_df)
        df = apply_universe_filter(df, universe)
        if df.is_empty():
            return df

        df = df.sort(["symbol", "trade_date"])
        df = with_volume_ma(df, metric=params.metric, windows=(10,))
        df = with_price_ma(df, windows=(20,))

        v_ma10 = volume_to_ma_expr(params.metric, 10)
        amp = amplitude_pct_expr()
        anchor_expr = (
            v_ma10.is_not_null()
            & (v_ma10 <= params.anchor_max_vol_to_ma10)
            & (amp <= params.anchor_max_amplitude_pct)
        )

        trigger_expr = pl.lit(True)
        if params.require_above_ma20:
            trigger_expr = trigger_expr & pl.col("ma20").is_not_null() & (pl.col("close") >= pl.col("ma20"))
        if params.require_positive_close:
            trigger_expr = trigger_expr & (pl.col("pct_chg") > 0)

        rules = [
            FollowupRuleSpec(offset=k, min_ratio=params.min_surge_ratio)
            for k in range(1, params.max_offset_days + 1)
        ]

        return evaluate_anchor_followup(
            df=df,
            anchor_expr=anchor_expr,
            rules=rules,
            metric=params.metric,
            combine_mode="or",
            trigger_expr=trigger_expr,
            exclude_suspended=universe.exclude_suspended,
        )
