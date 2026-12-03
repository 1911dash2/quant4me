"""统一多类别量化因子编排引擎（OHLCV与可选PIT上下文）/ Unified multi-category factor orchestrator over OHLCV bars and optional PIT context."""

from __future__ import annotations

from typing import Sequence

import polars as pl

from quant4me.core.models import StrategyContext
from quant4me.factors.candlestick import with_candlestick_factors
from quant4me.factors.commodity import attach_commodity_features_asof, compute_spread_series
from quant4me.factors.sentiment import MARKET_SENTIMENT_COLS, with_sentiment_factors
from quant4me.factors.technical import with_technical_factors
from quant4me.factors.timeseries import with_timeseries_factors
from quant4me.factors.transforms import with_transform_factors
from quant4me.factors.valuation import VALUATION_FEATURE_COLS, attach_valuation_features_asof

OHLCV_FACTOR_GROUPS: tuple[str, ...] = (
    "technical",
    "candlestick",
    "timeseries",
    "sentiment",
    "transforms",
)

ALL_FACTOR_GROUPS: tuple[str, ...] = (
    *OHLCV_FACTOR_GROUPS,
    "valuation",
    "commodity",
)


class FactorEngine:
    """统一多类别量化因子编排引擎 / Unified multi-category factor orchestrator over OHLCV bars and optional PIT context."""

    @staticmethod
    def factor_groups_catalog() -> dict[str, list[str]]:
        """返回各因子分组及其包含的因子列名目录 / Return catalog mapping each factor group to its output column names."""
        return {
            "technical": [
                "qfq_open",
                "qfq_high",
                "qfq_low",
                "qfq_close",
                "ma5",
                "ma10",
                "ma20",
                "ma60",
                "ma120",
                "ema12",
                "ema26",
                "macd_dif",
                "macd_dea",
                "macd_hist",
                "rsi_6",
                "rsi_14",
                "kdj_k",
                "kdj_d",
                "kdj_j",
                "boll_mid",
                "boll_upper",
                "boll_lower",
                "boll_width",
                "boll_pct_b",
                "atr_14",
                "atr_pct_14",
                "plus_di_14",
                "minus_di_14",
                "adx_14",
                "cci_14",
                "wr_14",
                "mfi_14",
                "obv_norm_20",
                "vwap_bias_pct",
            ],
            "candlestick": [
                "is_limit_up",
                "is_limit_down",
                "is_fried_board",
                "limit_up_streak",
                "body_ratio",
                "upper_shadow_ratio",
                "lower_shadow_ratio",
                "is_doji",
                "is_hammer",
                "is_shooting_star",
                "is_bullish_engulfing",
                "is_bearish_engulfing",
                "is_morning_star",
                "is_bullish_reversal",
                "gap_up_pct",
                "breakout_high_20d",
                "breakout_high_60d",
            ],
            "timeseries": [
                "ret_3d",
                "ret_5d",
                "ret_10d",
                "ret_20d",
                "ret_60d",
                "drawdown_20d",
                "drawdown_60d",
                "volatility_10d",
                "volatility_20d",
                "ret_skew_20d",
                "ret_kurt_20d",
                "corr_close_vol_20d",
                "turnover_ma5",
                "turnover_ma20",
                "turnover_cv20",
                "amihud_20d",
            ],
            "sentiment": [*MARKET_SENTIMENT_COLS, "excess_ret_1d"],
            "transforms": [
                "bias_5",
                "bias_20",
                "bias_60",
                "ma20_slope5",
                "macd_hist_diff1",
                "vol_ratio_5",
                "vol_ratio_20",
                "close_pctile_60",
                "ret_20d_cs_rank",
                "volatility_20d_cs_rank",
                "turnover_ma5_cs_rank",
            ],
            "valuation": list(VALUATION_FEATURE_COLS),
            "commodity": [
                "linked_commodity_symbol",
                "linked_commodity_name",
                "comm_price",
                "comm_pct_5d",
                "comm_pct_lookback",
                "comm_pctile_1y",
            ],
        }

    @classmethod
    def compute(
        cls,
        bars_df: pl.DataFrame,
        stocks_df: pl.DataFrame | None = None,
        groups: Sequence[str] = OHLCV_FACTOR_GROUPS,
        context: StrategyContext | None = None,
        adjust_prices: bool = True,
        exclude_suspended: bool = True,
    ) -> pl.DataFrame:
        """按严格依赖顺序在OHLCV行情上计算指定因子分组 / Compute requested factor groups on OHLCV bars in strict dependency order."""
        if bars_df.is_empty():
            return bars_df

        unknown = set(groups) - set(ALL_FACTOR_GROUPS)
        if unknown:
            raise ValueError(f"Unknown factor group(s): {sorted(unknown)}")

        df = bars_df
        if stocks_df is not None and not stocks_df.is_empty():
            meta_cols = [
                c
                for c in ("code", "name", "board", "list_date", "is_st")
                if c in stocks_df.columns and c not in df.columns
            ]
            if meta_cols:
                df = df.join(
                    stocks_df.select(["symbol", *meta_cols]).unique("symbol"),
                    on="symbol",
                    how="left",
                )

        if exclude_suspended:
            active_cond = pl.col("volume").cast(pl.Float64) > 0
            if "is_suspended" in df.columns:
                active_cond = active_cond & (~pl.col("is_suspended").fill_null(False))
            df = df.filter(active_cond)
            if df.is_empty():
                return df

        df = df.sort(["symbol", "trade_date"])
        group_set = set(groups)

        if "technical" in group_set:
            df = with_technical_factors(df, adjust_prices=adjust_prices)
        if "candlestick" in group_set:
            df = with_candlestick_factors(df, adjust_prices=adjust_prices)
        if "timeseries" in group_set:
            df = with_timeseries_factors(df, adjust_prices=adjust_prices)
        if "sentiment" in group_set:
            mkt_sent = context.resolve_market_sentiment() if context is not None else None
            df = with_sentiment_factors(
                df,
                market_sentiment_df=mkt_sent,
                adjust_prices=adjust_prices,
            )
        if "transforms" in group_set:
            df = with_transform_factors(df, adjust_prices=adjust_prices)
        if "valuation" in group_set:
            val_bars = context.valuation_bars if context is not None else None
            df = attach_valuation_features_asof(df, val_bars)
        if "commodity" in group_set:
            comm_bars = context.commodity_bars if context is not None else None
            if (
                comm_bars is not None
                and not comm_bars.is_empty()
                and context is not None
                and context.spread_recipes
            ):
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
                links_df=context.commodity_stock_map if context is not None else None,
                commodities_meta_df=context.commodities_meta if context is not None else None,
            )

        return df.sort(["symbol", "trade_date"])

    @classmethod
    def compute_all(
        cls,
        bars_df: pl.DataFrame,
        stocks_df: pl.DataFrame | None = None,
        context: StrategyContext | None = None,
        include_context: bool = True,
        adjust_prices: bool = True,
        exclude_suspended: bool = True,
    ) -> pl.DataFrame:
        """计算全量OHLCV因子矩阵（含可选估值与大宗商品因子）/ Compute the full OHLCV (and optional valuation/commodity) factor feature matrix."""
        groups: tuple[str, ...] = ALL_FACTOR_GROUPS if (include_context and context is not None) else OHLCV_FACTOR_GROUPS
        return cls.compute(
            bars_df=bars_df,
            stocks_df=stocks_df,
            groups=groups,
            context=context,
            adjust_prices=adjust_prices,
            exclude_suspended=exclude_suspended,
        )
