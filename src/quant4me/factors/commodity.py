"""大宗商品价差合成、跨期雷达监控与个股异步关联因子模块 / Commodity spread synthesis, cross-sectional radar, and stock as-of linkage factor module."""

from __future__ import annotations

import datetime as dt
from typing import Any

import polars as pl

from quant4me.core.models import CommodityStockLink, SpreadRecipe


def compute_spread_series(
    commodity_bars_df: pl.DataFrame,
    recipe: SpreadRecipe,
) -> pl.DataFrame:
    """按配方合成线性大宗商品价差/加工费序列并做前向填充过期截断 / Compute a linear commodity spread/margin series with forward-fill staleness cutoff."""
    if commodity_bars_df.is_empty() or not recipe.legs:
        return pl.DataFrame()

    leg_frames: list[tuple[int, float, pl.DataFrame]] = []
    date_frames: list[pl.DataFrame] = []

    for idx, leg in enumerate(recipe.legs):
        sub = (
            commodity_bars_df.filter(pl.col("symbol") == leg.symbol)
            .select(
                [
                    "trade_date",
                    pl.col("price").cast(pl.Float64).alias(f"_p_{idx}"),
                ]
            )
            .filter(pl.col(f"_p_{idx}").is_not_null())
            .unique(subset=["trade_date"], keep="last")
            .sort("trade_date")
        )
        if sub.is_empty():
            return pl.DataFrame()
        leg_frames.append((idx, float(leg.coef), sub))
        date_frames.append(sub.select("trade_date"))

    master = (
        pl.concat(date_frames, how="vertical")
        .unique(subset=["trade_date"])
        .sort("trade_date")
    )

    valid_expr = pl.lit(True)
    price_expr = pl.lit(float(recipe.constant_offset))

    for idx, coef, sub in leg_frames:
        p_col = f"_p_{idx}"
        obs_col = f"_obs_{idx}"
        sub_obs = sub.with_columns(pl.col("trade_date").alias(obs_col))
        master = master.join(sub_obs, on="trade_date", how="left").with_columns(
            [
                pl.col(p_col).forward_fill(),
                pl.col(obs_col).forward_fill(),
            ]
        )
        stale_expr = (pl.col("trade_date") - pl.col(obs_col)).dt.total_days()
        valid_expr = (
            valid_expr
            & pl.col(p_col).is_not_null()
            & pl.col(obs_col).is_not_null()
            & (stale_expr <= recipe.max_stale_days)
        )
        price_expr = price_expr + pl.col(p_col) * pl.lit(coef)

    out = (
        master.filter(valid_expr)
        .with_columns(price_expr.round(2).alias("price"))
        .sort("trade_date")
        .with_columns(
            pl.when(pl.col("price").shift(1).abs() > 1e-6)
            .then(
                ((pl.col("price") - pl.col("price").shift(1)) / pl.col("price").shift(1).abs() * 100.0).round(2)
            )
            .otherwise(0.0)
            .alias("pct_chg")
        )
        .select(
            [
                pl.lit(recipe.symbol).cast(pl.Utf8).alias("symbol"),
                pl.col("trade_date"),
                pl.col("price").cast(pl.Float64),
                pl.lit(None).cast(pl.Float64).alias("ref_futures_price"),
                pl.lit(None).cast(pl.Float64).alias("basis"),
                pl.lit(None).cast(pl.Float64).alias("basis_rate"),
                pl.lit(None).cast(pl.Float64).alias("open"),
                pl.lit(None).cast(pl.Float64).alias("high"),
                pl.lit(None).cast(pl.Float64).alias("low"),
                pl.lit(None).cast(pl.Float64).alias("volume"),
                pl.lit(None).cast(pl.Float64).alias("open_interest"),
                pl.col("pct_chg").cast(pl.Float64),
                pl.lit("derived").cast(pl.Utf8).alias("source"),
            ]
        )
    )
    return out


def compute_empirical_percentile(values: list[float], window: int) -> float | None:
    """计算最新值在最近window个样本中的经验分位数（0~100）/ Compute empirical percentile (0-100) of the latest value within trailing `window` points."""
    if not values:
        return None
    win = values[-window:] if len(values) > window else values
    if len(win) < 2:
        return 50.0
    cur = win[-1]
    less = sum(1 for x in win if x < cur)
    equal = sum(1 for x in win if x == cur)
    return round((less + 0.5 * equal) / len(win) * 100.0, 1)


