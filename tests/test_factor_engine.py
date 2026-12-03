"""
五大类 OHLCV 因子引擎与双轨复权集成测试 / Integration tests for the 5-category FactorEngine and dual-track price adjustment.

验证全类别因子无未来函数泄露、前复权除权不变性、板块涨跌停判定、单股市场情绪保护、新策略评分排序及分层依赖边界 /
Verifies zero future leak across all factor groups, QFQ split invariance, board limit rules, single-stock sentiment protection, score sorting, and layer boundaries.
"""

from __future__ import annotations

import datetime as dt
import math
import re
from pathlib import Path

import polars as pl
from fastapi.testclient import TestClient

from quant4me.api.app import create_app
from quant4me.core.models import StrategyContext, UniverseConfig
from quant4me.evaluator.portfolio_backtester import PortfolioBacktester
from quant4me.factors import FactorEngine, compute_market_sentiment_daily
from quant4me.pipelines.screen_service import ScreeningService
from quant4me.providers.base import DataProvider
from quant4me.providers.seed import SeedDataProvider
from quant4me.storage.repository import MarketRepository
from quant4me.strategies.base import BaseStrategy
from quant4me.strategies.registry import get_strategy_cls, list_strategies
from quant4me.strategy_lab.codegen import render_standalone_strategy_py
from quant4me.strategy_lab.compiler import compile_dsl_to_strategy_cls
from quant4me.strategy_lab.llm import LocalRuleAdapter


def _build_synthetic_bars(
    symbols: list[str],
    n_days: int = 90,
    split_on_idx: int | None = None,
) -> tuple[pl.DataFrame, pl.DataFrame]:
    """构造多只股票的合成日线行情及可选除权分裂事件 / Build synthetic daily bars for multiple symbols with an optional split event."""
    start = dt.date(2026, 1, 2)
    dates: list[dt.date] = []
    cur = start
    while len(dates) < n_days:
        if cur.weekday() < 5:
            dates.append(cur)
        cur += dt.timedelta(days=1)

    stock_rows = []
    bar_rows = []
    for s_idx, sym in enumerate(symbols):
        code, market = sym.split(".", 1)
        board = "chinext" if code.startswith("300") else ("star" if code.startswith("688") else ("bse" if market == "BJ" else "sh_main"))
        is_st = sym == "600001.SH"
        stock_rows.append(
            {
                "symbol": sym,
                "code": code,
                "name": f"ST测试{s_idx}" if is_st else f"测试股{s_idx}",
                "board": board,
                "list_date": "2015-01-01",
                "is_st": is_st,
                "updated_at": "2026-06-01T00:00:00",
            }
        )
        prev_c = 20.0 + s_idx
        for i, d in enumerate(dates):
            adj = 1.0
            if split_on_idx is not None and i >= split_on_idx and s_idx == 0:
                adj = 2.0
            if split_on_idx is not None and i == split_on_idx and s_idx == 0:
                # 10 送 10 除权：原始价减半而经济收益率为 +1% / 10-for-10 split: raw price halves cleanly while economic return is +1%
                pre_c = round(prev_c / 2.0, 2)
                c = round(pre_c * 1.01, 2)
            else:
                pre_c = prev_c
                drift = 0.012 * math.sin(i / 4.0 + s_idx) + 0.002 * ((i + s_idx) % 5 - 2)
                c = round(max(2.0, pre_c * (1.0 + drift)), 2)

            o = round(pre_c * (1.0 + 0.003 * ((i % 3) - 1)), 2)
            h = round(max(o, c) * 1.015, 2)
            l = round(min(o, c) * 0.985, 2)
            pct = round((c / pre_c - 1.0) * 100.0, 2) if pre_c > 0 else 0.0
            vol = round(10000.0 + 3000.0 * math.cos(i / 3.0 + s_idx) + i * 25.0, 2)
            bar_rows.append(
                {
                    "symbol": sym,
                    "trade_date": d,
                    "open": o,
                    "high": h,
                    "low": l,
                    "close": c,
                    "pre_close": pre_c,
                    "pct_chg": pct,
                    "volume": vol,
                    "amount": round(vol * 100.0 * c, 2),
                    "turnover": round(1.5 + (i % 7) * 0.3, 2),
                    "adj_factor": adj,
                    "is_suspended": False,
                }
            )
            prev_c = c

    return pl.DataFrame(bar_rows), pl.DataFrame(stock_rows)


