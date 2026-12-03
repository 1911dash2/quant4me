"""独立策略代码生成器，将 StrategyDSL 渲染为零 strategy_lab 依赖的 BaseStrategy Python 源码 / Standalone Python code generator rendering StrategyDSL into a zero-strategy_lab-dependency BaseStrategy file."""

from __future__ import annotations

import ast
import json
import re
from typing import Any

from quant4me.strategy_lab.dsl import ConditionGroup, LeafCondition, OperandSpec, StrategyDSL


def _pascal_case(sid: str) -> str:
    """将 snake_case 策略 ID 转换为 PascalCase 类名前缀 / Convert a snake_case strategy_id into a PascalCase class name prefix."""
    parts = [p for p in re.split(r"[^a-zA-Z0-9]+", sid) if p]
    return "".join(p[:1].upper() + p[1:] for p in parts) or "LabStrategy"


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


def _emit_indicator_code(op: OperandSpec, col_name: str, lines: list[str], emitted: set[str]) -> str:
    """为指标操作数生成对应的 Polars 因子计算代码行（避免重复计算）/ Emit Polars indicator computation code lines for an operand while deduplicating columns."""
    name = op.name or ""
    p = op.params or {}
    if name in {
        "close",
        "open",
        "high",
        "low",
        "pct_chg",
        "volume",
        "amount",
        "turnover",
        "pe_ttm",
        "pb_mrq",
        "ps_ttm",
        "pcf_ttm",
        "total_mv",
        "circ_mv",
        *_SENTIMENT_DIRECT_COLS,
    }:
        return name
    if name in _CANDLESTICK_DIRECT_COLS:
        if "_candlestick_loaded" not in emitted:
            lines.append("        df = with_candlestick_factors(df, adjust_prices=True)")
            emitted.add("_candlestick_loaded")
        return name
    if col_name in emitted:
        return col_name

    if name == "amount_yi":
        lines.append(f"        df = df.with_columns(amount_yi_expr().alias({col_name!r}))")
    elif name == "amplitude":
        lines.append(f"        df = df.with_columns(amplitude_expr().alias({col_name!r}))")
    elif name == "ma":
        lines.append(
            f"        df = df.with_columns(ma_expr(field={str(p.get('field', 'close'))!r}, window={int(p.get('window', 20))}).alias({col_name!r}))"
        )
    elif name == "ema":
        lines.append(
            f"        df = df.with_columns(ema_expr(field={str(p.get('field', 'close'))!r}, window={int(p.get('window', 20))}).alias({col_name!r}))"
        )
    elif name == "vol_ma":
        lines.append(
            f"        df = df.with_columns(vol_ma_expr(metric={str(p.get('metric', 'volume'))!r}, window={int(p.get('window', 5))}).alias({col_name!r}))"
        )
    elif name == "vol_ratio":
        lines.append(
            f"        df = df.with_columns(vol_ratio_expr(metric={str(p.get('metric', 'volume'))!r}, window={int(p.get('window', 5))}).alias({col_name!r}))"
        )
    elif name == "ret_n":
        lines.append(f"        df = df.with_columns(ret_n_expr(window={int(p.get('window', 5))}).alias({col_name!r}))")
    elif name == "high_n":
        lines.append(f"        df = df.with_columns(high_n_expr(window={int(p.get('window', 20))}).alias({col_name!r}))")
    elif name == "prev_high_n":
        lines.append(f"        df = df.with_columns(prev_high_n_expr(window={int(p.get('window', 20))}).alias({col_name!r}))")
    elif name == "low_n":
        lines.append(f"        df = df.with_columns(low_n_expr(window={int(p.get('window', 20))}).alias({col_name!r}))")
    elif name == "prev_low_n":
        lines.append(f"        df = df.with_columns(prev_low_n_expr(window={int(p.get('window', 20))}).alias({col_name!r}))")
    elif name in {"macd_dif", "macd_dea", "macd_hist"}:
        fast = int(p.get("fast", 12))
        slow = int(p.get("slow", 26))
        sig = int(p.get("signal", 9))
        actual = f"_macd_{name.split('_')[1]}_{fast}_{slow}_{sig}"
        if actual not in emitted:
            lines.append(f"        df, _ = ensure_macd_cols(df, fast={fast}, slow={slow}, signal={sig})")
            emitted.update(
                {
                    f"_macd_dif_{fast}_{slow}_{sig}",
                    f"_macd_dea_{fast}_{slow}_{sig}",
                    f"_macd_hist_{fast}_{slow}_{sig}",
                }
            )
        return actual
    elif name in {"kdj_k", "kdj_d", "kdj_j"}:
        n = int(p.get("n", 9))
        m1 = int(p.get("m1", 3))
        m2 = int(p.get("m2", 3))
        actual = f"_kdj_{name.split('_')[1]}_{n}_{m1}_{m2}"
        if actual not in emitted:
            lines.append(f"        df, _ = ensure_kdj_cols(df, n={n}, m1={m1}, m2={m2})")
            emitted.update(
                {
                    f"_kdj_k_{n}_{m1}_{m2}",
                    f"_kdj_d_{n}_{m1}_{m2}",
                    f"_kdj_j_{n}_{m1}_{m2}",
                }
            )
        return actual
    elif name == "rsi":
        w = int(p.get("window", 14))
        actual = f"_rsi_{w}"
        if actual not in emitted:
            lines.append(f"        df, _ = ensure_rsi_cols(df, window={w})")
            emitted.add(actual)
        return actual
    elif name in {"boll_mid", "boll_upper", "boll_lower", "boll_width"}:
        w = int(p.get("window", 20))
        ns = float(p.get("num_std", 2.0))
        tag = str(ns).replace(".", "p")
        actual = f"_boll_{name.split('_')[1]}_{w}_{tag}"
        if actual not in emitted:
            lines.append(f"        df, _ = ensure_boll_cols(df, window={w}, num_std={ns})")
            emitted.update(
                {
                    f"_boll_mid_{w}_{tag}",
                    f"_boll_upper_{w}_{tag}",
                    f"_boll_lower_{w}_{tag}",
                    f"_boll_width_{w}_{tag}",
                }
            )
        return actual
    elif name == "is_limit_up":
        lines.append(f"        df = df.with_columns(is_limit_up_expr().alias({col_name!r}))")
    elif name == "is_limit_down":
        lines.append(f"        df = df.with_columns(is_limit_down_expr().alias({col_name!r}))")
    elif name == "boll_pct_b":
        w = int(p.get("window", 20))
        ns = float(p.get("num_std", 2.0))
        tag = str(ns).replace(".", "p")
        actual = f"_boll_pct_b_{w}_{tag}"
        if actual not in emitted:
            lines.append(f"        df, _ = ensure_boll_pct_b_col(df, window={w}, num_std={ns})")
            emitted.add(actual)
        return actual
    elif name == "atr_pct":
        w = int(p.get("window", 14))
        actual = f"_atr_pct_{w}"
        if actual not in emitted:
            lines.append(f"        df, _ = ensure_atr_cols(df, window={w})")
            emitted.update({f"_atr_{w}", actual})
        return actual
    elif name == "adx":
        w = int(p.get("window", 14))
        actual = f"_adx_{w}"
        if actual not in emitted:
            lines.append(f"        df, _ = ensure_adx_cols(df, window={w})")
            emitted.update({f"_plus_di_{w}", f"_minus_di_{w}", actual})
        return actual
    elif name == "cci":
        w = int(p.get("window", 14))
        actual = f"_cci_{w}"
        if actual not in emitted:
            lines.append(f"        df, _ = ensure_cci_cols(df, window={w})")
            emitted.add(actual)
        return actual
    elif name == "mfi":
        w = int(p.get("window", 14))
        actual = f"_mfi_{w}"
        if actual not in emitted:
            lines.append(f"        df, _ = ensure_mfi_cols(df, window={w})")
            emitted.add(actual)
        return actual
    elif name == "wr":
        w = int(p.get("window", 14))
        actual = f"_wr_{w}"
        if actual not in emitted:
            lines.append(f"        df, _ = ensure_wr_cols(df, window={w})")
            emitted.add(actual)
        return actual
    elif name == "obv_norm":
        w = int(p.get("window", 20))
        actual = f"_obv_norm_{w}"
        if actual not in emitted:
            lines.append(f"        df, _ = ensure_obv_cols(df, window={w})")
            emitted.add(actual)
        return actual
    elif name == "vwap_bias":
        lines.append(f"        df = df.with_columns(vwap_bias_pct_expr().alias({col_name!r}))")
    elif name == "volatility_n":
        lines.append(f"        df = df.with_columns(volatility_n_expr(window={int(p.get('window', 20))}).alias({col_name!r}))")
    elif name == "ret_skew_n":
        lines.append(f"        df = df.with_columns(ret_skew_n_expr(window={int(p.get('window', 20))}).alias({col_name!r}))")
    elif name == "corr_close_vol_n":
        lines.append(f"        df = df.with_columns(corr_close_vol_n_expr(window={int(p.get('window', 20))}).alias({col_name!r}))")
    elif name == "bias_n":
        lines.append(f"        df = df.with_columns(bias_n_expr(window={int(p.get('window', 20))}).alias({col_name!r}))")
    emitted.add(col_name)
    return col_name


