"""行情数据清洗校验、写入准入拦截与六维仓库质量审计工具 / Bar data cleaning, ingestion quality gate, and 6-dimension repository quality auditing utilities."""

from __future__ import annotations

import datetime as dt
from typing import TYPE_CHECKING, Any

import polars as pl

if TYPE_CHECKING:
    from quant4me.storage.repository import MarketRepository


def validate_bars_df(df: pl.DataFrame) -> pl.DataFrame:
    """在写入仓库前清洗并校验归一化 OHLCV 日线数据 / Clean and validate normalized OHLCV bars before repository persistence."""
    if df.is_empty():
        return df

    cleaned = (
        df.filter(
            pl.col("symbol").is_not_null()
            & pl.col("trade_date").is_not_null()
            & pl.col("close").is_finite()
            & pl.col("open").is_finite()
            & pl.col("high").is_finite()
            & pl.col("low").is_finite()
            & pl.col("volume").is_finite()
            & (pl.col("close") > 0)
            & (pl.col("open") > 0)
            & (pl.col("high") > 0)
            & (pl.col("low") > 0)
            & (pl.col("volume") >= 0)
            & (pl.col("amount") >= 0)
            & (pl.col("high") >= pl.col("low"))
        )
        .with_columns(
            pl.max_horizontal(["high", "open", "close"]).alias("high"),
            pl.min_horizontal(["low", "open", "close"]).alias("low"),
        )
        .unique(subset=["symbol", "trade_date"], keep="last")
        .sort(["symbol", "trade_date"])
    )
    return cleaned


def verify_provider_bars_quality(df: pl.DataFrame, symbol: str = "") -> None:
    """在数据源返回后执行写入前质量强拦截（校验换手率非全零与涨跌幅一致性） / Enforce ingestion quality gate on fetched bars (checks non-zero active turnover and pct_chg consistency)."""
    if df.is_empty():
        return

    active_cond = pl.col("volume").cast(pl.Float64) > 0
    if "is_suspended" in df.columns:
        active_cond = (~pl.col("is_suspended").fill_null(False)) & active_cond
    active = df.filter(active_cond)
    if active.is_empty():
        return

    tag = symbol or str(df["symbol"][0])
    if "turnover" in active.columns:
        max_turn = float(active["turnover"].cast(pl.Float64).fill_null(0.0).max() or 0.0)
        if max_turn <= 0.0:
            raise ValueError(f"Active bars for {tag} have zero turnover across all rows")

    if {"close", "pre_close", "pct_chg"}.issubset(set(active.columns)):
        bad_pct = active.filter(
            (pl.col("pre_close").cast(pl.Float64) > 0)
            & (
                (
                    (pl.col("close").cast(pl.Float64) / pl.col("pre_close").cast(pl.Float64) - 1.0)
                    * 100.0
                    - pl.col("pct_chg").cast(pl.Float64)
                ).abs()
                > 1.0
            )
        ).height
        if bad_pct > 0:
            raise ValueError(f"Active bars for {tag} have {bad_pct} pct_chg mismatch row(s)")