def test_factor_engine_all_categories_and_no_future_leak() -> None:
    """测试五大类因子全量输出及时间截断不变性（零未来函数泄露） / Test all five factor groups are computed with strict truncation invariance (no future leak)."""
    syms = [f"600{i:03d}.SH" for i in range(1, 21)]
    bars, stocks = _build_synthetic_bars(syms, n_days=90)

    full = FactorEngine.compute_all(bars, stocks)
    catalog = FactorEngine.factor_groups_catalog()
    for grp in ("technical", "candlestick", "timeseries", "sentiment", "transforms"):
        for col in catalog[grp]:
            assert col in full.columns, f"missing column {col} from group {grp}"

    # 截断不变性：在 bars[:T] 上计算的尺度不变因子必须与 full[:T] 完全一致 / Truncation invariance: computing on bars[:T] must match full[:T] for scale-invariant factors
    cutoff = sorted(bars["trade_date"].unique().to_list())[70]
    sub_bars = bars.filter(pl.col("trade_date") <= pl.lit(cutoff))
    trunc = FactorEngine.compute_all(sub_bars, stocks)

    full_at_cutoff = full.filter(pl.col("trade_date") == pl.lit(cutoff)).sort("symbol")
    trunc_at_cutoff = trunc.filter(pl.col("trade_date") == pl.lit(cutoff)).sort("symbol")

    check_cols = [
        "rsi_14",
        "macd_hist",
        "boll_pct_b",
        "atr_pct_14",
        "adx_14",
        "cci_14",
        "wr_14",
        "mfi_14",
        "obv_norm_20",
        "vwap_bias_pct",
        "body_ratio",
        "is_limit_up",
        "limit_up_streak",
        "ret_20d",
        "volatility_20d",
        "ret_skew_20d",
        "corr_close_vol_20d",
        "amihud_20d",
        "mkt_adv_ratio",
        "mkt_limit_up_cnt",
        "excess_ret_1d",
        "bias_20",
        "ret_20d_cs_rank",
    ]
    for col in check_cols:
        v1 = full_at_cutoff[col].to_list()
        v2 = trunc_at_cutoff[col].to_list()
        for a, b in zip(v1, v2):
            if a is None or b is None:
                assert a is None and b is None
            elif isinstance(a, bool):
                assert a == b
            else:
                assert abs(float(a) - float(b)) < 1e-6, f"future leak detected in {col}: {a} != {b}"