def _ind_col_key(op: OperandSpec) -> str:
    """生成指标列在生成代码中的唯一列名 / Generate the deterministic column name for an indicator in emitted code."""
    params = op.params or {}
    name = op.name or ""
    if name in {
        "close",
        "open",
        "high",
        "low",
        "pct_chg",
        "volume",
        "amount",
        "turnover",
        "pe_ttm",
        "pb_mrq",
        "ps_ttm",
        "pcf_ttm",
        "total_mv",
        "circ_mv",
        *_CANDLESTICK_DIRECT_COLS,
        *_SENTIMENT_DIRECT_COLS,
    }:
        return name
    parts = [f"{k}_{str(v).replace('.', 'p')}" for k, v in sorted(params.items())]
    return f"_ind_{name}" + (f"_{'_'.join(parts)}" if parts else "")


def _emit_operand(op: OperandSpec, idx: int, lines: list[str], emitted: set[str]) -> str:
    """为单个操作数（指标或参数常量）生成列计算代码 / Emit column assignment code for an operand (indicator or parameter constant)."""
    if op.kind == "indicator":
        return _emit_indicator_code(op, _ind_col_key(op), lines, emitted)
    const_col = f"_const_{idx}"
    if op.param_key:
        val_expr = f"params.{op.param_key}"
    else:
        val_expr = repr(op.value)
    dtype_expr = "pl.Boolean" if isinstance(op.value, bool) else "pl.Float64"
    lines.append(f"        df = df.with_columns(pl.lit({val_expr}).cast({dtype_expr}).alias({const_col!r}))")
    return const_col


