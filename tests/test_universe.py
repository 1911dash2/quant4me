from __future__ import annotations

import datetime as dt

import polars as pl

from quant4me.core.models import UniverseConfig
from quant4me.universe.filter import (
    apply_universe_filter,
    attach_stock_meta,
    count_candidates_on_date,
)


def _sample_stocks_and_bars():
    stocks = pl.DataFrame(
        [
            {
                "symbol": "600519.SH",
                "code": "600519",
                "name": "贵州茅台",
                "board": "sh_main",
                "list_date": "2001-08-27",
                "is_st": False,
            },
            {
                "symbol": "300750.SZ",
                "code": "300750",
                "name": "宁德时代",
                "board": "chinext",
                "list_date": "2018-06-11",
                "is_st": False,
            },
            {
                "symbol": "688981.SH",
                "code": "688981",
                "name": "中芯国际",
                "board": "star",
                "list_date": "2020-07-16",
                "is_st": False,
            },
            {
                "symbol": "830799.BJ",
                "code": "830799",
                "name": "艾融软件",
                "board": "bse",
                "list_date": "2020-07-27",
                "is_st": False,
            },
            {
                "symbol": "600122.SH",
                "code": "600122",
                "name": "*ST宏图",
                "board": "sh_main",
                "list_date": "1998-04-20",
                "is_st": True,
            },
            {
                "symbol": "301588.SZ",
                "code": "301588",
                "name": "N新锐",
                "board": "chinext",
                "list_date": "2026-11-15",
                "is_st": False,
            },
            {
                "symbol": "603999.SH",
                "code": "603999",
                "name": "停牌股",
                "board": "sh_main",
                "list_date": "2015-12-10",
                "is_st": False,
            },
        ]
    )
    td = dt.date(2026, 11, 27)
    bars = pl.DataFrame(
        [
            {
                "symbol": s,
                "trade_date": td,
                "open": 10.0,
                "high": 10.5,
                "low": 9.8,
                "close": 10.2,
                "pre_close": 10.0,
                "pct_chg": 2.0,
                "volume": 0.0 if s == "603999.SH" else 10000.0,
                "amount": 0.0 if s == "603999.SH" else 10200000.0,
                "turnover": 0.0 if s == "603999.SH" else 2.5,
                "adj_factor": 1.0,
                "is_suspended": s == "603999.SH",
            }
            for s in stocks["symbol"].to_list()
        ]
    )
    return stocks, bars, td


def test_default_universe_keeps_all_boards_st_new_ipo_only_drops_suspended():
    stocks, bars, td = _sample_stocks_and_bars()
    cfg = UniverseConfig()  # Default: exclude_suspended=True, exclude_st=False, min_listed_days=0, all boards
    assert cfg.exclude_suspended is True
    assert cfg.exclude_st is False
    assert cfg.min_listed_days == 0
    assert set(cfg.boards) == {"sh_main", "sz_main", "chinext", "star", "bse"}

    merged = attach_stock_meta(bars, stocks)
    filtered = apply_universe_filter(merged, cfg)
    assert filtered.height == 7  # all 7 symbols in universe before suspension check on date

    active_candidates = count_candidates_on_date(filtered, td, exclude_suspended=cfg.exclude_suspended)
    assert active_candidates == 6  # only 603999.SH suspended excluded


def test_universe_optional_filters_st_board_and_ipo_days():
    stocks, bars, _ = _sample_stocks_and_bars()
    merged = attach_stock_meta(bars, stocks)

    cfg = UniverseConfig(
        exclude_suspended=True,
        exclude_st=True,
        min_listed_days=60,
        boards=["sh_main", "chinext"],
    )
    filtered = apply_universe_filter(merged, cfg)
    syms = set(filtered["symbol"].to_list())
    assert "600519.SH" in syms
    assert "300750.SZ" in syms
    assert "600122.SH" not in syms  # ST excluded
    assert "301588.SZ" not in syms  # Listed < 60 days excluded
    assert "830799.BJ" not in syms  # BSE board excluded
    assert "688981.SH" not in syms  # STAR board excluded