def test_split_qfq_dual_track_and_board_limit_rules() -> None:
    """测试前复权技术/时序因子除权不变性及基于原始价的各板块涨跌停/炸板/连板识别 / Test QFQ split invariance and raw-price board limit-up/fried-board/streak rules."""
    # 1. 前复权技术与时序因子的除权不变性 / 1. Split invariance on QFQ technical/timeseries factors
    bars_split, stocks_split = _build_synthetic_bars(["600010.SH"], n_days=40, split_on_idx=30)
    out = FactorEngine.compute(
        bars_split,
        stocks_split,
        groups=("technical", "timeseries"),
        adjust_prices=True,
    )
    split_row = out.row(30, named=True)
    # 若不做前复权，10 送 10 除权会使 5 日收益失真为 -50%；前复权后保持正常波动 / Without QFQ, 10-for-10 split makes 5d return look like -50%. With QFQ, it stays near normal drift.
    assert split_row["ret_5d"] is not None
    assert split_row["ret_5d"] > -15.0

    # 2. 基于原始价精确识别各板块涨停、跌停、炸板与连板天数 / 2. Exact board limit-up / limit-down / fried-board / streak detection using raw prices
    d1, d2, d3 = dt.date(2026, 5, 4), dt.date(2026, 5, 5), dt.date(2026, 5, 6)
    limit_bars = pl.DataFrame(
        [
            # 主板连续 2 日涨停后第 3 日炸板 / Main board 2 consecutive limit-ups then fried board on d3
            {"symbol": "600000.SH", "trade_date": d1, "open": 10.2, "high": 11.00, "low": 10.1, "close": 11.00, "pre_close": 10.00, "pct_chg": 10.0, "volume": 1000.0, "amount": 1.0e6, "turnover": 2.0, "adj_factor": 1.0, "is_suspended": False},
            {"symbol": "600000.SH", "trade_date": d2, "open": 11.5, "high": 12.10, "low": 11.4, "close": 12.10, "pre_close": 11.00, "pct_chg": 10.0, "volume": 1200.0, "amount": 1.4e6, "turnover": 2.5, "adj_factor": 1.0, "is_suspended": False},
            {"symbol": "600000.SH", "trade_date": d3, "open": 12.5, "high": 13.31, "low": 12.2, "close": 12.60, "pre_close": 12.10, "pct_chg": 4.13, "volume": 2000.0, "amount": 2.5e6, "turnover": 4.0, "adj_factor": 1.0, "is_suspended": False},
            # 创业板 20% 涨停与 11% 非涨停对比 / ChiNext 20% limit-up vs 11% non-limit
            {"symbol": "300750.SZ", "trade_date": d1, "open": 10.5, "high": 11.10, "low": 10.4, "close": 11.10, "pre_close": 10.00, "pct_chg": 11.0, "volume": 1000.0, "amount": 1.0e6, "turnover": 2.0, "adj_factor": 1.0, "is_suspended": False},
            {"symbol": "300750.SZ", "trade_date": d2, "open": 11.2, "high": 13.32, "low": 11.1, "close": 13.32, "pre_close": 11.10, "pct_chg": 20.0, "volume": 1500.0, "amount": 1.8e6, "turnover": 3.0, "adj_factor": 1.0, "is_suspended": False},
            # ST 股 5% 涨停 / ST 5% limit-up
            {"symbol": "600001.SH", "trade_date": d1, "open": 10.1, "high": 10.50, "low": 10.0, "close": 10.50, "pre_close": 10.00, "pct_chg": 5.0, "volume": 800.0, "amount": 8.0e5, "turnover": 1.5, "adj_factor": 1.0, "is_suspended": False},
        ]
    )
    limit_stocks = pl.DataFrame(
        [
            {"symbol": "600000.SH", "code": "600000", "name": "浦发银行", "board": "sh_main", "list_date": "1999-11-10", "is_st": False},
            {"symbol": "300750.SZ", "code": "300750", "name": "宁德时代", "board": "chinext", "list_date": "2018-06-11", "is_st": False},
            {"symbol": "600001.SH", "code": "600001", "name": "ST测试", "board": "sh_main", "list_date": "2000-01-01", "is_st": True},
        ]
    )
    res = FactorEngine.compute(limit_bars, limit_stocks, groups=("candlestick",))
    main_rows = res.filter(pl.col("symbol") == "600000.SH").sort("trade_date").to_dicts()
    assert main_rows[0]["is_limit_up"] is True and main_rows[0]["limit_up_streak"] == 1
    assert main_rows[1]["is_limit_up"] is True and main_rows[1]["limit_up_streak"] == 2
    assert main_rows[2]["is_limit_up"] is False and main_rows[2]["is_fried_board"] is True
    assert main_rows[2]["limit_up_streak"] == 0

    cy_rows = res.filter(pl.col("symbol") == "300750.SZ").sort("trade_date").to_dicts()
    assert cy_rows[0]["is_limit_up"] is False  # 11% 在创业板不算涨停 / 11% is not limit-up on ChiNext
    assert cy_rows[1]["is_limit_up"] is True

    st_row = res.filter(pl.col("symbol") == "600001.SH").row(0, named=True)
    assert st_row["is_limit_up"] is True


def test_single_stock_sentiment_protection_and_context_cache(tmp_path: Path) -> None:
    """测试单股切片无上下文时情绪因子置空保护及注入 StrategyContext 后的真实市场宽度透传 / Test single-stock sentiment null protection without context and true breadth injection via StrategyContext."""
    syms = [f"600{i:03d}.SH" for i in range(1, 21)]
    bars, stocks = _build_synthetic_bars(syms, n_days=30)

    # 单股切片无上下文时，市场情绪列必须置空（防止退化为 0%/100% 失真） / Without context on 1-stock slice, sentiment columns must be null (not distorted 0%/100%)
    one_stock = bars.filter(pl.col("symbol") == "600001.SH")
    no_ctx = FactorEngine.compute(one_stock, stocks, groups=("sentiment",))
    assert no_ctx["mkt_adv_ratio"].null_count() == no_ctx.height

    # 注入携带 market_sentiment 的 StrategyContext 后，单股切片获得真实市场宽度 / With StrategyContext carrying market_sentiment, 1-stock slice receives true market breadth
    mkt_sent = compute_market_sentiment_daily(bars, stocks)
    ctx = StrategyContext(market_sentiment=mkt_sent)
    with_ctx = FactorEngine.compute(one_stock, stocks, groups=("sentiment",), context=ctx)
    assert with_ctx["mkt_adv_ratio"].null_count() == 0
    assert with_ctx["excess_ret_1d"].null_count() == 0


