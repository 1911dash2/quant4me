"""多头趋势缩量回踩与 RSI/MACD 拐头共振选股策略 / Bullish trend shrink-volume pullback with RSI/MACD reversal resonance strategy."""

from __future__ import annotations

import polars as pl
from pydantic import BaseModel, Field

from quant4me.core.models import StrategyContext, UniverseConfig
from quant4me.factors.engine import FactorEngine
from quant4me.strategies.base import BaseStrategy
from quant4me.strategies.registry import register_strategy
from quant4me.universe.filter import apply_universe_filter, attach_stock_meta


class PullbackResonanceParams(BaseModel):
    """缩量回踩共振策略参数模型 / Parameter model for the pullback resonance strategy."""

    max_abs_bias_20: float = Field(
        default=3.5,
        gt=0.2,
        le=20.0,
        description="相对20日均线最大偏离幅度(%)，控制回踩均线贴近程度",
    )
    max_prev_vol_ratio: float = Field(
        default=0.95,
        gt=0.1,
        le=3.0,
        description="前一日最大5日量比(识别回踩缩量蓄势)",
    )
    max_rsi_6: float = Field(
        default=55.0,
        gt=10.0,
        le=90.0,
        description="前一日 RSI(6) 上限，确保低位/温和回踩拐头",
    )
    min_pct_chg: float = Field(
        default=0.5,
        ge=-5.0,
        le=15.0,
        description="企稳转涨日最小涨幅(%)",
    )


@register_strategy
class PullbackResonanceStrategy(BaseStrategy):
    """多头趋势缩量回踩 + RSI/MACD 拐头共振策略实现 / Bullish pullback with RSI/MACD and candlestick resonance strategy.

    Attributes:
        strategy_id: 策略唯一标识 / Unique strategy identifier.
        display_name: 策略展示名称 / Display name.
        description: 策略描述 / Strategy description.
        ParamModel: 参数校验模型 / Parameter validation model.
    """

    strategy_id = "pullback_resonance"
    display_name = "多头趋势缩量回踩 + RSI/MACD拐头共振"
    description = (
        "在 MA20 > MA60 中期多头排列前提下，捕捉缩量回踩20日线附近后，"
        "RSI(6) 向上拐头且 MACD 绿柱缩短/锤子线/吞没形态共振的波段低吸买点。"
    )
    ParamModel = PullbackResonanceParams

    def scan_signals_df(
        self,
        bars_df: pl.DataFrame,
        stocks_df: pl.DataFrame,
        params: PullbackResonanceParams,
        universe: UniverseConfig,
        context: StrategyContext | None = None,
    ) -> pl.DataFrame:
        """扫描缩量回踩均线并伴随指标/形态拐头共振的信号 / Scan shrink-volume MA20 pullback signals with RSI/MACD or candlestick reversal resonance."""
        if bars_df.is_empty():
            return bars_df

        df = attach_stock_meta(bars_df, stocks_df)
        df = apply_universe_filter(df, universe)
        if df.is_empty():
            return df

        df = FactorEngine.compute(
            bars_df=df,
            stocks_df=None,
            groups=("technical", "candlestick", "transforms"),
            context=context,
            adjust_prices=(universe.period == "day"),
            exclude_suspended=universe.exclude_suspended,
        )
        if df.is_empty():
            return df

        df = df.with_columns(
            [
                pl.col("vol_ratio_5").shift(1).over("symbol").alias("_prev_vol_ratio_5"),
                pl.col("rsi_6").shift(1).over("symbol").alias("_prev_rsi_6"),
            ]
        )

        trend_ok = (
            pl.col("ma20").is_not_null()
            & pl.col("ma60").is_not_null()
            & (pl.col("ma20") > pl.col("ma60"))
            & (pl.col("qfq_close") >= pl.col("ma60"))
        )
        near_ma20 = pl.col("bias_20").is_not_null() & (pl.col("bias_20").abs() <= params.max_abs_bias_20)
        shrink_ok = (
            (pl.col("_prev_vol_ratio_5").is_not_null() & (pl.col("_prev_vol_ratio_5") <= params.max_prev_vol_ratio))
            | (pl.col("vol_ratio_5").is_not_null() & (pl.col("vol_ratio_5") <= 1.2))
        )
        rsi_turn = (
            pl.col("rsi_6").is_not_null()
            & pl.col("_prev_rsi_6").is_not_null()
            & (pl.col("_prev_rsi_6") <= params.max_rsi_6)
            & (pl.col("rsi_6") > pl.col("_prev_rsi_6"))
        )
        resonance_ok = (
            (pl.col("macd_hist_diff1").is_not_null() & (pl.col("macd_hist_diff1") > 0))
            | pl.col("is_hammer").fill_null(False)
            | pl.col("is_bullish_engulfing").fill_null(False)
        )
        price_ok = pl.col("pct_chg") >= params.min_pct_chg

        hits = df.filter(trend_ok & near_ma20 & shrink_ok & rsi_turn & resonance_ok & price_ok)
        if hits.is_empty():
            return hits

        near_score = (1.0 - (pl.col("bias_20").abs() / params.max_abs_bias_20).clip(0.0, 1.0)) * 30.0
        rsi_score = ((params.max_rsi_6 - pl.col("_prev_rsi_6")).clip(0.0, 30.0) / 30.0) * 25.0
        shrink_score = (1.0 - (pl.col("_prev_vol_ratio_5").fill_null(1.0) / max(0.1, params.max_prev_vol_ratio)).clip(0.0, 1.0)) * 25.0
        pattern_bonus = (
            pl.when(pl.col("is_bullish_engulfing") | pl.col("is_hammer"))
            .then(20.0)
            .otherwise(10.0)
        )
        total_score = (near_score + rsi_score + shrink_score + pattern_bonus).round(2)

        return hits.with_columns(
            [
                total_score.alias("score"),
                pl.format(
                    "回踩MA20({}%)·RSI6拐头({})",
                    pl.col("bias_20").round(1),
                    pl.col("rsi_6").round(1),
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
