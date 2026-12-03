"""StrategyDSL 运行时编译器，将声明式条件树编译为纯向量化 Polars 策略类 / Runtime compiler translating StrategyDSL into a pure vectorized Polars BaseStrategy subclass."""

from __future__ import annotations

from typing import Any, Union

import polars as pl
from pydantic import BaseModel, Field, create_model

from quant4me.core.models import StrategyContext, UniverseConfig
from quant4me.factors.candlestick import with_candlestick_factors
from quant4me.factors.sentiment import with_sentiment_factors
from quant4me.factors.technical import (
    amount_yi_expr,
    amplitude_expr,
    cross_down_col_expr,
    cross_up_col_expr,
    ema_expr,
    ensure_adx_cols,
    ensure_atr_cols,
    ensure_boll_cols,
    ensure_boll_pct_b_col,
    ensure_cci_cols,
    ensure_kdj_cols,
    ensure_macd_cols,
    ensure_mfi_cols,
    ensure_obv_cols,
    ensure_rsi_cols,
    ensure_wr_cols,
    high_n_expr,
    is_limit_down_expr,
    is_limit_up_expr,
    low_n_expr,
    ma_expr,
    prev_high_n_expr,
    prev_low_n_expr,
    ret_n_expr,
    vol_ma_expr,
    vol_ratio_expr,
    vwap_bias_pct_expr,
    wrap_temporal_col_expr,
)
from quant4me.factors.timeseries import (
    corr_close_vol_n_expr,
    ret_skew_n_expr,
    volatility_n_expr,
)
from quant4me.factors.transforms import bias_n_expr
from quant4me.factors.valuation import attach_valuation_features_asof
from quant4me.strategies.base import BaseStrategy
from quant4me.strategy_lab.dsl import ConditionGroup, LeafCondition, OperandSpec, StrategyDSL
from quant4me.universe.filter import apply_universe_filter, attach_stock_meta

_OUTPUT_COLS = [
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
]


_CANDLESTICK_DIRECT_COLS = {
    "limit_up_streak",
    "is_fried_board",
    "is_hammer",
    "is_bullish_engulfing",
    "is_bullish_reversal",
    "upper_shadow_ratio",
    "lower_shadow_ratio",
}

_SENTIMENT_DIRECT_COLS = {
    "mkt_adv_ratio",
    "mkt_limit_up_cnt",
    "excess_ret_1d",
}


def _indicator_col_key(op: OperandSpec) -> str:
    """根据指标名称与参数生成唯一 DataFrame 列名 / Generate a deterministic DataFrame column name for an indicator operand."""
    params = op.params or {}
    name = op.name or ""
    if name in {"close", "open", "high", "low", "pct_chg", "volume", "amount", "turnover"}:
        return name
    if name in {"pe_ttm", "pb_mrq", "ps_ttm", "pcf_ttm", "total_mv", "circ_mv"}:
        return name
    if name in _CANDLESTICK_DIRECT_COLS or name in _SENTIMENT_DIRECT_COLS:
        return name
    parts = [f"{k}_{str(v).replace('.', 'p')}" for k, v in sorted(params.items())]
    return f"_ind_{name}" + (f"_{'_'.join(parts)}" if parts else "")