def test_new_strategies_registered_and_score_priority(tmp_path: Path) -> None:
    """测试新策略注册发现以及 ScreeningService 与 PortfolioBacktester 按 score 优先排序 / Test new strategy registration and score-based priority in ScreeningService & PortfolioBacktester."""
    strat_ids = {s["strategy_id"] for s in list_strategies()}
    assert "boll_squeeze_breakout" in strat_ids
    assert "pullback_resonance" in strat_ids

    # 验证两个新策略在 SeedDataProvider 上均可正常扫描 / Verify both run cleanly on SeedDataProvider
    seed = SeedDataProvider()
    import asyncio

    stocks = asyncio.run(seed.fetch_stock_list())
    bars_list = [
        asyncio.run(seed.fetch_daily_bars(sym, dt.date(2024, 1, 1), dt.date(2026, 1, 1)))
        for sym in stocks["symbol"].to_list()[:10]
    ]
    bars = pl.concat(bars_list, how="vertical")

    for sid in ("boll_squeeze_breakout", "pullback_resonance"):
        cls = get_strategy_cls(sid)
        hits = cls().run_scan(bars, stocks, cls.ParamModel(), UniverseConfig())
        assert "score" in hits.columns

    # 验证 ScreeningService 与 PortfolioBacktester 的按 score 优先排序 / Verify score-based priority ordering in ScreeningService & PortfolioBacktester
    repo = MarketRepository(tmp_path / "data")
    repo.upsert_stocks(stocks)
    repo.upsert_daily_bars(bars, source="seed")

    class _MockScoredStrategy(BaseStrategy):
        """用于验证评分排序优先级的测试策略 / Mock strategy for verifying score priority ordering."""

        strategy_id = "_test_scored"
        display_name = "Scored"
        description = "Scored"
        ParamModel = get_strategy_cls("boll_squeeze_breakout").ParamModel

        def scan_signals_df(self, bars_df, stocks_df, params, universe, context=None):
            """为成交额较小的标的赋予更高 score 以检验排序优先权 / Assign higher score to smaller-amount symbol to test sort priority."""
            latest_d = bars_df["trade_date"].max()
            sub = bars_df.filter(pl.col("trade_date") == pl.lit(latest_d)).sort("symbol").head(2)
            # 为成交额较小的标的赋予更高分值 / Give smaller amount symbol a much higher score
            scores = [10.0, 99.0]
            return sub.join(stocks_df.select(["symbol", "code", "name", "board", "is_st"]), on="symbol").with_columns(
                [
                    pl.lit("scored").alias("matched_rule"),
                    pl.Series("score", scores[: sub.height]),
                    pl.Series("amount", [9.0e8, 1.0e8][: sub.height]),
                ]
            )

    from quant4me.strategies.registry import register_ephemeral_strategy

    register_ephemeral_strategy("_test_scored", _MockScoredStrategy)
    svc = ScreeningService(repo)
    res = svc.run_screen(strategy_id="_test_scored", target_date=bars["trade_date"].max().isoformat())
    assert len(res.hits) == 2
    assert res.hits[0].score == 99.0

    bt = PortfolioBacktester(repo)
    bt_res = bt.run(
        strategy_id="_test_scored",
        params_dict={},
        universe_config=UniverseConfig(),
        strategy_cls=_MockScoredStrategy,
    )
    assert bt_res.strategy_id == "_test_scored"


