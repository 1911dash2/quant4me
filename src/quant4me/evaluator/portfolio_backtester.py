"""A 股组合回测引擎（T+1 开盘买入、涨跌停/停牌校验、手续费与基准对比） / A-share portfolio backtester (T+1 open entry, limit/suspend checks, fees, and benchmark comparison)."""

from __future__ import annotations

import datetime as dt
import math
import statistics
import time
from dataclasses import dataclass
from typing import Any

import polars as pl

from quant4me.core.models import (
    BacktestConfig,
    BacktestCurvePoint,
    BacktestMetrics,
    BacktestResponse,
    BacktestTradeRecord,
    UniverseConfig,
    normalize_symbol,
)
from quant4me.core.resample import resample_stock_bars_df
from quant4me.evaluator.signal_evaluator import attach_market_sentiment_getter
from quant4me.storage.repository import MarketRepository
from quant4me.strategies.base import BaseStrategy
from quant4me.strategies.registry import get_strategy_cls


def _board_limit_pct(board: str, is_st: bool) -> float:
    """返回对应板块与 ST 状态的涨跌停判定阈值（百分比） / Return the daily price-limit threshold (%) for a board and ST status."""
    if is_st:
        return 4.85
    if board in {"chinext", "star"}:
        return 19.8
    if board == "bse":
        return 29.5
    return 9.8


@dataclass
class _OpenPosition:
    """回测持仓跟踪状态 / Internal open position state tracked during backtest."""

    symbol: str
    code: str
    name: str
    board: str
    is_st: bool
    signal_date: dt.date
    entry_date: dt.date
    entry_price: float
    shares: float
    cost_basis: float
    hold_days: int = 0
    last_price: float = 0.0


