"""策略历史信号扫描、未来 N 日收益统计与个股 K 线信号检视模块 / Historical signal scanning, forward-return evaluation, and K-line signal inspection module."""

from __future__ import annotations

import datetime as dt
import statistics
import time
from typing import Any

import polars as pl

from quant4me.core.models import (
    ALL_BOARDS,
    EvaluateResponse,
    HistoricalSignalRecord,
    HorizonStat,
    KlinePeriod,
    MonthlySignalCount,
    StrategyContext,
    UniverseConfig,
    normalize_symbol,
)
from quant4me.core.resample import resample_stock_bars_df
from quant4me.factors.sentiment import compute_market_sentiment_daily
from quant4me.storage.repository import MarketRepository
from quant4me.strategies.base import BaseStrategy
from quant4me.strategies.registry import get_strategy_cls

HORIZONS = (1, 3, 5, 10)


def attach_market_sentiment_getter(
    repo: MarketRepository, context: StrategyContext
) -> StrategyContext:
    """为 StrategyContext 挂载基于文件修改时间缓存的全市场情绪懒加载器 / Attach a lazy mtime-cached full-market sentiment loader onto StrategyContext."""

    def _load() -> pl.DataFrame:
        """按 bars.parquet mtime 缓存或重算全市场每日情绪指标 / Load cached or compute daily market sentiment keyed by bars.parquet mtime."""
        mtime = repo.bars_mtime_ns()
        cached = repo._runtime_cache.get("market_sentiment")
        if cached is not None and cached[0] == mtime:
            return cached[1]
        full_bars = repo.load_bars()
        sent = (
            compute_market_sentiment_daily(full_bars)
            if full_bars.is_empty()
            else compute_market_sentiment_daily(full_bars, repo.load_stocks())
        )
        repo._runtime_cache["market_sentiment"] = (mtime, sent)
        return sent

    context.market_sentiment_getter = _load
    return context