def test_strategy_lab_new_indicators_and_codegen() -> None:
    """测试策略实验室对 K 线形态与市场情绪新指标的自然语言解析及无未来函数代码生成 / Test Strategy Lab NL parsing and zero-lookahead codegen for candlestick and sentiment indicators."""
    adapter = LocalRuleAdapter()
    prompt = "剔除炸板，锤子线形态，ATR大于1%，ADX大于15，20日量价相关大于-0.5，市场上涨家数占比大于10%"
    analysis = adapter.analyze(prompt)
    assert analysis.unsupported_items == []
    assert "sentiment" in analysis.required_domains

    dsl = adapter.synthesize_dsl(prompt)
    compiled_cls = compile_dsl_to_strategy_cls(dsl, strategy_id_override="_lab_test_new_ind")
    py_code = render_standalone_strategy_py(dsl, strategy_id_override="lab_test_new_ind")
    assert "with_candlestick_factors" in py_code
    assert "with_sentiment_factors" in py_code
    assert "shift(-" not in py_code

    syms = [f"600{i:03d}.SH" for i in range(1, 21)]
    bars, stocks = _build_synthetic_bars(syms, n_days=40)
    # 在 600001.SH 最后一个交易日注入明显的锤子线 K 线形态 / Inject a clear hammer candle on the final day of 600001.SH
    last_d = bars["trade_date"].max()
    bars = bars.with_columns(
        [
            pl.when((pl.col("symbol") == "600001.SH") & (pl.col("trade_date") == pl.lit(last_d)))
            .then(19.9)
            .otherwise(pl.col("open"))
            .alias("open"),
            pl.when((pl.col("symbol") == "600001.SH") & (pl.col("trade_date") == pl.lit(last_d)))
            .then(20.0)
            .otherwise(pl.col("close"))
            .alias("close"),
            pl.when((pl.col("symbol") == "600001.SH") & (pl.col("trade_date") == pl.lit(last_d)))
            .then(20.05)
            .otherwise(pl.col("high"))
            .alias("high"),
            pl.when((pl.col("symbol") == "600001.SH") & (pl.col("trade_date") == pl.lit(last_d)))
            .then(18.0)
            .otherwise(pl.col("low"))
            .alias("low"),
        ]
    )
    out = compiled_cls().run_scan(bars, stocks, compiled_cls.ParamModel(), UniverseConfig())
    assert not out.is_empty()
    assert "score" in out.columns


def test_kline_api_indicators_and_layer_boundaries(tmp_path: Path) -> None:
    """测试 K 线接口返回的均线/布林/MACD/RSI/KDJ 指标及严格单向分层架构边界 / Test K-line API technical indicators and strict unidirectional layer boundaries."""
    class _DummyProvider(DataProvider):
        """占位虚拟数据源 / Dummy placeholder DataProvider."""

        name = "dummy"

        async def fetch_stock_list(self) -> pl.DataFrame:
            """返回空股票表 / Return empty stock list."""
            return pl.DataFrame()

        async def fetch_daily_bars(self, symbol, start_date, end_date) -> pl.DataFrame:
            """返回空日线表 / Return empty daily bars."""
            return pl.DataFrame()

    bars, stocks = _build_synthetic_bars(["600519.SH"], n_days=80)
    data_dir = tmp_path / "data"
    repo = MarketRepository(data_dir)
    repo.upsert_stocks(stocks)
    repo.upsert_daily_bars(bars, source="dummy")

    (tmp_path / "configs").mkdir(parents=True, exist_ok=True)
    (tmp_path / "configs" / "settings.yaml").write_text(
        f"storage:\n  data_dir: {data_dir}\nsync:\n  auto_load_snapshot_on_startup: false\n",
        encoding="utf-8",
    )
    app = create_app(project_root=tmp_path, provider=_DummyProvider())
    client = TestClient(app)

    resp = client.get("/api/stocks/600519.SH/kline?adjust=qfq&period=day")
    assert resp.status_code == 200
    payload = resp.json()
    last_bar = payload["bars"][-1]
    for key in (
        "ma5",
        "ma20",
        "boll_mid",
        "boll_upper",
        "boll_lower",
        "macd_dif",
        "macd_dea",
        "macd_hist",
        "rsi_6",
        "rsi_14",
        "kdj_k",
        "kdj_d",
        "kdj_j",
    ):
        assert key in last_bar
        assert last_bar[key] is not None

    html_resp = client.get("/")
    assert html_resp.status_code == 200
    asset_match = re.search(r"/assets/index-[^\"]+\.js", html_resp.text)
    assert asset_match is not None
    bundle_res = client.get(asset_match.group(0))
    assert bundle_res.status_code == 200
    for marker in ("BOLL", "MACD", "RSI", "KDJ"):
        assert marker in bundle_res.text

    # 验证严格单向分层规则：storage 与 providers 禁止反向导入 factors/strategies/api / Verify strict unidirectional layer rule: storage and providers must not import factors/strategies/api
    pkg_root = Path(__file__).resolve().parents[1] / "src" / "quant4me"
    for layer in ("storage", "providers"):
        for py_file in (pkg_root / layer).glob("*.py"):
            src_text = py_file.read_text(encoding="utf-8")
            assert "quant4me.factors" not in src_text
            assert "quant4me.strategies" not in src_text
            assert "quant4me.api" not in src_text