def _ensure_indicator_column(df: pl.DataFrame, op: OperandSpec) -> tuple[pl.DataFrame, str]:
    """确保指定技术/情绪/估值指标列已计算并存在于 DataFrame 中 / Ensure the requested indicator column is computed and present in df."""
    name = op.name or ""
    params = op.params or {}
    col_name = _indicator_col_key(op)
    if col_name in df.columns:
        return df, col_name

    if name == "amount_yi":
        return df.with_columns(amount_yi_expr().alias(col_name)), col_name
    if name == "amplitude":
        return df.with_columns(amplitude_expr().alias(col_name)), col_name
    if name == "ma":
        return (
            df.with_columns(
                ma_expr(field=str(params.get("field", "close")), window=int(params.get("window", 20))).alias(col_name)
            ),
            col_name,
        )
    if name == "ema":
        return (
            df.with_columns(
                ema_expr(field=str(params.get("field", "close")), window=int(params.get("window", 20))).alias(col_name)
            ),
            col_name,
        )
    if name == "vol_ma":
        return (
            df.with_columns(
                vol_ma_expr(metric=str(params.get("metric", "volume")), window=int(params.get("window", 5))).alias(col_name)
            ),
            col_name,
        )
    if name == "vol_ratio":
        return (
            df.with_columns(
                vol_ratio_expr(metric=str(params.get("metric", "volume")), window=int(params.get("window", 5))).alias(col_name)
            ),
            col_name,
        )
    if name == "ret_n":
        return df.with_columns(ret_n_expr(window=int(params.get("window", 5))).alias(col_name)), col_name
    if name == "high_n":
        return df.with_columns(high_n_expr(window=int(params.get("window", 20))).alias(col_name)), col_name
    if name == "prev_high_n":
        return df.with_columns(prev_high_n_expr(window=int(params.get("window", 20))).alias(col_name)), col_name
    if name == "low_n":
        return df.with_columns(low_n_expr(window=int(params.get("window", 20))).alias(col_name)), col_name
    if name == "prev_low_n":
        return df.with_columns(prev_low_n_expr(window=int(params.get("window", 20))).alias(col_name)), col_name
    if name in {"macd_dif", "macd_dea", "macd_hist"}:
        df, (dif_c, dea_c, hist_c) = ensure_macd_cols(
            df,
            fast=int(params.get("fast", 12)),
            slow=int(params.get("slow", 26)),
            signal=int(params.get("signal", 9)),
        )
        mapping = {"macd_dif": dif_c, "macd_dea": dea_c, "macd_hist": hist_c}
        return df, mapping[name]
    if name in {"kdj_k", "kdj_d", "kdj_j"}:
        df, (k_c, d_c, j_c) = ensure_kdj_cols(
            df,
            n=int(params.get("n", 9)),
            m1=int(params.get("m1", 3)),
            m2=int(params.get("m2", 3)),
        )
        mapping = {"kdj_k": k_c, "kdj_d": d_c, "kdj_j": j_c}
        return df, mapping[name]
    if name == "rsi":
        return ensure_rsi_cols(df, window=int(params.get("window", 14)))
    if name in {"boll_mid", "boll_upper", "boll_lower", "boll_width"}:
        df, (m_c, u_c, l_c, w_c) = ensure_boll_cols(
            df,
            window=int(params.get("window", 20)),
            num_std=float(params.get("num_std", 2.0)),
        )
        mapping = {
            "boll_mid": m_c,
            "boll_upper": u_c,
            "boll_lower": l_c,
            "boll_width": w_c,
        }
        return df, mapping[name]
    if name == "is_limit_up":
        return df.with_columns(is_limit_up_expr().alias(col_name)), col_name
    if name == "is_limit_down":
        return df.with_columns(is_limit_down_expr().alias(col_name)), col_name
    if name == "boll_pct_b":
        return ensure_boll_pct_b_col(
            df,
            window=int(params.get("window", 20)),
            num_std=float(params.get("num_std", 2.0)),
        )
    if name == "atr_pct":
        df, (_, atrp_c) = ensure_atr_cols(df, window=int(params.get("window", 14)))
        return df, atrp_c
    if name == "adx":
        df, (_, _, adx_c) = ensure_adx_cols(df, window=int(params.get("window", 14)))
        return df, adx_c
    if name == "cci":
        return ensure_cci_cols(df, window=int(params.get("window", 14)))
    if name == "mfi":
        return ensure_mfi_cols(df, window=int(params.get("window", 14)))
    if name == "wr":
        return ensure_wr_cols(df, window=int(params.get("window", 14)))
    if name == "obv_norm":
        return ensure_obv_cols(df, window=int(params.get("window", 20)))
    if name == "vwap_bias":
        return df.with_columns(vwap_bias_pct_expr().alias(col_name)), col_name
    if name in _CANDLESTICK_DIRECT_COLS:
        if "is_fried_board" not in df.columns:
            df = with_candlestick_factors(df, adjust_prices=True)
        return df, name
    if name == "volatility_n":
        return df.with_columns(volatility_n_expr(window=int(params.get("window", 20))).alias(col_name)), col_name
    if name == "ret_skew_n":
        return df.with_columns(ret_skew_n_expr(window=int(params.get("window", 20))).alias(col_name)), col_name
    if name == "corr_close_vol_n":
        return df.with_columns(corr_close_vol_n_expr(window=int(params.get("window", 20))).alias(col_name)), col_name
    if name == "bias_n":
        return df.with_columns(bias_n_expr(window=int(params.get("window", 20))).alias(col_name)), col_name

    raise ValueError(f"Unsupported indicator: {name}")


