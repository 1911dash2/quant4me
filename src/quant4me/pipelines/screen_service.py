from __future__ import annotations

import datetime as dt
import json
import time
import uuid
from typing import Any

import polars as pl
import yaml

from quant4me.core.models import ScreenResponse, SignalHit, UniverseConfig
from quant4me.storage.repository import MarketRepository
from quant4me.strategies.registry import get_strategy_cls
from quant4me.universe.filter import (
    apply_universe_filter,
    attach_stock_meta,
    count_candidates_on_date,
)


class ScreeningService:
    """Executes single-date stock screening using the unified strategy plugin engine."""

    def __init__(self, repo: MarketRepository) -> None:
        self.repo = repo

    def run_screen(
        self,
        strategy_id: str,
        params_dict: dict[str, Any] | None = None,
        universe_dict: dict[str, Any] | None = None,
        target_date: str | None = None,
        yaml_override: str | None = None,
    ) -> ScreenResponse:
        t0 = time.perf_counter()
        eff_strategy_id = strategy_id
        eff_params_dict = params_dict or {}
        eff_universe_dict = universe_dict or {}

        if yaml_override and yaml_override.strip():
            parsed = yaml.safe_load(yaml_override) or {}
            eff_strategy_id = parsed.get("strategy_id") or eff_strategy_id
            if "params" in parsed and isinstance(parsed["params"], dict):
                eff_params_dict = parsed["params"]
            if "universe" in parsed and isinstance(parsed["universe"], dict):
                eff_universe_dict = parsed["universe"]

        strategy_cls = get_strategy_cls(eff_strategy_id)
        strategy = strategy_cls()
        params = strategy_cls.ParamModel.model_validate(eff_params_dict)
        universe = UniverseConfig.model_validate(eff_universe_dict)

        eff_date_str = target_date or self.repo.get_latest_trade_date()
        if not eff_date_str:
            return ScreenResponse(
                strategy_id=eff_strategy_id,
                strategy_name=strategy_cls.display_name,
                target_date="",
                total_candidates=0,
                hit_count=0,
                elapsed_ms=round((time.perf_counter() - t0) * 1000, 2),
                hits=[],
            )

        target_dt = dt.date.fromisoformat(eff_date_str)
        lookback_start = target_dt - dt.timedelta(days=200)
        bars_df = self.repo.load_bars(start_date=lookback_start, end_date=target_dt)
        stocks_df = self.repo.load_stocks()

        if bars_df.is_empty():
            return ScreenResponse(
                strategy_id=eff_strategy_id,
                strategy_name=strategy_cls.display_name,
                target_date=eff_date_str,
                total_candidates=0,
                hit_count=0,
                elapsed_ms=round((time.perf_counter() - t0) * 1000, 2),
                hits=[],
            )

        meta_bars = attach_stock_meta(bars_df, stocks_df)
        filtered_universe = apply_universe_filter(meta_bars, universe)
        total_candidates = count_candidates_on_date(
            filtered_universe, target_dt, exclude_suspended=universe.exclude_suspended
        )

        signals_df = strategy.scan_signals_df(
            bars_df=bars_df,
            stocks_df=stocks_df,
            params=params,
            universe=universe,
        )

        day_hits = (
            signals_df.filter(pl.col("trade_date") == pl.lit(target_dt))
            .sort(["volume_ratio", "pct_chg"], descending=[True, True])
            if not signals_df.is_empty()
            else signals_df
        )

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
                matched_rule=r["matched_rule"],
                anchor_date=r["anchor_date"].isoformat(),
                offset_days=int(r["offset_days"]),
                anchor_volume=round(float(r["anchor_volume"]), 2),
                trigger_volume=round(float(r["trigger_volume"]), 2),
                volume_ratio=round(float(r["volume_ratio"]), 2),
            )
            for r in day_hits.iter_rows(named=True)
        ]

        self.repo.record_screen_run(
            run_id=uuid.uuid4().hex[:12],
            strategy_id=eff_strategy_id,
            target_date=eff_date_str,
            hit_count=len(hits),
            params_json=json.dumps(
                {"params": params.model_dump(), "universe": universe.model_dump()},
                ensure_ascii=False,
            ),
        )

        return ScreenResponse(
            strategy_id=eff_strategy_id,
            strategy_name=strategy_cls.display_name,
            target_date=eff_date_str,
            total_candidates=total_candidates,
            hit_count=len(hits),
            elapsed_ms=round((time.perf_counter() - t0) * 1000, 2),
            hits=hits,
        )
