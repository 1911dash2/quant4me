"""
数据源依赖注入与组合降级测试 / Tests for DataProvider dependency injection and CompositeProvider fallback.

验证 CompositeProvider 优先级与异常/截断降级、DataSyncService 离线注入及配置文件优先级绑定 /
Verifies CompositeProvider priority and fallback, DataSyncService offline provider injection, and settings wiring.
"""

from __future__ import annotations

import asyncio
import datetime as dt

import polars as pl
import pytest

from quant4me.config import load_settings
from quant4me.core.models import infer_board, normalize_symbol
from quant4me.pipelines.sync_service import DataSyncService
from quant4me.providers.base import DataProvider
from quant4me.providers.composite import CompositeProvider
from quant4me.storage.repository import MarketRepository


def _make_bars(symbol: str, count: int, start: dt.date = dt.date(2026, 10, 1)) -> pl.DataFrame:
    """构造指定数量的测试日线行情数据 / Build synthetic daily bars of given count for a symbol."""
    rows = []
    for i in range(count):
        td = start + dt.timedelta(days=i)
        rows.append(
            {
                "symbol": symbol,
                "trade_date": td,
                "open": 10.0,
                "high": 10.5,
                "low": 9.8,
                "close": 10.2,
                "pre_close": 10.0,
                "pct_chg": 2.0,
                "volume": 1000.0 + i,
                "amount": 1020000.0,
                "turnover": 1.5,
                "adj_factor": 1.0,
                "is_suspended": False,
            }
        )
    return pl.DataFrame(rows)


def _make_stocks(symbols: list[str]) -> pl.DataFrame:
    """构造测试股票元数据表 / Build synthetic stocks metadata DataFrame."""
    now_iso = dt.datetime.now().isoformat(timespec="seconds")
    rows = []
    for sym in symbols:
        norm = normalize_symbol(sym)
        rows.append(
            {
                "symbol": norm,
                "code": norm.split(".", 1)[0],
                "name": f"测试_{norm}",
                "board": infer_board(norm),
                "list_date": "2015-01-01",
                "is_st": False,
                "updated_at": now_iso,
            }
        )
    return pl.DataFrame(rows)


class _FakeProvider(DataProvider):
    """用于测试注入与降级的模拟行情数据源 / Mock DataProvider for testing injection and fallback behavior."""

    def __init__(
        self,
        name: str,
        bars_by_symbol: dict[str, pl.DataFrame] | None = None,
        stocks_df: pl.DataFrame | None = None,
        fail_bars: bool = False,
    ) -> None:
        """初始化模拟数据源状态 / Initialize mock provider state."""
        self.name = name
        self._bars = bars_by_symbol or {}
        self._stocks = stocks_df if stocks_df is not None else pl.DataFrame()
        self._fail_bars = fail_bars
        self.bar_calls: list[str] = []
        self.quote_meta_calls: list[list[str]] = []

    async def fetch_stock_list(self) -> pl.DataFrame:
        """返回预设的模拟股票列表 / Return preset mock stock list."""
        return self._stocks

    async def fetch_quotes_meta(self, symbols: list[str]) -> pl.DataFrame:
        """记录调用并返回模拟个股元信息 / Record call and return mock quote metadata."""
        self.quote_meta_calls.append(list(symbols))
        return _make_stocks(symbols)

    async def fetch_daily_bars(
        self,
        symbol: str,
        start_date: dt.date,
        end_date: dt.date,
    ) -> pl.DataFrame:
        """返回模拟日线行情或按配置抛出异常 / Return mock daily bars or raise error when configured to fail."""
        self.bar_calls.append(symbol)
        if self._fail_bars:
            raise RuntimeError(f"{self.name} simulated failure")
        return self._bars.get(symbol, pl.DataFrame())


