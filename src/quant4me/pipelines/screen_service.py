"""
统一策略选股扫描服务 / Unified strategy stock screening service.

负责加载行情、多周期重采样、股票池过滤、执行策略扫描并记录运行历史 /
Handles bar loading, multi-period resampling, universe filtering, strategy scanning, and run history recording.
"""

from __future__ import annotations

import datetime as dt
import json
import time
import uuid
from typing import Any

import polars as pl

from quant4me.core.models import (
    KlinePeriod,
    ScreenResponse,
    SignalHit,
    UniverseConfig,
    normalize_symbol,
)
from quant4me.core.resample import period_bucket_start, resample_stock_bars_df
from quant4me.evaluator.signal_evaluator import attach_market_sentiment_getter
from quant4me.storage.repository import MarketRepository
from quant4me.strategies.registry import get_strategy_cls
from quant4me.universe.filter import (
    apply_universe_filter,
    attach_stock_meta,
    count_candidates_on_date,
)


class ScreeningService:
    """使用统一策略插件引擎执行单日或区间选股扫描 / Executes single-date or date-range stock screening using the unified strategy plugin engine."""

    def __init__(self, repo: MarketRepository) -> None:
        """初始化选股服务并绑定行情数据仓库 / Initialize screening service with a market repository."""
        self.repo = repo

    def run_screen(
        self,
        strategy_id: str,
        params_dict: dict[str, Any] | None = None,
        universe_dict: dict[str, Any] | None = None,
        target_date: str | None = None,
        start_date: str | None = None,
        end_date: str | None = None,
        symbols: list[str] | None = None,
        limit: int = 1000,
        period: KlinePeriod | None = None,
    ) -> ScreenResponse:
        """执行指定策略在单日或日期区间内的选股扫描并返回命中结果 / Run single-date or date-range screening for the specified strategy and return hits."""
        t0 = time.perf_counter()
        eff_strategy_id = strategy_id
        eff_params_dict = params_dict or {}
        eff_universe_dict = universe_dict or {}

        strategy_cls = get_strategy_cls(eff_strategy_id)
        strategy = strategy_cls()
        params = strategy_cls.ParamModel.model_validate(eff_params_dict)
        universe = UniverseConfig.model_validate(eff_universe_dict)
        eff_period: KlinePeriod = period or universe.period or "day"

        latest_str = self.repo.get_latest_trade_date()
        if start_date:
            eff_end_str = end_date or target_date or latest_str
            if not eff_end_str:
                return ScreenResponse(
                    strategy_id=eff_strategy_id,
                    strategy_name=strategy_cls.display_name,
                    target_date="",
                    start_date=start_date,
                    end_date="",
                    period=eff_period,
                    total_candidates=0,
                    hit_count=0,
                    elapsed_ms=round((time.perf_counter() - t0) * 1000, 2),
                    hits=[],
                )
            eff_start = dt.date.fromisoformat(start_date)
            eff_end = dt.date.fromisoformat(eff_end_str)
            if eff_start > eff_end:
                raise ValueError("扫描起始日不能晚于截止日")
            match_start = eff_start
        else:
            eff_end_str = target_date or end_date or latest_str
            if not eff_end_str:
                return ScreenResponse(
                    strategy_id=eff_strategy_id,
                    strategy_name=strategy_cls.display_name,
                    target_date="",
                    period=eff_period,
                    total_candidates=0,
                    hit_count=0,
                    elapsed_ms=round((time.perf_counter() - t0) * 1000, 2),
                    hits=[],
                )
            eff_end = dt.date.fromisoformat(eff_end_str)
            eff_start = eff_end
            match_start = period_bucket_start(eff_end, eff_period)

        norm_syms = (
            [normalize_symbol(s) for s in symbols if s and s.strip()]
            if symbols
            else None
        )
        if norm_syms == []:
            norm_syms = None

        if eff_period == "day":
            lookback_start: dt.date | None = eff_start - dt.timedelta(days=400)
        elif eff_period == "week":
            lookback_start = match_start - dt.timedelta(days=1200)
        else:
            lookback_start = None

        bars_df = self.repo.load_bars(
            start_date=lookback_start, end_date=eff_end, symbols=norm_syms
        )
        if eff_period != "day" and not bars_df.is_empty():
            bars_df = resample_stock_bars_df(bars_df, period=eff_period)

        stocks_df = self.repo.load_stocks()

        if bars_df.is_empty():
            return ScreenResponse(
                strategy_id=eff_strategy_id,
                strategy_name=strategy_cls.display_name,
                target_date=eff_end.isoformat(),
                start_date=eff_start.isoformat(),
                end_date=eff_end.isoformat(),
                period=eff_period,
                total_candidates=0,
                hit_count=0,
                elapsed_ms=round((time.perf_counter() - t0) * 1000, 2),
                hits=[],
            )

        meta_bars = attach_stock_meta(bars_df, stocks_df)
        filtered_universe = apply_universe_filter(meta_bars, universe)
        if not start_date and eff_period == "day":
            total_candidates = count_candidates_on_date(
                filtered_universe, eff_end, exclude_suspended=universe.exclude_suspended
            )
        else:
            win_df = filtered_universe.filter(
                (pl.col("trade_date") >= pl.lit(match_start))
                & (pl.col("trade_date") <= pl.lit(eff_end))
            )
            if universe.exclude_suspended:
                win_df = win_df.filter((~pl.col("is_suspended")) & (pl.col("volume") > 0))
            total_candidates = (
                win_df.select("symbol").n_unique() if not win_df.is_empty() else 0
            )

        context = attach_market_sentiment_getter(
            self.repo, self.repo.build_strategy_context()
        )
        signals_df = strategy.run_scan(
            bars_df=bars_df,
            stocks_df=stocks_df,
            params=params,
            universe=universe,
            context=context,
        )

        range_hits = (
            signals_df.filter(
                (pl.col("trade_date") >= pl.lit(match_start))
                & (pl.col("trade_date") <= pl.lit(eff_end))
            ).sort(
                ["trade_date", "score", "volume_ratio", "pct_chg"],
                descending=[True, True, True, True],
            )
            if not signals_df.is_empty()
            else signals_df
        )

        total_hit_count = range_hits.height
        hits = [
            SignalHit(
                symbol=r["symbol"],
                code=r["code"],
                name=r["name"],
                board=r["board"],
                is_st=bool(r["is_st"]),
                trade_date=r["trade_date"].isoformat(),
                close=round(float(r["close"]), 2),
                pct_chg=round(float(r["pct_chg"]), 2),
                volume=round(float(r["volume"]), 2),
                amount=round(float(r["amount"]), 2),
                turnover=round(float(r["turnover"]), 2),
                strategy_id=eff_strategy_id,
                matched_rule=str(r.get("matched_rule") or ""),
                anchor_date=(
                    r["anchor_date"].isoformat()
                    if hasattr(r.get("anchor_date"), "isoformat")
                    else str(r.get("anchor_date") or r["trade_date"].isoformat())
                ),
                offset_days=int(r.get("offset_days") or 0),
                anchor_volume=round(float(r.get("anchor_volume") or 0.0), 2),
                trigger_volume=round(float(r.get("trigger_volume") or 0.0), 2),
                volume_ratio=round(float(r.get("volume_ratio") or 0.0), 2),
                score=round(float(r.get("score") or 0.0), 2),
            )
            for r in range_hits.head(limit).iter_rows(named=True)
        ]

        self.repo.record_screen_run(
            run_id=uuid.uuid4().hex[:12],
            strategy_id=eff_strategy_id,
            target_date=(
                eff_end.isoformat()
                if eff_start == eff_end
                else f"{eff_start.isoformat()}~{eff_end.isoformat()}"
            ),
            hit_count=total_hit_count,
            params_json=json.dumps(
                {
                    "params": params.model_dump(),
                    "universe": universe.model_dump(),
                    "symbols": norm_syms or [],
                },
                ensure_ascii=False,
            ),
        )

        return ScreenResponse(
            strategy_id=eff_strategy_id,
            strategy_name=strategy_cls.display_name,
            target_date=eff_end.isoformat(),
            start_date=eff_start.isoformat(),
            end_date=eff_end.isoformat(),
            period=eff_period,
            total_candidates=total_candidates,
            hit_count=total_hit_count,
            elapsed_ms=round((time.perf_counter() - t0) * 1000, 2),
            hits=hits,
        )