def _compute_forward_returns(bars_df: pl.DataFrame) -> pl.DataFrame:
    """在有效交易日上计算未来 T+1/3/5/10 持有期百分比收益 / Compute forward T+1/3/5/10 percentage returns on active trading bars."""
    if bars_df.is_empty():
        return pl.DataFrame()
    return (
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


def _rows_to_signal_records(df: pl.DataFrame) -> list[HistoricalSignalRecord]:
    """将 Polars 信号结果行转换为 HistoricalSignalRecord 列表 / Convert Polars signal rows into a list of HistoricalSignalRecord."""
    return [
        HistoricalSignalRecord(
            symbol=r["symbol"],
            code=r["code"],
            name=r["name"],
            board=r["board"],
            trade_date=r["trade_date"].isoformat(),
            anchor_date=(
                r["anchor_date"].isoformat()
                if hasattr(r.get("anchor_date"), "isoformat")
                else str(r.get("anchor_date") or r["trade_date"].isoformat())
            ),
            offset_days=int(r.get("offset_days") or 0),
            matched_rule=str(r.get("matched_rule") or ""),
            close=round(float(r["close"]), 2),
            pct_chg=round(float(r["pct_chg"]), 2),
            volume_ratio=round(float(r.get("volume_ratio") or 0.0), 2),
            anchor_volume=round(float(r.get("anchor_volume") or 0.0), 2),
            trigger_volume=round(float(r.get("trigger_volume") or 0.0), 2),
            fwd_ret_1=float(r["fwd_ret_1"]) if r.get("fwd_ret_1") is not None else None,
            fwd_ret_3=float(r["fwd_ret_3"]) if r.get("fwd_ret_3") is not None else None,
            fwd_ret_5=float(r["fwd_ret_5"]) if r.get("fwd_ret_5") is not None else None,
            fwd_ret_10=float(r["fwd_ret_10"]) if r.get("fwd_ret_10") is not None else None,
            score=round(float(r.get("score") or 0.0), 2),
        )
        for r in df.iter_rows(named=True)
    ]


class SignalEvaluator:
    """历史信号扫描器、未来收益统计评估器与个股多信号 K 线检视器 / Historical signal scanner, forward-return evaluator, and multi-signal K-line inspector."""

    def __init__(self, repo: MarketRepository) -> None:
        """初始化信号评估器 / Initialize the signal evaluator."""
        self.repo = repo

    def evaluate(
        self,
        strategy_id: str,
        params_dict: dict,
        universe_config: UniverseConfig,
        start_date: str | None = None,
        end_date: str | None = None,
        symbols: list[str] | None = None,
        limit: int = 500,
        period: KlinePeriod | None = None,
        strategy_cls: type[BaseStrategy] | None = None,
    ) -> EvaluateResponse:
        """在历史区间内运行策略扫描并统计各持有期胜率与收益分布 / Scan historical signals over a date range and compute horizon win-rate and return stats."""
        t0 = time.perf_counter()
        eff_cls = strategy_cls or get_strategy_cls(strategy_id)
        strategy = eff_cls()
        params = eff_cls.ParamModel.model_validate(params_dict or {})
        eff_period: KlinePeriod = period or universe_config.period or "day"

        norm_syms = (
            [normalize_symbol(s) for s in symbols if s and s.strip()]
            if symbols
            else None
        )
        if norm_syms == []:
            norm_syms = None

        bars_df = self.repo.load_bars(symbols=norm_syms)
        if eff_period != "day" and not bars_df.is_empty():
            bars_df = resample_stock_bars_df(bars_df, period=eff_period)

        stocks_df = self.repo.load_stocks()
        if bars_df.is_empty():
            return EvaluateResponse(
                strategy_id=strategy_id,
                strategy_name=eff_cls.display_name,
                start_date=start_date or "",
                end_date=end_date or "",
                period=eff_period,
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

        active = _compute_forward_returns(bars_df)

        context = attach_market_sentiment_getter(
            self.repo, self.repo.build_strategy_context()
        )
        signals_df = strategy.run_scan(
            bars_df=bars_df,
            stocks_df=stocks_df,
            params=params,
            universe=universe_config,
            context=context,
        )

        if not signals_df.is_empty():
            signals_df = signals_df.filter(
                (pl.col("trade_date") >= pl.lit(eff_start))
                & (pl.col("trade_date") <= pl.lit(eff_end))
            )

        if signals_df.is_empty():
            return EvaluateResponse(
                strategy_id=strategy_id,
                strategy_name=eff_cls.display_name,
                start_date=eff_start.isoformat(),
                end_date=eff_end.isoformat(),
                period=eff_period,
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

        recent_df = enriched.sort(
            ["trade_date", "score", "volume_ratio"], descending=[True, True, True]
        ).head(limit)
        recent_signals = _rows_to_signal_records(recent_df)

        return EvaluateResponse(
            strategy_id=strategy_id,
            strategy_name=eff_cls.display_name,
            start_date=eff_start.isoformat(),
            end_date=eff_end.isoformat(),
            period=eff_period,
            total_signals=enriched.height,
            elapsed_ms=round((time.perf_counter() - t0) * 1000, 2),
            horizon_stats=horizon_stats,
            monthly_counts=monthly_counts,
            recent_signals=recent_signals,
        )

    def inspect_stock_signals_kline(
        self,
        symbol: str,
        strategy_id: str,
        params_dict: dict[str, Any] | None = None,
        universe_dict: dict[str, Any] | None = None,
        start_date: str | None = None,
        end_date: str | None = None,
        center_date: str | None = None,
        limit: int = 2500,
        adjust: str = "none",
        period: KlinePeriod | None = None,
        strategy_cls: type[BaseStrategy] | None = None,
    ) -> dict[str, Any]:
        """返回单只标的在可视日期区间内的 K 线数据及全部命中信号 / Return K-line bars and ALL strategy signals within the visible date interval."""
        norm = normalize_symbol(symbol)
        eff_cls = strategy_cls or get_strategy_cls(strategy_id)
        strategy = eff_cls()
        params = eff_cls.ParamModel.model_validate(params_dict or {})
        eff_period: KlinePeriod = period or (universe_dict or {}).get("period") or "day"

        kline = self.repo.get_stock_kline(
            symbol=norm,
            start_date=start_date,
            end_date=end_date,
            center_date=center_date,
            limit=limit,
            adjust=adjust,
            period=eff_period,
        )
        if not kline["bars"]:
            return {
                **kline,
                "strategy_id": strategy_id,
                "strategy_name": eff_cls.display_name,
                "start_date": start_date or "",
                "end_date": end_date or "",
                "signal_count": 0,
                "signals": [],
            }

        vis_start = dt.date.fromisoformat(kline["bars"][0]["trade_date"])
        vis_end = dt.date.fromisoformat(kline["bars"][-1]["trade_date"])

        raw_bars = self.repo.load_bars(symbols=[norm])
        eff_adjust = "qfq" if adjust == "qfq" else "none"
        eval_bars = (
            resample_stock_bars_df(raw_bars, period=eff_period, adjust=eff_adjust)
            if eff_period != "day"
            else raw_bars
        )
        stock_meta = self.repo.load_stocks().filter(pl.col("symbol") == norm)
        single_universe = UniverseConfig(
            exclude_suspended=bool((universe_dict or {}).get("exclude_suspended", True)),
            exclude_st=False,
            min_listed_days=0,
            boards=[*ALL_BOARDS, "other"],
            period=eff_period,
        )

        active = _compute_forward_returns(eval_bars)
        context = attach_market_sentiment_getter(
            self.repo, self.repo.build_strategy_context()
        )
        signals_df = strategy.run_scan(
            bars_df=eval_bars,
            stocks_df=stock_meta,
            params=params,
            universe=single_universe,
            context=context,
        )

        signals: list[dict[str, Any]] = []
        if not signals_df.is_empty():
            scoped = signals_df.filter(
                (pl.col("trade_date") >= pl.lit(vis_start))
                & (pl.col("trade_date") <= pl.lit(vis_end))
            )
            if not scoped.is_empty():
                enriched = scoped.join(active, on=["symbol", "trade_date"], how="left").sort(
                    "trade_date"
                )
                signals = [rec.model_dump() for rec in _rows_to_signal_records(enriched)]

        return {
            **kline,
            "strategy_id": strategy_id,
            "strategy_name": eff_cls.display_name,
            "start_date": vis_start.isoformat(),
            "end_date": vis_end.isoformat(),
            "signal_count": len(signals),
            "signals": signals,
        }