def test_composite_provider_respects_priority_and_fallback():
    """测试 CompositeProvider 严格遵循优先级并在异常或截断时自动降级 / Test CompositeProvider respects priority order and falls back on error or truncated data."""
    sym = "600519.SH"
    start = dt.date(2026, 1, 1)
    end = dt.date(2026, 11, 1)

    alpha = _FakeProvider("alpha", bars_by_symbol={sym: _make_bars(sym, 12)})
    beta = _FakeProvider("beta", bars_by_symbol={sym: _make_bars(sym, 12)})

    comp = CompositeProvider(providers=[alpha, beta], provider_priority=["beta", "alpha"])
    df, src = asyncio.run(comp.fetch_daily_bars_with_source(sym, start, end))
    assert src == "beta"
    assert df.height == 12
    assert beta.bar_calls == [sym]
    assert alpha.bar_calls == []

    # 主数据源失败时降级至备用数据源 / Fallback when primary fails
    beta_fail = _FakeProvider("beta", fail_bars=True)
    alpha_ok = _FakeProvider("alpha", bars_by_symbol={sym: _make_bars(sym, 10)})
    comp_fail = CompositeProvider(
        providers=[alpha_ok, beta_fail], provider_priority=["beta", "alpha"]
    )
    df2, src2 = asyncio.run(comp_fail.fetch_daily_bars_with_source(sym, start, end))
    assert src2 == "alpha"
    assert df2.height == 10

    # 主数据源在 >60 天窗口返回截断数据（<=5 条）时触发降级 / Fallback when primary returns truncated (<=5 bars on >60 day window)
    beta_short = _FakeProvider("beta", bars_by_symbol={sym: _make_bars(sym, 3)})
    alpha_full = _FakeProvider("alpha", bars_by_symbol={sym: _make_bars(sym, 20)})
    comp_short = CompositeProvider(
        providers=[alpha_full, beta_short], provider_priority=["beta", "alpha"]
    )
    df3, src3 = asyncio.run(comp_short.fetch_daily_bars_with_source(sym, start, end))
    assert src3 == "alpha"
    assert df3.height == 20

    # 未知数据源名称应抛出 ValueError / Unknown provider name raises ValueError
    with pytest.raises(ValueError, match="Unknown provider"):
        CompositeProvider(providers=[alpha], provider_priority=["missing"])


def test_data_sync_service_accepts_injected_provider_offline(tmp_path):
    """测试 DataSyncService 支持离线注入自定义数据源完成同步 / Test DataSyncService accepts an injected offline provider for symbol and sample sync."""
    repo = MarketRepository(tmp_path / "data")
    stocks = _make_stocks(["600519.SH", "000001.SZ", "300750.SZ"])
    fake = _FakeProvider(
        "offline_mock",
        bars_by_symbol={
            "600519.SH": _make_bars("600519.SH", 15),
            "000001.SZ": _make_bars("000001.SZ", 15),
            "300750.SZ": _make_bars("300750.SZ", 15),
        },
        stocks_df=stocks,
    )
    svc = DataSyncService(repo=repo, concurrency=2, chunk_size=2, provider=fake)

    st1 = asyncio.run(svc.sync_symbols(["600519"], years=1))
    assert st1.running is False
    assert st1.completed == 1
    assert fake.quote_meta_calls == [["600519.SH"]]
    state_map = repo.get_sync_state_map()
    assert state_map["600519.SH"]["source"] == "offline_mock"
    assert state_map["600519.SH"]["bar_count"] == 15

    st2 = asyncio.run(svc.sync_sample(sample_size=2, years=1))
    assert st2.running is False
    assert st2.completed == 2
    state_map2 = repo.get_sync_state_map()
    assert "000001.SZ" in state_map2
    assert "300750.SZ" in state_map2
    assert state_map2["000001.SZ"]["source"] == "offline_mock"


def test_settings_provider_priority_wires_into_sync_service(tmp_path):
    """测试配置文件中的 provider_priority 正确透传至 DataSyncService / Test provider_priority in settings.yaml wires into DataSyncService."""
    cfg_dir = tmp_path / "configs"
    cfg_dir.mkdir(parents=True, exist_ok=True)
    (cfg_dir / "settings.yaml").write_text(
        "storage:\n  data_dir: data\nsync:\n  provider_priority:\n    - sina\n    - eastmoney\n",
        encoding="utf-8",
    )
    settings = load_settings(tmp_path)
    assert settings.sync.provider_priority == ["sina", "eastmoney"]

    repo = MarketRepository(tmp_path / "data")
    svc = DataSyncService(repo=repo, provider_priority=settings.sync.provider_priority)
    assert isinstance(svc.provider, CompositeProvider)
    assert [p.name for p in svc.provider.bar_providers] == ["sina", "eastmoney"]