def _compute_pct_over_lag(prices: list[float], lag: int) -> float | None:
    """计算最新价格相对lag期前的涨跌幅百分比 / Compute percentage change of latest price relative to `lag` periods ago."""
    if len(prices) <= lag:
        return None
    base = prices[-1 - lag]
    cur = prices[-1]
    if abs(base) <= 1e-6:
        return None
    return round((cur - base) / abs(base) * 100.0, 2)


def _compute_streak_days(prices: list[float]) -> int:
    """统计最近连续上涨（正数）或下跌（负数）的天数 / Count consecutive up (positive) or down (negative) days ending at the latest price."""
    if len(prices) < 2:
        return 0
    streak = 0
    direction = 0
    for i in range(len(prices) - 1, 0, -1):
        diff = prices[i] - prices[i - 1]
        if abs(diff) <= 1e-9:
            break
        step_dir = 1 if diff > 0 else -1
        if direction == 0:
            direction = step_dir
            streak = step_dir
        elif step_dir == direction:
            streak += step_dir
        else:
            break
    return streak


def compute_commodity_radar(
    bars_df: pl.DataFrame,
    meta_df: pl.DataFrame,
    recipes: list[SpreadRecipe] | None = None,
    links: list[CommodityStockLink] | None = None,
    target_date: dt.date | None = None,
) -> list[dict[str, Any]]:
    """计算大宗商品及合成价差的截面雷达指标、历史分位与异动信号标签 / Compute cross-sectional radar metrics, percentiles, and anomaly tags for commodities and spreads."""
    meta_map: dict[str, dict[str, Any]] = {}
    if not meta_df.is_empty():
        for r in meta_df.iter_rows(named=True):
            meta_map[r["symbol"]] = dict(r)

    scoped_bars = bars_df
    if not scoped_bars.is_empty() and target_date is not None:
        scoped_bars = scoped_bars.filter(pl.col("trade_date") <= pl.lit(target_date))

    spread_frames: list[pl.DataFrame] = []
    for rec in recipes or []:
        meta_map[rec.symbol] = {
            "symbol": rec.symbol,
            "code": rec.symbol.split(".")[1] if "." in rec.symbol else rec.symbol,
            "name": rec.name,
            "category": rec.category,
            "asset_type": "spread",
            "unit": rec.unit,
            "freq": "D",
            "description": rec.description,
        }
        if not scoped_bars.is_empty():
            sp = compute_spread_series(scoped_bars, rec)
            if not sp.is_empty():
                spread_frames.append(sp)

    if spread_frames:
        all_bars = (
            pl.concat([scoped_bars, *spread_frames], how="vertical_relaxed")
            if not scoped_bars.is_empty()
            else pl.concat(spread_frames, how="vertical_relaxed")
        )
    else:
        all_bars = scoped_bars

    link_counts: dict[str, int] = {}
    for ln in links or []:
        link_counts[ln.commodity_symbol] = link_counts.get(ln.commodity_symbol, 0) + 1

    grouped: dict[str, list[dict[str, Any]]] = {}
    if not all_bars.is_empty():
        for row in all_bars.sort(["symbol", "trade_date"]).iter_rows(named=True):
            grouped.setdefault(row["symbol"], []).append(row)

    results: list[dict[str, Any]] = []
    all_symbols = sorted(set(meta_map.keys()) | set(grouped.keys()))

    for sym in all_symbols:
        m = meta_map.get(sym, {})
        rows = grouped.get(sym, [])
        asset_type = m.get("asset_type") or ("spread" if sym.endswith(".SPREAD") else "spot")

        if not rows:
            results.append(
                {
                    "symbol": sym,
                    "code": m.get("code") or sym,
                    "name": m.get("name") or sym,
                    "category": m.get("category") or "化工",
                    "asset_type": asset_type,
                    "unit": m.get("unit") or "元/吨",
                    "latest_date": None,
                    "latest_price": None,
                    "ref_futures_price": None,
                    "basis": None,
                    "basis_rate": None,
                    "pct_1d": None,
                    "pct_5d": None,
                    "pct_20d": None,
                    "pct_60d": None,
                    "pctile_1y": None,
                    "pctile_3y": None,
                    "streak_days": 0,
                    "high_60d": None,
                    "low_60d": None,
                    "bar_count": 0,
                    "signals": [],
                    "linked_stock_count": link_counts.get(sym, 0),
                    "source": "",
                    "description": m.get("description") or "",
                }
            )
            continue

        prices = [float(r["price"]) for r in rows]
        latest = rows[-1]
        latest_price = prices[-1]
        pct_1d = (
            round(float(latest["pct_chg"]), 2)
            if latest.get("pct_chg") is not None
            else _compute_pct_over_lag(prices, 1)
        )
        pct_5d = _compute_pct_over_lag(prices, 5)
        pct_20d = _compute_pct_over_lag(prices, 20)
        pct_60d = _compute_pct_over_lag(prices, 60)
        pctile_1y = compute_empirical_percentile(prices, 250)
        pctile_3y = compute_empirical_percentile(prices, 750)
        streak_days = _compute_streak_days(prices)
        win60 = prices[-60:]
        high_60d = round(max(win60), 2)
        low_60d = round(min(win60), 2)

        basis = float(latest["basis"]) if latest.get("basis") is not None else None
        basis_rate = float(latest["basis_rate"]) if latest.get("basis_rate") is not None else None
        ref_fut = (
            float(latest["ref_futures_price"])
            if latest.get("ref_futures_price") is not None
            else None
        )

        signals: list[str] = []
        if pctile_3y is not None and pctile_3y <= 25.0 and pct_5d is not None and pct_5d >= 2.0:
            signals.append("底部拐头")
        if len(prices) >= 20 and latest_price >= high_60d - 1e-9:
            signals.append("创60日新高")
        if pct_5d is not None and pct_5d >= 4.0:
            signals.append("周度急涨")
        if basis_rate is not None and basis_rate >= 4.0:
            signals.append("高基差升水")
        elif basis_rate is not None and basis_rate <= -4.0:
            signals.append("深度贴水")
        if asset_type == "spread" and (
            (pct_20d is not None and pct_20d >= 8.0) or streak_days >= 3
        ):
            signals.append("加工费走阔")

        results.append(
            {
                "symbol": sym,
                "code": m.get("code") or (sym.split(".")[1] if "." in sym else sym),
                "name": m.get("name") or sym,
                "category": m.get("category") or "化工",
                "asset_type": asset_type,
                "unit": m.get("unit") or "元/吨",
                "latest_date": latest["trade_date"].isoformat(),
                "latest_price": round(latest_price, 2),
                "ref_futures_price": round(ref_fut, 2) if ref_fut is not None else None,
                "basis": round(basis, 2) if basis is not None else None,
                "basis_rate": round(basis_rate, 2) if basis_rate is not None else None,
                "pct_1d": pct_1d,
                "pct_5d": pct_5d,
                "pct_20d": pct_20d,
                "pct_60d": pct_60d,
                "pctile_1y": pctile_1y,
                "pctile_3y": pctile_3y,
                "streak_days": streak_days,
                "high_60d": high_60d,
                "low_60d": low_60d,
                "bar_count": len(rows),
                "signals": signals,
                "linked_stock_count": link_counts.get(sym, 0),
                "source": str(latest.get("source") or ""),
                "description": m.get("description") or "",
            }
        )

    # 排序：有行情数据的品种优先（按异动信号数与20日涨幅降序），无数据品种置底 / Sort: items with bars first (spreads/commodities with signals & higher 20D pct), empty at bottom
    results.sort(
        key=lambda x: (
            0 if x["bar_count"] > 0 else 1,
            -len(x["signals"]),
            -(x["pct_20d"] if x["pct_20d"] is not None else -9999.0),
            x["symbol"],
        )
    )
    return results