def _scan_bars_quality_metrics(
    bars_df: pl.DataFrame,
    state_map: dict[str, dict[str, Any]],
    seed_set: set[str],
    truncated_set: set[str],
) -> dict[str, Any]:
    """基于 Polars 向量化扫描计算六维数据质量指标及待修复股票集合 / Vectorized Polars scan computing 6-dimension quality metrics and repair target sets."""
    if bars_df.is_empty():
        return {
            "ohlc_anomalies": 0,
            "pct_chg_anomalies": 0,
            "false_adj_jump_stocks": 0,
            "false_adj_jump_rows": 0,
            "unadjusted_exdiv_stocks": 0,
            "zero_turnover_stocks": 0,
            "zero_turnover_rows": 0,
            "latest_trade_date": None,
            "latest_date_stocks": 0,
            "missing_latest_stocks": 0,
            "latest_coverage_pct": 100.0,
            "cross_section_incomplete": False,
            "full_resync_symbols": [],
            "gap_fill_symbols": [],
            "repair_needed_count": 0,
        }

    ohlc_bad_df = bars_df.filter(
        (pl.col("high") < pl.col("low"))
        | (pl.col("close") <= 0)
        | (pl.col("volume") < 0)
    )
    ohlc_anomalies = ohlc_bad_df.height
    ohlc_syms = set(ohlc_bad_df["symbol"].unique().to_list()) if ohlc_anomalies > 0 else set()

    active = bars_df.filter((~pl.col("is_suspended")) & (pl.col("volume") > 0)).sort(
        ["symbol", "trade_date"]
    )
    if active.is_empty():
        return {
            "ohlc_anomalies": int(ohlc_anomalies),
            "pct_chg_anomalies": 0,
            "false_adj_jump_stocks": 0,
            "false_adj_jump_rows": 0,
            "unadjusted_exdiv_stocks": 0,
            "zero_turnover_stocks": 0,
            "zero_turnover_rows": 0,
            "latest_trade_date": None,
            "latest_date_stocks": 0,
            "missing_latest_stocks": 0,
            "latest_coverage_pct": 100.0,
            "cross_section_incomplete": False,
            "full_resync_symbols": sorted(ohlc_syms | truncated_set - seed_set),
            "gap_fill_symbols": [],
            "repair_needed_count": len((ohlc_syms | truncated_set) - seed_set),
        }

    pct_bad_df = active.filter(
        (pl.col("pre_close") > 0)
        & (((pl.col("close") / pl.col("pre_close") - 1.0) * 100.0 - pl.col("pct_chg")).abs() > 0.35)
    )
    pct_chg_anomalies = pct_bad_df.height
    pct_bad_syms = set(pct_bad_df["symbol"].unique().to_list()) if pct_chg_anomalies > 0 else set()

    seq = active.with_columns(
        [
            pl.col("close").shift(1).over("symbol").alias("_prev_c"),
            pl.col("adj_factor").fill_null(1.0).shift(1).over("symbol").alias("_prev_adj"),
            pl.col("adj_factor").fill_null(1.0).alias("_cur_adj"),
        ]
    )
    false_adj_df = seq.filter(
        pl.col("_prev_c").is_not_null()
        & (pl.col("_prev_c") > 0)
        & (pl.col("pre_close") > 0)
        & ((pl.col("pre_close") - pl.col("_prev_c")).abs() < 0.01)
        & ((pl.col("_cur_adj") / pl.col("_prev_adj") - 1.0).abs() > 0.01)
    )
    false_adj_syms = set(false_adj_df["symbol"].unique().to_list()) if not false_adj_df.is_empty() else set()

    unadj_exdiv_df = seq.filter(
        pl.col("_prev_c").is_not_null()
        & (pl.col("_prev_c") > 0)
        & (pl.col("pre_close") > 0)
        & (((pl.col("pre_close") - pl.col("_prev_c")).abs() / pl.col("_prev_c")) > 0.03)
        & ((pl.col("_cur_adj") / pl.col("_prev_adj") - 1.0).abs() < 0.005)
    )
    unadj_exdiv_syms = set(unadj_exdiv_df["symbol"].unique().to_list()) if not unadj_exdiv_df.is_empty() else set()

    zero_turn_df = active.filter(pl.col("turnover") <= 0)
    zero_turn_syms = set(zero_turn_df["symbol"].unique().to_list()) if not zero_turn_df.is_empty() else set()

    latest_dt = active["trade_date"].max()
    latest_str = latest_dt.isoformat() if latest_dt is not None else None
    non_seed_syms = [s for s in state_map if s not in seed_set]
    latest_date_stocks = (
        bars_df.filter(pl.col("trade_date") == latest_dt)["symbol"].n_unique()
        if latest_dt is not None
        else 0
    )
    total_non_seed = len(non_seed_syms)
    coverage_pct = (
        round(min(100.0, (latest_date_stocks / total_non_seed) * 100.0), 2)
        if total_non_seed > 0
        else 100.0
    )
    cross_section_incomplete = total_non_seed >= 100 and coverage_pct < 90.0

    full_resync_set = (
        zero_turn_syms
        | false_adj_syms
        | unadj_exdiv_syms
        | truncated_set
        | ohlc_syms
        | pct_bad_syms
    ) - seed_set

    gap_fill_set: set[str] = set()
    if latest_str is not None:
        for sym in non_seed_syms:
            if sym in full_resync_set:
                continue
            max_d = state_map.get(sym, {}).get("max_date")
            if not max_d or str(max_d) < latest_str:
                gap_fill_set.add(sym)

    return {
        "ohlc_anomalies": int(ohlc_anomalies),
        "pct_chg_anomalies": int(pct_chg_anomalies),
        "false_adj_jump_stocks": len(false_adj_syms),
        "false_adj_jump_rows": int(false_adj_df.height),
        "unadjusted_exdiv_stocks": len(unadj_exdiv_syms),
        "zero_turnover_stocks": len(zero_turn_syms),
        "zero_turnover_rows": int(zero_turn_df.height),
        "latest_trade_date": latest_str,
        "latest_date_stocks": int(latest_date_stocks),
        "missing_latest_stocks": max(0, total_non_seed - int(latest_date_stocks)),
        "latest_coverage_pct": coverage_pct,
        "cross_section_incomplete": bool(cross_section_incomplete),
        "full_resync_symbols": sorted(full_resync_set),
        "gap_fill_symbols": sorted(gap_fill_set),
        "repair_needed_count": len(full_resync_set | gap_fill_set),
    }