def _resolve_operand_expr(
    df: pl.DataFrame,
    op: OperandSpec,
    params_values: dict[str, Any],
    const_idx: int,
) -> tuple[pl.DataFrame, str]:
    """解析操作数为 DataFrame 列名（指标列或常量字面量列）/ Resolve an OperandSpec into a DataFrame column name (indicator or constant literal)."""
    if op.kind == "indicator":
        return _ensure_indicator_column(df, op)
    val = params_values[op.param_key] if (op.param_key and op.param_key in params_values) else op.value
    const_col = f"_const_{const_idx}"
    lit_dtype = pl.Boolean if isinstance(val, bool) else pl.Float64
    return df.with_columns(pl.lit(val).cast(lit_dtype).alias(const_col)), const_col


def _evaluate_leaf(
    df: pl.DataFrame,
    leaf: LeafCondition,
    params_values: dict[str, Any],
    counter: list[int],
) -> tuple[pl.DataFrame, str]:
    """计算单个叶子条件（含比较/交叉及连续/近期时间窗口包装）/ Evaluate a single LeafCondition including comparison/cross and temporal window wrapping."""
    idx = counter[0]
    counter[0] += 1

    df, left_col = _resolve_operand_expr(df, leaf.left, params_values, idx * 2)
    raw_cond_col = f"_raw_cond_{idx}"
    leaf_col = f"_leaf_cond_{idx}"

    if leaf.op == "is_true":
        cond_expr = pl.col(left_col).cast(pl.Boolean).fill_null(False)
    elif leaf.op == "is_false":
        cond_expr = ~pl.col(left_col).cast(pl.Boolean).fill_null(False)
    else:
        assert leaf.right is not None
        df, right_col = _resolve_operand_expr(df, leaf.right, params_values, idx * 2 + 1)
        if leaf.op == "gt":
            cond_expr = pl.col(left_col) > pl.col(right_col)
        elif leaf.op == "gte":
            cond_expr = pl.col(left_col) >= pl.col(right_col)
        elif leaf.op == "lt":
            cond_expr = pl.col(left_col) < pl.col(right_col)
        elif leaf.op == "lte":
            cond_expr = pl.col(left_col) <= pl.col(right_col)
        elif leaf.op == "eq":
            cond_expr = pl.col(left_col) == pl.col(right_col)
        elif leaf.op == "cross_up":
            cond_expr = cross_up_col_expr(left_col, right_col)
        elif leaf.op == "cross_down":
            cond_expr = cross_down_col_expr(left_col, right_col)
        else:
            raise ValueError(f"Unsupported operator: {leaf.op}")

    df = df.with_columns(cond_expr.fill_null(False).alias(raw_cond_col))
    df = df.with_columns(
        wrap_temporal_col_expr(
            raw_cond_col,
            streak_days=leaf.streak_days,
            within_days=leaf.within_days,
        ).alias(leaf_col)
    )
    return df, leaf_col


