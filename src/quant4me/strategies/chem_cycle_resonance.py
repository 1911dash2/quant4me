"""化工品景气度与个股均线趋势共振选股策略 / Chemical commodity cycle prosperity and stock trend resonance strategy."""

from __future__ import annotations

import polars as pl
from pydantic import BaseModel, Field

from quant4me.core.models import StrategyContext, UniverseConfig
from quant4me.factors.commodity import attach_commodity_features_asof, compute_spread_series
from quant4me.factors.price import with_price_ma
from quant4me.strategies.base import BaseStrategy
from quant4me.strategies.registry import register_strategy
from quant4me.universe.filter import apply_universe_filter, attach_stock_meta


class ChemCycleParams(BaseModel):
    """商品景气共振策略参数模型 / Parameter model for the commodity cycle resonance strategy."""

    comm_lookback_days: int = Field(
        default=20,
        ge=5,
        le=120,
        description="关联商品涨跌幅回溯交易日数",
    )
    min_comm_pct_chg: float = Field(
        default=3.0,
        ge=-50.0,
        le=100.0,
        description="商品区间最小涨幅(%)，满足此值或低位拐头即可共振",
    )
    max_comm_pctile: float = Field(
        default=30.0,
        ge=1.0,
        le=100.0,
        description="低分位拐头判定阈值(近1年分位<=该值且近5日转涨)",
    )
    ma_window: int = Field(
        default=20,
        ge=5,
        le=120,
        description="个股趋势均线周期(收盘价需站上该均线)",
    )
    min_stock_pct_chg: float = Field(
        default=1.5,
        ge=-10.0,
        le=20.0,
        description="触发日个股最小日涨幅(%)",
    )


@register_strategy
class ChemCycleResonanceStrategy(BaseStrategy):
    """商品景气共振趋势选股策略实现 / Commodity prosperity and stock moving-average resonance strategy.

    Attributes:
        strategy_id: 策略唯一标识 / Unique strategy identifier.
        display_name: 策略展示名称 / Display name.
        description: 策略描述 / Strategy description.
        ParamModel: 参数校验模型 / Parameter validation model.
    """

    strategy_id = "chem_cycle_resonance"
    display_name = "商品景气共振趋势选股"
    description = (
        "非量能强依赖示例策略：结合时点对齐的主营化工品涨价/低分位拐头信号与个股均线趋势突破，"
        "实现基本面景气度与技术趋势共振选股（零未来函数）。"
    )
    ParamModel = ChemCycleParams

    def scan_signals_df(
        self,
        bars_df: pl.DataFrame,
        stocks_df: pl.DataFrame,
        params: ChemCycleParams,
        universe: UniverseConfig,
        context: StrategyContext | None = None,
    ) -> pl.DataFrame:
        """结合时点对齐商品特征与个股均线趋势扫描共振信号 / Scan resonance signals by joining as-of commodity features with stock MA trends."""
        if (
            bars_df.is_empty()
            or context is None
            or context.commodity_bars is None
            or context.commodity_bars.is_empty()
            or context.commodity_stock_map is None
            or context.commodity_stock_map.is_empty()
        ):
            return bars_df.head(0)

        df = attach_stock_meta(bars_df, stocks_df)
        df = apply_universe_filter(df, universe)
        if df.is_empty():
            return df

        if universe.exclude_suspended:
            df = df.filter((~pl.col("is_suspended")) & (pl.col("volume") > 0))
        if df.is_empty():
            return df

        df = df.sort(["symbol", "trade_date"])
        df = with_price_ma(df, windows=(params.ma_window,))
        ma_col = f"ma{params.ma_window}"

        comm_bars = context.commodity_bars
        if context.spread_recipes:
            spread_frames = [
                sp
                for rec in context.spread_recipes
                if not (sp := compute_spread_series(comm_bars, rec)).is_empty()
            ]
            if spread_frames:
                comm_bars = pl.concat([comm_bars, *spread_frames], how="vertical")

        df = attach_commodity_features_asof(
            stock_bars_df=df,
            commodity_bars_df=comm_bars,
            links_df=context.commodity_stock_map,
            commodities_meta_df=context.commodities_meta,
            lookback_days=params.comm_lookback_days,
        )

        df = df.filter(pl.col("linked_commodity_symbol").is_not_null())
        if df.is_empty():
            return df

        comm_strong = pl.col("comm_pct_lookback").is_not_null() & (
            pl.col("comm_pct_lookback") >= params.min_comm_pct_chg
        )
        comm_bottom_turn = (
            pl.col("comm_pctile_1y").is_not_null()
            & (pl.col("comm_pctile_1y") <= params.max_comm_pctile)
            & pl.col("comm_pct_5d").is_not_null()
            & (pl.col("comm_pct_5d") > 0.0)
        )
        stock_trend = (
            pl.col(ma_col).is_not_null()
            & (pl.col("close") >= pl.col(ma_col))
            & (pl.col("pct_chg") >= params.min_stock_pct_chg)
        )

        hits = df.filter((comm_strong | comm_bottom_turn) & stock_trend)
        if hits.is_empty():
            return hits

        return hits.with_columns(
            [
                pl.format(
                    "{} {}D{}% (分位{}%)·站上MA{}",
                    pl.coalesce([pl.col("linked_commodity_name"), pl.col("linked_commodity_symbol")]),
                    pl.lit(params.comm_lookback_days),
                    pl.col("comm_pct_lookback").fill_null(0.0).round(1),
                    pl.col("comm_pctile_1y").fill_null(50.0).round(0).cast(pl.Int32),
                    pl.lit(params.ma_window),
                ).alias("matched_rule"),
                pl.col("trade_date").alias("anchor_date"),
                pl.lit(0).cast(pl.Int32).alias("offset_days"),
                pl.lit(0.0).cast(pl.Float64).alias("anchor_volume"),
                pl.col("volume").cast(pl.Float64).alias("trigger_volume"),
                pl.lit(0.0).cast(pl.Float64).alias("volume_ratio"),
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
            ]
        )