def collect_repair_targets(repo: MarketRepository) -> dict[str, Any]:
    """提取本地仓库中需重拉或补缺的异常标的清单 / Extract lists of anomalous symbols needing full resync or forward gap fill."""
    return audit_repository_quality(repo)


def audit_repository_quality(repo: MarketRepository) -> dict[str, Any]:
    """审计本地行情仓库中的六维数据质量指标与待修复清单 / Audit local repository across 6 data quality dimensions and return repair targets."""
    stocks_df = repo.load_stocks()
    bars_df = repo.load_bars()
    state_map = repo.get_sync_state_map()

    total_stocks = len(state_map)
    total_bars = bars_df.height

    seed_symbols = [
        sym
        for sym, info in state_map.items()
        if info.get("source") == "seed" or sym.startswith("999")
    ]
    if "830799.BJ" in state_map and "830799.BJ" not in seed_symbols:
        # 清理前遗留的旧版种子标的代码 / Old pre-cleanup seed symbol
        seed_symbols.append("830799.BJ")
    seed_set = set(seed_symbols)

    recent_ipo_cutoff = (dt.date.today() - dt.timedelta(days=20)).isoformat()
    list_date_map: dict[str, str | None] = {}
    if not stocks_df.is_empty():
        for r in stocks_df.select(["symbol", "list_date"]).iter_rows(named=True):
            list_date_map[r["symbol"]] = r["list_date"]

    truncated_symbols: list[dict[str, Any]] = []
    truncated_set: set[str] = set()
    for sym, info in state_map.items():
        bc = int(info.get("bar_count") or 0)
        if bc <= 5 and sym not in seed_set:
            ld = list_date_map.get(sym)
            if not ld or ld < recent_ipo_cutoff:
                truncated_set.add(sym)
                truncated_symbols.append(
                    {
                        "symbol": sym,
                        "bar_count": bc,
                        "source": info.get("source"),
                        "max_date": info.get("max_date"),
                    }
                )

    source_breakdown: dict[str, int] = {}
    for info in state_map.values():
        src = str(info.get("source") or "unknown")
        source_breakdown[src] = source_breakdown.get(src, 0) + 1

    metrics = _scan_bars_quality_metrics(bars_df, state_map, seed_set, truncated_set)

    is_clean = (
        len(seed_symbols) == 0
        and len(truncated_symbols) == 0
        and metrics["ohlc_anomalies"] == 0
        and metrics["false_adj_jump_stocks"] == 0
        and metrics["unadjusted_exdiv_stocks"] == 0
        and metrics["zero_turnover_stocks"] == 0
        and not metrics["cross_section_incomplete"]
    )

    return {
        "total_stocks": total_stocks,
        "total_bars": total_bars,
        "seed_stocks": len(seed_symbols),
        "seed_symbols": sorted(seed_symbols),
        "truncated_count": len(truncated_symbols),
        "truncated_symbols": truncated_symbols[:30],
        "source_breakdown": source_breakdown,
        "is_clean": is_clean,
        **metrics,
    }