def _emit_group(
    group: ConditionGroup,
    lines: list[str],
    emitted: set[str],
    counter: list[int],
) -> str | None:
    """递归为 ConditionGroup 条件树生成向量化 Polars 过滤代码 / Recursively emit vectorized Polars filter code for a ConditionGroup tree."""
    if not group.conditions:
        return None
    child_cols: list[str] = []
    for node in group.conditions:
        if isinstance(node, LeafCondition):
            idx = counter[0]
            counter[0] += 1
            left_col = _emit_operand(node.left, idx * 2, lines, emitted)
            raw_col = f"_raw_cond_{idx}"
            leaf_col = f"_leaf_cond_{idx}"
            if node.op == "is_true":
                expr_code = f"pl.col({left_col!r}).cast(pl.Boolean).fill_null(False)"
            elif node.op == "is_false":
                expr_code = f"~pl.col({left_col!r}).cast(pl.Boolean).fill_null(False)"
            else:
                assert node.right is not None
                right_col = _emit_operand(node.right, idx * 2 + 1, lines, emitted)
                op_map = {
                    "gt": f"pl.col({left_col!r}) > pl.col({right_col!r})",
                    "gte": f"pl.col({left_col!r}) >= pl.col({right_col!r})",
                    "lt": f"pl.col({left_col!r}) < pl.col({right_col!r})",
                    "lte": f"pl.col({left_col!r}) <= pl.col({right_col!r})",
                    "eq": f"pl.col({left_col!r}) == pl.col({right_col!r})",
                    "cross_up": f"cross_up_col_expr({left_col!r}, {right_col!r})",
                    "cross_down": f"cross_down_col_expr({left_col!r}, {right_col!r})",
                }
                expr_code = op_map[node.op]
            lines.append(f"        df = df.with_columns(({expr_code}).fill_null(False).alias({raw_col!r}))")
            lines.append(
                f"        df = df.with_columns(wrap_temporal_col_expr({raw_col!r}, streak_days={node.streak_days}, within_days={node.within_days}).alias({leaf_col!r}))"
            )
            child_cols.append(leaf_col)
        else:
            sub_col = _emit_group(node, lines, emitted, counter)
            if sub_col is not None:
                child_cols.append(sub_col)

    if not child_cols:
        return None
    if len(child_cols) == 1:
        return child_cols[0]
    g_idx = counter[0]
    counter[0] += 1
    grp_col = f"_grp_cond_{g_idx}"
    joiner = " & " if group.logic == "and" else " | "
    combined = joiner.join(f"pl.col({c!r})" for c in child_cols)
    lines.append(f"        df = df.with_columns(({combined}).fill_null(False).alias({grp_col!r}))")
    return grp_col


