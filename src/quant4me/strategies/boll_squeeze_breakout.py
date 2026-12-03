"""布林带收口蓄势与多因子放量突破策略 / Bollinger Band squeeze accumulation and multi-factor volume breakout strategy."""

from __future__ import annotations

import polars as pl
from pydantic import BaseModel, Field

from quant4me.core.models import StrategyContext, UniverseConfig
from quant4me.factors.engine import FactorEngine
from quant4me.strategies.base import BaseStrategy
from quant4me.strategies.registry import register_strategy
from quant4me.universe.filter import apply_universe_filter, attach_stock_meta


class BollSqueezeBreakoutParams(BaseModel):
    """布林收口突破策略参数模型 / Parameter model for the Bollinger squeeze breakout strategy."""

    max_prev_boll_width: float = Field(
        default=18.0,
        gt=1.0,
        le=80.0,
        description="突破前一日最大布林带宽(%)，数值越小代表蓄势越充分",
    )
    min_vol_ratio: float = Field(
        default=1.5,
        gt=0.1,
        le=20.0,
        description="突破日最小5日均量比",
    )
    min_adx: float = Field(
        default=18.0,
        ge=0.0,
        le=80.0,
        description="最小 ADX 趋势强度阈值",
    )
    min_mkt_adv_ratio: float = Field(
        default=35.0,
        ge=0.0,
        le=100.0,
        description="市场最小上涨家数占比(%)，设为0则关闭情绪过滤",
    )
    exclude_fried_board: bool = Field(
        default=True,
        description="是否剔除当日冲板未封的炸板标的",
    )


@register_strategy
class BollSqueezeBreakoutStrategy(BaseStrategy):
    """布林收口蓄势 + 多因子放量突破策略实现 / Bollinger squeeze accumulation + multi-factor breakout strategy.

    Attributes:
        strategy_id: 策略唯一标识 / Unique strategy identifier.
        display_name: 策略展示名称 / Display name.
        description: 策略描述 / Strategy description.
        ParamModel: 参数校验模型 / Parameter validation model.
    """

    strategy_id = "boll_squeeze_breakout"
    display_name = "布林收口蓄势 + 多因子放量突破"
    description = (
        "结合布林带宽收敛、突破上轨、ADX趋势强度、5日量比放大与市场广度情绪过滤，"
        "并按多因子综合评分排序选出高质量突破标的。"
    )
    ParamModel = BollSqueezeBreakoutParams

    def scan_signals_df(
        self,
        bars_df: pl.DataFrame,
        stocks_df: pl.DataFrame,
        params: BollSqueezeBreakoutParams,
        universe: UniverseConfig,
        context: StrategyContext | None = None,
    ) -> pl.DataFrame:
        """扫描布林收口突破信号并计算多因子综合评分 / Scan Bollinger squeeze breakout signals and compute composite multi-factor scores."""
        if bars_df.is_empty():
            return bars_df

        df = attach_stock_meta(bars_df, stocks_df)
        df = apply_universe_filter(df, universe)
        if df.is_empty():
            return df

        df = FactorEngine.compute(
            bars_df=df,
            stocks_df=None,
            groups=("technical", "candlestick", "sentiment", "transforms"),
            context=context,
            adjust_prices=(universe.period == "day"),
            exclude_suspended=universe.exclude_suspended,
        )
        if df.is_empty():
            return df

        df = df.with_columns(
            pl.col("boll_width").shift(1).over("symbol").alias("_prev_boll_width")
        )

        cond = (
            pl.col("_prev_boll_width").is_not_null()
            & (pl.col("_prev_boll_width") <= params.max_prev_boll_width)
            & pl.col("boll_upper").is_not_null()
            & (pl.col("qfq_close") > pl.col("boll_upper"))
            & pl.col("vol_ratio_5").is_not_null()
            & (pl.col("vol_ratio_5") >= params.min_vol_ratio)
            & pl.col("adx_14").is_not_null()
            & (pl.col("adx_14") >= params.min_adx)
        )
        if params.exclude_fried_board:
            cond = cond & (~pl.col("is_fried_board").fill_null(False))
        if params.min_mkt_adv_ratio > 0:
            cond = cond & (
                pl.col("mkt_adv_ratio").is_null()
                | (pl.col("mkt_adv_ratio") >= params.min_mkt_adv_ratio)
            )

        hits = df.filter(cond)
        if hits.is_empty():
            return hits

        tightness_score = (
            (1.0 - (pl.col("_prev_boll_width") / params.max_prev_boll_width).clip(0.0, 1.0)) * 25.0
        )
        vol_score = (pl.col("vol_ratio_5").clip(0.0, 5.0) / 5.0) * 30.0
        adx_score = (pl.col("adx_14").clip(0.0, 50.0) / 50.0) * 25.0
        pct_score = (pl.col("pct_chg").clip(0.0, 10.0) / 10.0) * 20.0
        total_score = (tightness_score + vol_score + adx_score + pct_score).round(2)

        return hits.with_columns(
            [
                total_score.alias("score"),
                pl.format(
                    "收口{}%突破·ADX {}·量比{}x",
                    pl.col("_prev_boll_width").round(1),
                    pl.col("adx_14").round(1),
                    pl.col("vol_ratio_5").round(2),
                ).alias("matched_rule"),
                pl.col("trade_date").alias("anchor_date"),
                pl.lit(0).cast(pl.Int32).alias("offset_days"),
                pl.lit(0.0).cast(pl.Float64).alias("anchor_volume"),
                pl.col("volume").cast(pl.Float64).alias("trigger_volume"),
                pl.col("vol_ratio_5").fill_null(0.0).round(2).alias("volume_ratio"),
            ]
        ).select(
            [
                "symbol",
                "code",
                "name",
                "board",
                "is_st",
                "trade_date",
                "close",
                "pct_chg",
                "volume",
                "amount",
                "turnover",
                "matched_rule",
                "anchor_date",
                "offset_days",
                "anchor_volume",
                "trigger_volume",
                "volume_ratio",
                "score",
            ]
        )
