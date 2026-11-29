from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

import polars as pl


@dataclass(frozen=True)
class FollowupRuleSpec:
    offset: int
    min_ratio: float
    max_ratio: float | None = None
    label: str | None = None


def evaluate_anchor_followup(
    df: pl.DataFrame,
    anchor_expr: pl.Expr,
    rules: list[FollowupRuleSpec],
    metric: str = "volume",
    combine_mode: Literal["or", "and"] = "or",
    trigger_expr: pl.Expr | None = None,
    exclude_suspended: bool = True,
) -> pl.DataFrame:
    """Vectorized Anchor T + Followup T+k volume ratio evaluator.

    Computes shifts over active (non-suspended, volume > 0) trading sessions per symbol
    so that anchor day T is never zero-volume and T+k skips halt gaps cleanly.
    """
    if df.is_empty() or not rules:
        return df.head(0)

    active = df.filter((~pl.col("is_suspended")) & (pl.col("volume") > 0)) if exclude_suspended else df.filter(pl.col("volume") > 0)
    if active.is_empty():
        return df.head(0)

    active = active.sort(["symbol", "trade_date"]).with_columns(
        anchor_expr.fill_null(False).alias("_anchor_ok")
    )

    cond_cols: list[str] = []
    meta_exprs: list[pl.Expr] = []

    for i, rule in enumerate(rules):
        k = rule.offset
        a_date_col = f"_a_date_{i}"
        a_vol_col = f"_a_vol_{i}"
        ratio_col = f"_ratio_{i}"
        cond_col = f"_cond_{i}"

        a_vol_expr = pl.col(metric).shift(k).over("symbol")
        ratio_expr = (
            pl.when(a_vol_expr > 0)
            .then(pl.col(metric) / a_vol_expr)
            .otherwise(None)
        )
        a_ok_expr = pl.col("_anchor_ok").shift(k).over("symbol").fill_null(False)

        cond_expr = a_ok_expr & ratio_expr.is_not_null() & (ratio_expr >= rule.min_ratio)
        if rule.max_ratio is not None:
            cond_expr = cond_expr & (ratio_expr <= rule.max_ratio)

        meta_exprs.extend(
            [
                pl.col("trade_date").shift(k).over("symbol").alias(a_date_col),
                a_vol_expr.alias(a_vol_col),
                ratio_expr.alias(ratio_col),
                cond_expr.alias(cond_col),
            ]
        )
        cond_cols.append(cond_col)

    staged = active.with_columns(meta_exprs)

    if combine_mode == "and":
        combined_cond = pl.all_horizontal([pl.col(c) for c in cond_cols])
    else:
        combined_cond = pl.any_horizontal([pl.col(c) for c in cond_cols])

    if trigger_expr is not None:
        combined_cond = combined_cond & trigger_expr.fill_null(False)

    hits = staged.filter(combined_cond)
    if hits.is_empty():
        return hits

    # Resolve primary anchor metadata from matching rules (highest volume ratio if OR, or first match)
    # Build expressions selecting the matching rule with the largest ratio when multiple match
    offset_expr: pl.Expr | None = None
    anchor_date_expr: pl.Expr | None = None
    anchor_vol_expr: pl.Expr | None = None
    ratio_out_expr: pl.Expr | None = None
    rule_label_expr: pl.Expr | None = None

    # Reverse iterate so earlier rule wins ties, or pick first matching rule cleanly
    for i in reversed(range(len(rules))):
        rule = rules[i]
        cond_c = pl.col(f"_cond_{i}")
        tag = rule.label or f"T+{rule.offset}"
        label_piece = pl.format("{} 放量 {}倍", pl.lit(tag), pl.col(f"_ratio_{i}").round(2))

        if offset_expr is None:
            offset_expr = pl.lit(rule.offset).cast(pl.Int32)
            anchor_date_expr = pl.col(f"_a_date_{i}")
            anchor_vol_expr = pl.col(f"_a_vol_{i}")
            ratio_out_expr = pl.col(f"_ratio_{i}")
            rule_label_expr = label_piece
        else:
            offset_expr = pl.when(cond_c).then(pl.lit(rule.offset).cast(pl.Int32)).otherwise(offset_expr)
            anchor_date_expr = pl.when(cond_c).then(pl.col(f"_a_date_{i}")).otherwise(anchor_date_expr)
            anchor_vol_expr = pl.when(cond_c).then(pl.col(f"_a_vol_{i}")).otherwise(anchor_vol_expr)
            ratio_out_expr = pl.when(cond_c).then(pl.col(f"_ratio_{i}")).otherwise(ratio_out_expr)
            rule_label_expr = pl.when(cond_c).then(label_piece).otherwise(rule_label_expr)

    # If multiple rules matched in OR mode, also append extra matched summary if useful
    if combine_mode == "and" and len(rules) > 1:
        parts = [
            pl.format(
                "{}({}x)",
                pl.lit(r.label or f"T+{r.offset}"),
                pl.col(f"_ratio_{idx}").round(2),
            )
            for idx, r in enumerate(rules)
        ]
        rule_label_expr = pl.concat_str(parts, separator=" & ")

    result = hits.with_columns(
        offset_expr.alias("offset_days"),
        anchor_date_expr.alias("anchor_date"),
        anchor_vol_expr.round(2).alias("anchor_volume"),
        pl.col(metric).round(2).alias("trigger_volume"),
        ratio_out_expr.round(2).alias("volume_ratio"),
        rule_label_expr.alias("matched_rule"),
    )

    drop_cols = ["_anchor_ok"]
    for i in range(len(rules)):
        drop_cols.extend([f"_a_date_{i}", f"_a_vol_{i}", f"_ratio_{i}", f"_cond_{i}"])
    return result.drop(drop_cols)