def _evaluate_group(
    df: pl.DataFrame,
    group: ConditionGroup,
    params_values: dict[str, Any],
    counter: list[int],
) -> tuple[pl.DataFrame, str | None]:
    """递归计算逻辑条件组（AND / OR）并返回最终布尔掩码列名 / Recursively evaluate a ConditionGroup (AND / OR) and return the resulting boolean mask column name."""
    if not group.conditions:
        return df, None
    child_cols: list[str] = []
    for node in group.conditions:
        if isinstance(node, LeafCondition):
            df, col = _evaluate_leaf(df, node, params_values, counter)
            child_cols.append(col)
        else:
            df, col = _evaluate_group(df, node, params_values, counter)
            if col is not None:
                child_cols.append(col)

    if not child_cols:
        return df, None
    if len(child_cols) == 1:
        return df, child_cols[0]

    grp_idx = counter[0]
    counter[0] += 1
    grp_col = f"_grp_cond_{grp_idx}"
    combined = pl.col(child_cols[0])
    for c in child_cols[1:]:
        combined = (combined & pl.col(c)) if group.logic == "and" else (combined | pl.col(c))
    return df.with_columns(combined.fill_null(False).alias(grp_col)), grp_col


def build_param_model(dsl: StrategyDSL, class_prefix: str = "LabDraft") -> type[BaseModel]:
    """根据 DSL 中的可调参数动态构建 Pydantic ParamModel 类 / Dynamically build a Pydantic ParamModel class from tunable constants in the DSL."""
    tunable = dsl.extract_tunable_params()
    fields: dict[str, Any] = {}
    for key, spec in tunable.items():
        val = spec["default"]
        title = spec["title"]
        if isinstance(val, bool):
            fields[key] = (bool, Field(default=val, description=title))
        else:
            fields[key] = (float, Field(default=float(val), description=title))
    return create_model(f"{class_prefix}Params", **fields)


def compile_dsl_to_strategy_cls(
    dsl: StrategyDSL,
    strategy_id_override: str | None = None,
) -> type[BaseStrategy]:
    """将 StrategyDSL 编译为内存中的 BaseStrategy 子类（纯向量化 Polars 执行）/ Compile a StrategyDSL into an in-memory BaseStrategy subclass (pure vectorized Polars)."""
    eff_sid = strategy_id_override or dsl.strategy_id
    req_domains = dsl.required_domains()
    needs_valuation = "valuation" in req_domains
    needs_sentiment = "sentiment" in req_domains
    param_model = build_param_model(dsl, class_prefix="LabCompiled")
    rule_summary = dsl.display_name or "AI策略命中"
    compiled_dsl = dsl.model_copy(deep=True)

    class CompiledDSLStrategy(BaseStrategy):
        """动态编译生成的内存 DSL 策略类 / Dynamically compiled in-memory DSL strategy class."""

        strategy_id = eff_sid
        display_name = compiled_dsl.display_name
        description = compiled_dsl.description or compiled_dsl.display_name
        ParamModel = param_model

        def scan_signals_df(
            self,
            bars_df: pl.DataFrame,
            stocks_df: pl.DataFrame,
            params: BaseModel,
            universe: UniverseConfig,
            context: StrategyContext | None = None,
        ) -> pl.DataFrame:
            """执行编译后的条件树扫描行情并返回命中信号 / Execute the compiled condition tree against bars_df and return signal hits."""
            if bars_df.is_empty():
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

            if needs_valuation:
                val_bars = context.valuation_bars if context is not None else None
                df = attach_valuation_features_asof(df, val_bars)
            if needs_sentiment:
                mkt_sent = context.resolve_market_sentiment() if context is not None else None
                df = with_sentiment_factors(df, market_sentiment_df=mkt_sent)

            params_values = params.model_dump() if hasattr(params, "model_dump") else {}
            counter = [0]
            df, mask_col = _evaluate_group(df, compiled_dsl.root, params_values, counter)
            if mask_col is None:
                return df.head(0)

            hits = df.filter(pl.col(mask_col).fill_null(False))
            if hits.is_empty():
                return hits.select([c for c in _OUTPUT_COLS if c in hits.columns])

            hits = hits.with_columns(
                pl.lit(rule_summary).cast(pl.Utf8).alias("matched_rule")
            )
            return hits.select(_OUTPUT_COLS)

    CompiledDSLStrategy.__name__ = f"Compiled_{eff_sid}"
    return CompiledDSLStrategy
