from __future__ import annotations

import datetime as dt
import statistics
import time

import polars as pl

from quant4me.core.models import (
    EvaluateResponse,
    HistoricalSignalRecord,
    HorizonStat,
    MonthlySignalCount,
    UniverseConfig,
)
from quant4me.storage.repository import MarketRepository
from quant4me.strategies.registry import get_strategy_cls

HORIZONS = (1, 3, 5, 10)


class SignalEvaluator:
    """Historical signal scanner & forward-return evaluator."""

    def __init__(self, repo: MarketRepository) -> None:
        self.repo = repo

    def evaluate(
        self,
        strategy_id: str,
        params_dict: dict,
        universe_config: UniverseConfig,
        start_date: str | None = None,
        end_date: str | None = None,
    ) -> EvaluateResponse:
        t0 = time.perf_counter()
        strategy_cls = get_strategy_cls(strategy_id)
        strategy = strategy_cls()
        params = strategy_cls.ParamModel.model_validate(params_dict or {})

        bars_df = self.repo.load_bars()
        stocks_df = self.repo.load_stocks()
        if bars_df.is_empty():
            return EvaluateResponse(
                strategy_id=strategy_id,
                strategy_name=strategy_cls.display_name,
                start_date=start_date or "",
                end_date=end_date or "",
                total_signals=0,
                elapsed_ms=round((time.perf_counter() - t0) * 1000, 2),
                horizon_stats=[],
                monthly_counts=[],
                recent_signals=[],
            )

        min_dt = bars_df["trade_date"].min()
        max_dt = bars_df["trade_date"].max()
        eff_start = dt.date.fromisoformat(start_date) if start_date else min_dt
        eff_end = dt.date.fromisoformat(end_date) if end_date else max_dt

        # Compute forward returns on active trading bars prior to filtering signals
        active = (
            bars_df.filter((~pl.col("is_suspended")) & (pl.col("volume") > 0))
            .sort(["symbol", "trade_date"])
            .with_columns(
                [
                    (
                        (pl.col("close").shift(-h).over("symbol") / pl.col("close") - 1.0)
                        * 100.0
                    )
                    .round(2)
                    .alias(f"fwd_ret_{h}")
                    for h in HORIZONS
                ]
            )
            .select(["symbol", "trade_date", *[f"fwd_ret_{h}" for h in HORIZONS]])
        )

        signals_df = strategy.scan_signals_df(
            bars_df=bars_df,
            stocks_df=stocks_df,
            params=params,
            universe=universe_config,
        )

        if not signals_df.is_empty():
            signals_df = signals_df.filter(
                (pl.col("trade_date") >= pl.lit(eff_start))
                & (pl.col("trade_date") <= pl.lit(eff_end))
            )

        if signals_df.is_empty():
            return EvaluateResponse(
                strategy_id=strategy_id,
                strategy_name=strategy_cls.display_name,
                start_date=eff_start.isoformat(),
                end_date=eff_end.isoformat(),
                total_signals=0,
                elapsed_ms=round((time.perf_counter() - t0) * 1000, 2),
                horizon_stats=[
                    HorizonStat(
                        horizon=f"T+{h}",
                        days=h,
                        sample_count=0,
                        win_rate=0.0,
                        avg_return=0.0,
                        median_return=0.0,
                        avg_win=0.0,
                        avg_loss=0.0,
                        max_return=0.0,
                        min_return=0.0,
                    )
                    for h in HORIZONS
                ],
                monthly_counts=[],
                recent_signals=[],
            )

        enriched = signals_df.join(active, on=["symbol", "trade_date"], how="left")

        horizon_stats: list[HorizonStat] = []
        for h in HORIZONS:
            col = f"fwd_ret_{h}"
            vals = [float(v) for v in enriched[col].drop_nulls().to_list()]
            if not vals:
                horizon_stats.append(
                    HorizonStat(
                        horizon=f"T+{h}",
                        days=h,
                        sample_count=0,
                        win_rate=0.0,
                        avg_return=0.0,
                        median_return=0.0,
                        avg_win=0.0,
                        avg_loss=0.0,
                        max_return=0.0,
                        min_return=0.0,
                    )
                )
                continue
            wins = [v for v in vals if v > 0]
            losses = [v for v in vals if v <= 0]
            horizon_stats.append(
                HorizonStat(
                    horizon=f"T+{h}",
                    days=h,
                    sample_count=len(vals),
                    win_rate=round(len(wins) / len(vals) * 100.0, 2),
                    avg_return=round(sum(vals) / len(vals), 2),
                    median_return=round(statistics.median(vals), 2),
                    avg_win=round(sum(wins) / len(wins), 2) if wins else 0.0,
                    avg_loss=round(sum(losses) / len(losses), 2) if losses else 0.0,
                    max_return=round(max(vals), 2),
                    min_return=round(min(vals), 2),
                )
            )

        monthly_df = (
            enriched.with_columns(pl.col("trade_date").dt.strftime("%Y-%m").alias("month"))
            .group_by("month")
            .len()
            .sort("month")
        )
        monthly_counts = [
            MonthlySignalCount(month=r["month"], count=int(r["len"]))
            for r in monthly_df.iter_rows(named=True)
        ]

        recent_df = enriched.sort(["trade_date", "volume_ratio"], descending=[True, True]).head(200)
        recent_signals = [
            HistoricalSignalRecord(
                symbol=r["symbol"],
                code=r["code"],
                name=r["name"],
                board=r["board"],
                trade_date=r["trade_date"].isoformat(),
                anchor_date=r["anchor_date"].isoformat(),
                offset_days=int(r["offset_days"]),
                matched_rule=r["matched_rule"],
                close=round(float(r["close"]), 2),
                pct_chg=round(float(r["pct_chg"]), 2),
                volume_ratio=round(float(r["volume_ratio"]), 2),
                fwd_ret_1=float(r["fwd_ret_1"]) if r["fwd_ret_1"] is not None else None,
                fwd_ret_3=float(r["fwd_ret_3"]) if r["fwd_ret_3"] is not None else None,
                fwd_ret_5=float(r["fwd_ret_5"]) if r["fwd_ret_5"] is not None else None,
                fwd_ret_10=float(r["fwd_ret_10"]) if r["fwd_ret_10"] is not None else None,
            )
            for r in recent_df.iter_rows(named=True)
        ]

        return EvaluateResponse(
            strategy_id=strategy_id,
            strategy_name=strategy_cls.display_name,
            start_date=eff_start.isoformat(),
            end_date=eff_end.isoformat(),
            total_signals=enriched.height,
            elapsed_ms=round((time.perf_counter() - t0) * 1000, 2),
            horizon_stats=horizon_stats,
            monthly_counts=monthly_counts,
            recent_signals=recent_signals,
        )