class PortfolioBacktester:
    """次日开盘买入组合回测模拟器（含手续费、滑点、止盈止损与基准对比） / Next-day-open portfolio simulator with fees, slippage, stop-loss/take-profit, and benchmark comparison."""

    def __init__(self, repo: MarketRepository) -> None:
        """初始化组合回测器 / Initialize the portfolio backtester."""
        self.repo = repo

    def run(
        self,
        strategy_id: str,
        params_dict: dict[str, Any] | None,
        universe_config: UniverseConfig,
        config: BacktestConfig | None = None,
        start_date: str | None = None,
        end_date: str | None = None,
        symbols: list[str] | None = None,
        strategy_cls: type[BaseStrategy] | None = None,
    ) -> BacktestResponse:
        """执行指定策略在区间内的组合回测并返回净值曲线与交易明细 / Run portfolio backtest for a strategy over the date range and return equity curve and trades."""
        t0 = time.perf_counter()
        cfg = config or BacktestConfig()
        eff_cls = strategy_cls or get_strategy_cls(strategy_id)
        strategy = eff_cls()
        params = eff_cls.ParamModel.model_validate(params_dict or {})

        norm_syms = (
            [normalize_symbol(s) for s in symbols if s and s.strip()]
            if symbols
            else None
        )
        if norm_syms == []:
            norm_syms = None

        bars_df = self.repo.load_bars(symbols=norm_syms)
        stocks_df = self.repo.load_stocks()
        if bars_df.is_empty():
            return self._empty_response(
                strategy_id, eff_cls.display_name, start_date or "", end_date or "", cfg, t0
            )

        min_dt: dt.date = bars_df["trade_date"].min()  # type: ignore[assignment]
        max_dt: dt.date = bars_df["trade_date"].max()  # type: ignore[assignment]
        eff_start = dt.date.fromisoformat(start_date) if start_date else min_dt
        eff_end = dt.date.fromisoformat(end_date) if end_date else max_dt
        if eff_start > eff_end:
            raise ValueError("回测起始日不能晚于截止日")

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

        # 计算前复权日线价格，确保除权除息不干扰买卖盈亏统计 / Compute QFQ daily prices for accurate split/dividend-free trade PnL
        qfq_bars = resample_stock_bars_df(bars_df, period="day", adjust="qfq").filter(
            (pl.col("trade_date") >= pl.lit(eff_start))
            & (pl.col("trade_date") <= pl.lit(eff_end))
        )
        if qfq_bars.is_empty():
            return self._empty_response(
                strategy_id, eff_cls.display_name, eff_start.isoformat(), eff_end.isoformat(), cfg, t0
            )

        meta_map: dict[str, tuple[str, str, str, bool]] = {}
        if not stocks_df.is_empty():
            for r in stocks_df.select(["symbol", "code", "name", "board", "is_st"]).iter_rows(named=True):
                meta_map[r["symbol"]] = (
                    str(r["code"]),
                    str(r["name"]),
                    str(r["board"]),
                    bool(r["is_st"]),
                )

        # 构建按交易日索引的快速行情查找表 / Build fast daily lookup: trade_date -> {symbol -> row}
        bars_by_date: dict[dt.date, dict[str, dict[str, Any]]] = {}
        trading_dates_set: set[dt.date] = set()
        for r in qfq_bars.iter_rows(named=True):
            td = r["trade_date"]
            trading_dates_set.add(td)
            bars_by_date.setdefault(td, {})[r["symbol"]] = r
        trading_dates = sorted(trading_dates_set)

        # 按信号日分组，并按综合评分与成交额降序排列候选标的 / Group signals by signal trade_date, prioritized by composite score then amount descending
        signals_by_date: dict[dt.date, list[dict[str, Any]]] = {}
        if not signals_df.is_empty():
            for r in signals_df.sort(
                ["trade_date", "score", "amount"], descending=[False, True, True]
            ).iter_rows(named=True):
                signals_by_date.setdefault(r["trade_date"], []).append(r)

        # 加载与交易日历对齐的基准指数行情 / Load benchmark index aligned to trading dates
        bench_df = self.repo.load_index_bars(
            symbol=cfg.benchmark_symbol,
            start_date=eff_start,
            end_date=eff_end,
        )
        bench_close_map: dict[dt.date, float] = {}
        if not bench_df.is_empty():
            for r in bench_df.sort("trade_date").iter_rows(named=True):
                bench_close_map[r["trade_date"]] = float(r["close"])

        cash = float(cfg.initial_capital)
        positions: dict[str, _OpenPosition] = {}
        trades: list[BacktestTradeRecord] = []
        equity_curve: list[BacktestCurvePoint] = []
        skipped = 0
        peak_nav = 1.0
        max_dd = 0.0

        bench_base: float | None = None
        last_bench_close: float | None = None
        pending_signals: list[dict[str, Any]] = []

        for day_idx, td in enumerate(trading_dates):
            day_bars = bars_by_date.get(td, {})

            # 1. T+1 日早盘开盘买入昨日触发的信号 / 1. Morning Entry on T+1 open for yesterday's signals
            if pending_signals and len(positions) < cfg.max_positions:
                open_slots = cfg.max_positions - len(positions)
                for sig in pending_signals:
                    if len(positions) >= cfg.max_positions or open_slots <= 0:
                        break
                    sym = sig["symbol"]
                    if sym in positions:
                        continue
                    bar = day_bars.get(sym)
                    if bar is None or bar["is_suspended"] or float(bar["volume"] or 0.0) <= 0:
                        skipped += 1
                        continue

                    code, name, board, is_st = meta_map.get(
                        sym,
                        (
                            str(sig.get("code") or sym.split(".")[0]),
                            str(sig.get("name") or sym),
                            str(sig.get("board") or "other"),
                            bool(sig.get("is_st", False)),
                        ),
                    )
                    limit_pct = _board_limit_pct(board, is_st)
                    # 跳过开盘一字涨停无法买入的标的 / Skip one-word limit-up at open
                    if (
                        abs(float(bar["high"]) - float(bar["low"])) < 1e-6
                        and float(bar["pct_chg"]) >= limit_pct
                    ):
                        skipped += 1
                        continue

                    raw_open = float(bar["open"])
                    if raw_open <= 0:
                        skipped += 1
                        continue

                    buy_price = raw_open * (1.0 + cfg.slippage_rate)
                    slot_budget = cash / open_slots
                    # 将买入手续费计入单槽位预算 / Account for commission inside slot_budget
                    eff_unit_cost = buy_price * (1.0 + cfg.commission_rate)
                    shares = slot_budget / eff_unit_cost if eff_unit_cost > 0 else 0.0
                    if shares <= 0:
                        continue
                    total_spent = shares * eff_unit_cost
                    if total_spent > cash:
                        total_spent = cash
                        shares = total_spent / eff_unit_cost
                    cash -= total_spent
                    open_slots -= 1

                    positions[sym] = _OpenPosition(
                        symbol=sym,
                        code=code,
                        name=name,
                        board=board,
                        is_st=is_st,
                        signal_date=sig["trade_date"],
                        entry_date=td,
                        entry_price=buy_price,
                        shares=shares,
                        cost_basis=total_spent,
                        hold_days=0,
                        last_price=float(bar["close"]),
                    )

            # 2. 评估今日之前建仓持仓的平仓条件 / 2. Evaluate exits for positions entered before today
            to_close: list[tuple[str, float, str]] = []
            for sym, pos in positions.items():
                bar = day_bars.get(sym)
                if bar is not None and not bar["is_suspended"] and float(bar["volume"] or 0.0) > 0:
                    pos.last_price = float(bar["close"])
                if pos.entry_date == td:
                    # A 股 T+1 制度：买入当日不可卖出 / T+1 rule: cannot sell on same day of entry
                    pos.hold_days = 1
                    continue

                if bar is None or bar["is_suspended"] or float(bar["volume"] or 0.0) <= 0:
                    pos.hold_days += 1
                    continue

                pos.hold_days += 1
                limit_pct = _board_limit_pct(pos.board, pos.is_st)
                # 一字跌停封死无法卖出 / Cannot sell on one-word limit-down lock
                if (
                    abs(float(bar["high"]) - float(bar["low"])) < 1e-6
                    and float(bar["pct_chg"]) <= -limit_pct
                ):
                    continue

                q_open = float(bar["open"])
                q_high = float(bar["high"])
                q_low = float(bar["low"])
                q_close = float(bar["close"])

                exit_raw: float | None = None
                exit_reason = ""

                if cfg.stop_loss_pct and cfg.stop_loss_pct > 0:
                    sl_px = pos.entry_price * (1.0 - cfg.stop_loss_pct / 100.0)
                    if q_open <= sl_px:
                        exit_raw = q_open
                        exit_reason = "止损卖出"
                    elif q_low <= sl_px:
                        exit_raw = sl_px
                        exit_reason = "止损卖出"

                if exit_raw is None and cfg.take_profit_pct and cfg.take_profit_pct > 0:
                    tp_px = pos.entry_price * (1.0 + cfg.take_profit_pct / 100.0)
                    if q_open >= tp_px:
                        exit_raw = q_open
                        exit_reason = "止盈卖出"
                    elif q_high >= tp_px:
                        exit_raw = tp_px
                        exit_reason = "止盈卖出"

                if exit_raw is None and pos.hold_days >= cfg.hold_days:
                    exit_raw = q_close
                    exit_reason = "到期平仓"

                if exit_raw is None and day_idx == len(trading_dates) - 1:
                    exit_raw = q_close
                    exit_reason = "期末平仓"

                if exit_raw is not None:
                    to_close.append((sym, exit_raw, exit_reason))

            for sym, raw_exit, reason in to_close:
                pos = positions.pop(sym)
                sell_price = max(0.01, raw_exit * (1.0 - cfg.slippage_rate))
                gross = pos.shares * sell_price
                fee = gross * (cfg.commission_rate + cfg.stamp_duty_rate)
                net_proceeds = gross - fee
                cash += net_proceeds
                net_pnl = net_proceeds - pos.cost_basis
                ret_pct = (net_pnl / pos.cost_basis * 100.0) if pos.cost_basis > 0 else 0.0
                trades.append(
                    BacktestTradeRecord(
                        symbol=pos.symbol,
                        code=pos.code,
                        name=pos.name,
                        signal_date=pos.signal_date.isoformat(),
                        entry_date=pos.entry_date.isoformat(),
                        entry_price=round(pos.entry_price, 2),
                        exit_date=td.isoformat(),
                        exit_price=round(sell_price, 2),
                        hold_days=pos.hold_days,
                        return_pct=round(ret_pct, 2),
                        net_pnl=round(net_pnl, 2),
                        exit_reason=reason,
                    )
                )

            # 末个交易日强制平仓所有剩余持仓（含前期停牌/缺数标的） / Force-close any leftover positions on final trading day if suspended/missing earlier
            if day_idx == len(trading_dates) - 1 and positions:
                for sym in list(positions.keys()):
                    pos = positions.pop(sym)
                    sell_price = max(0.01, pos.last_price * (1.0 - cfg.slippage_rate))
                    gross = pos.shares * sell_price
                    fee = gross * (cfg.commission_rate + cfg.stamp_duty_rate)
                    net_proceeds = gross - fee
                    cash += net_proceeds
                    net_pnl = net_proceeds - pos.cost_basis
                    ret_pct = (net_pnl / pos.cost_basis * 100.0) if pos.cost_basis > 0 else 0.0
                    trades.append(
                        BacktestTradeRecord(
                            symbol=pos.symbol,
                            code=pos.code,
                            name=pos.name,
                            signal_date=pos.signal_date.isoformat(),
                            entry_date=pos.entry_date.isoformat(),
                            entry_price=round(pos.entry_price, 2),
                            exit_date=td.isoformat(),
                            exit_price=round(sell_price, 2),
                            hold_days=max(1, pos.hold_days),
                            return_pct=round(ret_pct, 2),
                            net_pnl=round(net_pnl, 2),
                            exit_reason="期末平仓",
                        )
                    )

            # 3. 收盘按市值逐日盯市 / 3. EOD Mark-to-Market
            holdings_val = sum(pos.shares * pos.last_price for pos in positions.values())
            equity = cash + holdings_val
            nav = equity / float(cfg.initial_capital)
            if nav > peak_nav:
                peak_nav = nav
            dd_pct = ((nav / peak_nav) - 1.0) * 100.0 if peak_nav > 0 else 0.0
            if dd_pct < max_dd:
                max_dd = dd_pct

            if td in bench_close_map:
                last_bench_close = bench_close_map[td]
                if bench_base is None and last_bench_close > 0:
                    bench_base = last_bench_close
            bench_nav = (
                round(last_bench_close / bench_base, 4)
                if (bench_base is not None and last_bench_close is not None and bench_base > 0)
                else None
            )

            equity_curve.append(
                BacktestCurvePoint(
                    trade_date=td.isoformat(),
                    strategy_nav=round(nav, 4),
                    benchmark_nav=bench_nav,
                    drawdown_pct=round(dd_pct, 2),
                    position_count=len(positions),
                )
            )

            # 当日收盘触发的信号作为次日早盘候选 / Signals triggered at today's EOD become tomorrow's morning candidates
            pending_signals = signals_by_date.get(td, [])

        # 计算回测绩效指标 / Metrics calculation
        final_nav = equity_curve[-1].strategy_nav if equity_curve else 1.0
        total_ret_pct = (final_nav - 1.0) * 100.0
        n_days = max(1, len(equity_curve))
        annual_ret_pct = (
            ((final_nav ** (252.0 / n_days)) - 1.0) * 100.0 if final_nav > 0 else -100.0
        )

        bench_ret_pct: float | None = None
        excess_ret_pct: float | None = None
        valid_bench = [p.benchmark_nav for p in equity_curve if p.benchmark_nav is not None]
        if valid_bench:
            bench_ret_pct = round((valid_bench[-1] - 1.0) * 100.0, 2)
            excess_ret_pct = round(total_ret_pct - bench_ret_pct, 2)

        daily_rets: list[float] = []
        for i in range(1, len(equity_curve)):
            prev_n = equity_curve[i - 1].strategy_nav
            cur_n = equity_curve[i].strategy_nav
            if prev_n > 0:
                daily_rets.append(cur_n / prev_n - 1.0)
        if len(daily_rets) >= 2:
            stdev = statistics.pstdev(daily_rets)
            sharpe = (
                (statistics.mean(daily_rets) / stdev) * math.sqrt(252.0)
                if stdev > 1e-12
                else 0.0
            )
        else:
            sharpe = 0.0

        wins = [t.return_pct for t in trades if t.return_pct > 0]
        losses = [t.return_pct for t in trades if t.return_pct <= 0]
        win_rate = (len(wins) / len(trades) * 100.0) if trades else 0.0
        avg_win = statistics.mean(wins) if wins else 0.0
        avg_loss = abs(statistics.mean(losses)) if losses else 0.0
        pl_ratio = (avg_win / avg_loss) if avg_loss > 1e-9 else (avg_win if avg_win > 0 else 0.0)
        avg_hold = statistics.mean([t.hold_days for t in trades]) if trades else 0.0

        metrics = BacktestMetrics(
            total_return_pct=round(total_ret_pct, 2),
            annual_return_pct=round(annual_ret_pct, 2),
            benchmark_return_pct=bench_ret_pct,
            excess_return_pct=excess_ret_pct,
            max_drawdown_pct=round(abs(max_dd), 2),
            sharpe_ratio=round(sharpe, 2),
            win_rate_pct=round(win_rate, 2),
            profit_loss_ratio=round(pl_ratio, 2),
            trade_count=len(trades),
            avg_hold_days=round(avg_hold, 2),
            skipped_limit_or_suspend=skipped,
        )

        return BacktestResponse(
            strategy_id=strategy_id,
            strategy_name=eff_cls.display_name,
            start_date=eff_start.isoformat(),
            end_date=eff_end.isoformat(),
            benchmark_symbol=cfg.benchmark_symbol,
            elapsed_ms=round((time.perf_counter() - t0) * 1000, 2),
            config=cfg,
            metrics=metrics,
            equity_curve=equity_curve,
            trades=list(reversed(trades)),
        )

    @staticmethod
    def _empty_response(
        strategy_id: str,
        strategy_name: str,
        start_date: str,
        end_date: str,
        cfg: BacktestConfig,
        t0: float,
    ) -> BacktestResponse:
        """构造无行情数据时的空回测响应 / Build an empty BacktestResponse when no market bars are available."""
        return BacktestResponse(
            strategy_id=strategy_id,
            strategy_name=strategy_name,
            start_date=start_date,
            end_date=end_date,
            benchmark_symbol=cfg.benchmark_symbol,
            elapsed_ms=round((time.perf_counter() - t0) * 1000, 2),
            config=cfg,
            metrics=BacktestMetrics(
                total_return_pct=0.0,
                annual_return_pct=0.0,
                benchmark_return_pct=None,
                excess_return_pct=None,
                max_drawdown_pct=0.0,
                sharpe_ratio=0.0,
                win_rate_pct=0.0,
                profit_loss_ratio=0.0,
                trade_count=0,
                avg_hold_days=0.0,
                skipped_limit_or_suspend=0,
            ),
            equity_curve=[],
            trades=[],
        )