def render_standalone_strategy_py(
    dsl: StrategyDSL,
    strategy_id_override: str | None = None,
) -> str:
    """将 StrategyDSL 渲染为零 strategy_lab 依赖的独立 BaseStrategy .py 源码 / Render a zero-strategy_lab-dependency standalone BaseStrategy .py file."""
    sid = strategy_id_override or dsl.strategy_id
    cls_prefix = _pascal_case(sid)
    param_cls = f"{cls_prefix}Params"
    strat_cls = f"{cls_prefix}Strategy"
    req_domains = dsl.required_domains()
    needs_val = "valuation" in req_domains
    needs_sent = "sentiment" in req_domains
    tunable = dsl.extract_tunable_params()

    param_fields: list[str] = []
    for key, spec in tunable.items():
        val = spec["default"]
        title = str(spec["title"]).replace('"', "'")
        if isinstance(val, bool):
            param_fields.append(
                f'    {key}: bool = Field(default={val!r}, description={json.dumps(title, ensure_ascii=False)})'
            )
        else:
            param_fields.append(
                f'    {key}: float = Field(default={float(val)!r}, description={json.dumps(title, ensure_ascii=False)})'
            )
    if not param_fields:
        param_fields.append("    pass")

    body_lines: list[str] = []
    emitted: set[str] = set()
    counter = [0]
    mask_col = _emit_group(dsl.root, body_lines, emitted, counter)

    extra_blocks: list[str] = []
    if needs_val:
        extra_blocks.append(
            "        val_bars = context.valuation_bars if context is not None else None\n"
            "        df = attach_valuation_features_asof(df, val_bars)"
        )
    if needs_sent:
        extra_blocks.append(
            "        mkt_sent = context.resolve_market_sentiment() if context is not None else None\n"
            "        df = with_sentiment_factors(df, market_sentiment_df=mkt_sent)"
        )
    val_block = "\n".join(extra_blocks)

    if mask_col is None:
        filter_block = "        return df.head(0)"
    else:
        rule_lit = json.dumps(dsl.display_name or sid, ensure_ascii=False)
        filter_block = (
            f"        hits = df.filter(pl.col({mask_col!r}).fill_null(False))\n"
            "        if hits.is_empty():\n"
            "            return hits.select([c for c in _OUTPUT_COLS if c in hits.columns])\n"
            f"        hits = hits.with_columns(pl.lit({rule_lit}).cast(pl.Utf8).alias('matched_rule'))\n"
            "        return hits.select(_OUTPUT_COLS)"
        )

    desc_lit = json.dumps(dsl.description or dsl.display_name or sid, ensure_ascii=False)
    name_lit = json.dumps(dsl.display_name or sid, ensure_ascii=False)

    code = f'''"""自动生成的独立量化选股策略模块 / Auto-generated standalone quantitative stock selection strategy module."""

from __future__ import annotations

import polars as pl
from pydantic import BaseModel, Field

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
from quant4me.strategies.registry import register_strategy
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


class {param_cls}(BaseModel):
    """策略可调参数模型 / Tunable strategy parameter model."""

{chr(10).join(param_fields)}


@register_strategy
class {strat_cls}(BaseStrategy):
    """自动生成的策略实现类 / Auto-generated BaseStrategy implementation."""

    strategy_id = {json.dumps(sid, ensure_ascii=False)}
    display_name = {name_lit}
    description = {desc_lit}
    ParamModel = {param_cls}

    def scan_signals_df(
        self,
        bars_df: pl.DataFrame,
        stocks_df: pl.DataFrame,
        params: {param_cls},
        universe: UniverseConfig,
        context: StrategyContext | None = None,
    ) -> pl.DataFrame:
        """扫描输入行情并返回命中信号 / Scan input bars and return matched signal hits."""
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
{val_block}
{chr(10).join(body_lines)}
{filter_block}
'''
    ast.parse(code)
    if "shift(-" in code:
        raise ValueError("Generated strategy code contains forbidden future negative shift")
    return code