def attach_commodity_features_asof(
    stock_bars_df: pl.DataFrame,
    commodity_bars_df: pl.DataFrame | None,
    links_df: pl.DataFrame | None,
    commodities_meta_df: pl.DataFrame | None = None,
    lookback_days: int = 20,
    max_tolerance_days: int = 15,
) -> pl.DataFrame:
    """严格向后as-of连接，将主关联大宗商品因子附加到股票行情上 / Strictly backward-looking as-of join attaching primary linked commodity factors to stock bars.

    零未来函数保证：每个股票交易日仅可见 trade_date <= 当天 的商品观测值。
    Zero lookahead guarantee: only commodity observations with commodity.trade_date <= stock.trade_date
    are ever visible at each stock trading day.
    """
    empty_cols = [
        pl.lit(None).cast(pl.Utf8).alias("linked_commodity_symbol"),
        pl.lit(None).cast(pl.Utf8).alias("linked_commodity_name"),
        pl.lit(None).cast(pl.Float64).alias("comm_price"),
        pl.lit(None).cast(pl.Float64).alias("comm_pct_5d"),
        pl.lit(None).cast(pl.Float64).alias("comm_pct_lookback"),
        pl.lit(None).cast(pl.Float64).alias("comm_pctile_1y"),
    ]
    if (
        stock_bars_df.is_empty()
        or commodity_bars_df is None
        or commodity_bars_df.is_empty()
        or links_df is None
        or links_df.is_empty()
    ):
        return stock_bars_df.with_columns(empty_cols)

    # 为每只股票选择主关联大宗商品（优先产品角色且权重最高）/ Select primary product link per stock (product role preferred, highest weight)
    product_links = links_df.filter(
        (pl.col("role") == "product") & (pl.col("direction") == "positive")
    )
    if product_links.is_empty():
        return stock_bars_df.with_columns(empty_cols)

    primary_links = (
        product_links.sort(["stock_symbol", "weight"], descending=[False, True])
        .unique(subset=["stock_symbol"], keep="first")
        .select(
            [
                pl.col("stock_symbol").alias("symbol"),
                pl.col("commodity_symbol").alias("linked_commodity_symbol"),
            ]
        )
    )

    if commodities_meta_df is not None and not commodities_meta_df.is_empty():
        name_map = commodities_meta_df.select(
            [
                pl.col("symbol").alias("linked_commodity_symbol"),
                pl.col("name").alias("linked_commodity_name"),
            ]
        ).unique(subset=["linked_commodity_symbol"])
        primary_links = primary_links.join(name_map, on="linked_commodity_symbol", how="left")
    else:
        primary_links = primary_links.with_columns(
            pl.col("linked_commodity_symbol").alias("linked_commodity_name")
        )

    # 纯因果向后滚动商品序列特征（严禁负向偏移）/ Purely causal trailing features on commodity series (NO negative shifts)
    lb = max(1, int(lookback_days))
    comm_feat = (
        commodity_bars_df.sort(["symbol", "trade_date"])
        .with_columns(
            [
                pl.col("price").shift(5).over("symbol").alias("_p_lag5"),
                pl.col("price").shift(lb).over("symbol").alias("_p_lag_lb"),
                pl.col("price").rolling_min(window_size=250, min_samples=5).over("symbol").alias("_rmin_1y"),
                pl.col("price").rolling_max(window_size=250, min_samples=5).over("symbol").alias("_rmax_1y"),
            ]
        )
        .with_columns(
            [
                pl.when(pl.col("_p_lag5") > 0)
                .then(((pl.col("price") / pl.col("_p_lag5") - 1.0) * 100.0).round(2))
                .otherwise(None)
                .alias("comm_pct_5d"),
                pl.when(pl.col("_p_lag_lb") > 0)
                .then(((pl.col("price") / pl.col("_p_lag_lb") - 1.0) * 100.0).round(2))
                .otherwise(None)
                .alias("comm_pct_lookback"),
                pl.when((pl.col("_rmax_1y") - pl.col("_rmin_1y")) > 1e-6)
                .then(
                    (
                        (pl.col("price") - pl.col("_rmin_1y"))
                        / (pl.col("_rmax_1y") - pl.col("_rmin_1y"))
                        * 100.0
                    ).round(1)
                )
                .otherwise(50.0)
                .alias("comm_pctile_1y"),
            ]
        )
        .select(
            [
                pl.col("symbol").alias("linked_commodity_symbol"),
                pl.col("trade_date"),
                pl.col("price").alias("comm_price"),
                pl.col("comm_pct_5d"),
                pl.col("comm_pct_lookback"),
                pl.col("comm_pctile_1y"),
            ]
        )
        .sort("trade_date")
    )

    with_link = stock_bars_df.join(primary_links, on="symbol", how="left")
    linked_rows = with_link.filter(pl.col("linked_commodity_symbol").is_not_null()).sort("trade_date")
    unlinked_rows = with_link.filter(pl.col("linked_commodity_symbol").is_null()).with_columns(
        [
            pl.lit(None).cast(pl.Float64).alias("comm_price"),
            pl.lit(None).cast(pl.Float64).alias("comm_pct_5d"),
            pl.lit(None).cast(pl.Float64).alias("comm_pct_lookback"),
            pl.lit(None).cast(pl.Float64).alias("comm_pctile_1y"),
        ]
    )

    if linked_rows.is_empty():
        return unlinked_rows.sort(["symbol", "trade_date"])

    joined = linked_rows.join_asof(
        comm_feat,
        on="trade_date",
        by="linked_commodity_symbol",
        strategy="backward",
        tolerance=f"{max_tolerance_days}d",
        check_sortedness=False,
    )
    if unlinked_rows.is_empty():
        return joined.sort(["symbol", "trade_date"])
    return pl.concat(
        [joined, unlinked_rows.select(joined.columns)], how="vertical"
    ).sort(["symbol", "trade_date"])
