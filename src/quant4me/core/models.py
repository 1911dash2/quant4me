"""核心领域模型、证券代码归一化工具与接口响应数据结构 / Core domain models, symbol normalization helpers, and API response schemas."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any, Literal

from pydantic import BaseModel, Field

BOARD_LABELS: dict[str, str] = {
    "sh_main": "沪市主板",
    "sz_main": "深市主板",
    "chinext": "创业板",
    "star": "科创板",
    "bse": "北交所",
    "other": "其他",
}

ALL_BOARDS: list[str] = ["sh_main", "sz_main", "chinext", "star", "bse"]

KlinePeriod = Literal["day", "week", "month", "quarter", "year"]

PERIOD_LABELS: dict[str, str] = {
    "day": "日K",
    "week": "周K",
    "month": "月K",
    "quarter": "季K",
    "year": "年K",
}


def normalize_symbol(code_or_symbol: str) -> str:
    """将 A 股代码归一化为 XXXXXX.SH / XXXXXX.SZ / XXXXXX.BJ 标准格式 / Normalize A-share ticker code to XXXXXX.SH / XXXXXX.SZ / XXXXXX.BJ."""
    raw = code_or_symbol.strip().upper()
    if not raw:
        raise ValueError("Empty symbol")

    if "." in raw:
        code_part, market = raw.split(".", 1)
        code = code_part.zfill(6)
        if market in {"SH", "SS"}:
            return f"{code}.SH"
        if market == "SZ":
            return f"{code}.SZ"
        if market == "BJ":
            return f"{code}.BJ"

    for prefix, market in (("SH", "SH"), ("SZ", "SZ"), ("BJ", "BJ")):
        if raw.startswith(prefix) and len(raw) >= 8:
            code = raw[2:].zfill(6)
            return f"{code}.{market}"

    code = raw.zfill(6)
    if code.startswith(("6", "900")):
        return f"{code}.SH"
    if code.startswith(("0", "3", "200")):
        return f"{code}.SZ"
    if code.startswith(("8", "4", "92")):
        return f"{code}.BJ"
    return f"{code}.SZ"


def extract_code(symbol: str) -> str:
    """从标准代码中提取 6 位数字证券代码 / Extract the 6-digit ticker code from a normalized symbol."""
    return normalize_symbol(symbol).split(".", 1)[0]


def to_tencent_code(symbol: str) -> str:
    """转换为腾讯行情接口格式（如 sh600519） / Convert to Tencent quote format (e.g. sh600519)."""
    norm = normalize_symbol(symbol)
    code, market = norm.split(".", 1)
    return f"{market.lower()}{code}"


def to_eastmoney_secid(symbol: str) -> str:
    """转换为东方财富 secid 格式（沪市 1.XXXXXX，深/北 0.XXXXXX） / Convert to Eastmoney secid format (1.XXXXXX for SH, 0.XXXXXX for SZ/BJ)."""
    norm = normalize_symbol(symbol)
    code, market = norm.split(".", 1)
    if market == "SH":
        return f"1.{code}"
    return f"0.{code}"


def infer_board(symbol: str) -> str:
    """根据证券代码前缀推断所属交易板块 / Infer listing board from ticker code prefix."""
    code = extract_code(symbol)
    if code.startswith(("688", "689")):
        return "star"
    if code.startswith(("300", "301")):
        return "chinext"
    if code.startswith(("8", "4", "92")):
        return "bse"
    if code.startswith("60"):
        return "sh_main"
    if code.startswith("00"):
        return "sz_main"
    return "other"


def infer_is_st(name: str) -> bool:
    """根据股票名称判断是否包含 ST/*ST 标识 / Infer whether a stock is ST/*ST from its name."""
    return "ST" in (name or "").upper()


class UniverseConfig(BaseModel):
    """股票池预过滤配置，默认覆盖除停牌外的全 A 股 / Universe pre-filter config. Defaults to full A-share coverage except suspended."""

    exclude_suspended: bool = Field(default=True, description="剔除停牌或零成交量标的")
    exclude_st: bool = Field(default=False, description="剔除 ST / *ST 标的")
    min_listed_days: int = Field(default=0, ge=0, description="最小上市天数 (0表示不限制)")
    boards: list[str] = Field(
        default_factory=lambda: list(ALL_BOARDS),
        description="纳入扫描的板块列表",
    )
    period: KlinePeriod = Field(
        default="day",
        description="K线周期 (day/week/month/quarter/year)",
    )


class StockMeta(BaseModel):
    """股票基础元数据模型 / Stock metadata model."""

    symbol: str
    code: str
    name: str
    board: str
    list_date: str | None = None
    is_st: bool = False


class SignalHit(BaseModel):
    """单条选股命中信号记录 / Single stock screening signal hit record."""

    symbol: str
    code: str
    name: str
    board: str
    is_st: bool = False
    trade_date: str
    close: float
    pct_chg: float
    volume: float
    amount: float
    turnover: float
    strategy_id: str
    matched_rule: str = ""
    anchor_date: str = ""
    offset_days: int = 0
    anchor_volume: float = 0.0
    trigger_volume: float = 0.0
    volume_ratio: float = 0.0
    score: float = 0.0
    extra: dict[str, Any] = Field(default_factory=dict)


class ScreenResponse(BaseModel):
    """选股扫描接口响应模型 / Stock screening API response model."""

    strategy_id: str
    strategy_name: str
    target_date: str
    start_date: str = ""
    end_date: str = ""
    period: KlinePeriod = "day"
    total_candidates: int
    hit_count: int
    elapsed_ms: float
    hits: list[SignalHit]


class HorizonStat(BaseModel):
    """单个持仓周期（T+N）信号收益统计 / Signal return statistics for a single forward horizon (T+N)."""

    horizon: str
    days: int
    sample_count: int
    win_rate: float
    avg_return: float
    median_return: float
    avg_win: float
    avg_loss: float
    max_return: float
    min_return: float


class MonthlySignalCount(BaseModel):
    """按月聚合的信号数量统计 / Monthly aggregated signal count."""

    month: str
    count: int


class HistoricalSignalRecord(BaseModel):
    """附带未来 N 日收益的历史信号明细 / Historical signal record with T+1/3/5/10 forward returns."""

    symbol: str
    code: str
    name: str
    board: str
    trade_date: str
    anchor_date: str = ""
    offset_days: int = 0
    matched_rule: str = ""
    close: float
    pct_chg: float
    volume_ratio: float = 0.0
    anchor_volume: float = 0.0
    trigger_volume: float = 0.0
    fwd_ret_1: float | None = None
    fwd_ret_3: float | None = None
    fwd_ret_5: float | None = None
    fwd_ret_10: float | None = None
    score: float = 0.0


class EvaluateResponse(BaseModel):
    """策略历史信号评估接口响应模型 / Historical signal evaluation API response model."""

    strategy_id: str
    strategy_name: str
    start_date: str
    end_date: str
    period: KlinePeriod = "day"
    total_signals: int
    elapsed_ms: float
    horizon_stats: list[HorizonStat]
    monthly_counts: list[MonthlySignalCount]
    recent_signals: list[HistoricalSignalRecord]


class SyncStatus(BaseModel):
    """A 股行情同步任务实时状态 / Real-time A-share market data synchronization status."""

    running: bool = False
    mode: Literal[
        "idle",
        "seed",
        "snapshot",
        "symbols",
        "sample",
        "backfill",
        "progressive",
        "repair",
    ] = "idle"
    completed: int = 0
    total: int = 0
    current_symbol: str = ""
    message: str = "就绪"
    errors: list[str] = Field(default_factory=list)


_COMMODITY_SYM_RE = re.compile(r"^[A-Z0-9_.]+$")


def normalize_commodity_symbol(raw: str, default_sector: str = "CHEM", default_kind: str = "SPOT") -> str:
    """将大宗商品代码归一化为 {SECTOR}.{CODE}.{KIND} 格式（如 CHEM.PTA.SPOT） / Normalize commodity identifier to {SECTOR}.{CODE}.{KIND}, e.g. CHEM.PTA.SPOT."""
    cleaned = (raw or "").strip().upper().replace("-", "_")
    if not cleaned:
        raise ValueError("Empty commodity symbol")
    if not _COMMODITY_SYM_RE.match(cleaned):
        raise ValueError(f"Invalid commodity symbol characters: {raw}")
    parts = [p for p in cleaned.split(".") if p]
    if not parts:
        raise ValueError(f"Invalid commodity symbol: {raw}")
    if len(parts) == 1:
        return f"{default_sector}.{parts[0]}.{default_kind}"
    if len(parts) == 2:
        return f"{parts[0]}.{parts[1]}.{default_kind}"
    return ".".join(parts[:3])


class CommodityMeta(BaseModel):
    """大宗商品/化工品基础元数据模型 / Commodity and chemical product metadata model."""

    symbol: str
    code: str = ""
    name: str
    category: str = "化工"
    asset_type: Literal["spot", "future", "index", "spread"] = "spot"
    unit: str = "元/吨"
    freq: Literal["D", "W"] = "D"
    em_code: str = ""
    sina_fut: str = ""
    sunsirs_code: str = ""
    source: str = "config"


class SpreadLeg(BaseModel):
    """商品价差配方中的单条成分腿（品种与系数） / Single leg (symbol and coefficient) in a commodity spread recipe."""

    symbol: str
    coef: float


class SpreadRecipe(BaseModel):
    """化工/大宗商品合成价差配方定义 / Synthetic commodity spread recipe definition."""

    symbol: str
    name: str
    category: str = "化工价差"
    unit: str = "元/吨"
    legs: list[SpreadLeg]
    constant_offset: float = 0.0
    max_stale_days: int = Field(default=10, ge=1, le=90)
    description: str = ""


class CommodityStockLink(BaseModel):
    """大宗商品与 A 股上市公司映射关系（产品/原材料方向及权重） / Commodity-to-A-share stock linkage (product/raw_material direction & weight)."""

    commodity_symbol: str
    stock_symbol: str
    stock_name: str = ""
    role: Literal["product", "raw_material"] = "product"
    direction: Literal["positive", "cost"] = "positive"
    weight: float = Field(default=1.0, ge=0.0, le=1.0)
    note: str = ""


@dataclass
class StrategyContext:
    """注入策略的跨资产旁路上下文（严格时点对齐，不含未来信息） / Optional side-channel data injected into strategies for point-in-time cross-asset signals."""

    commodity_bars: Any = None
    commodity_stock_map: Any = None
    commodities_meta: Any = None
    spread_recipes: list[SpreadRecipe] = field(default_factory=list)
    valuation_bars: Any = None
    index_bars: Any = None
    market_sentiment: Any = None
    market_sentiment_getter: Any = None

    def resolve_market_sentiment(self) -> Any:
        """按需懒加载并缓存全市场情绪序列 / Lazily resolve and cache the market-wide sentiment series."""
        if self.market_sentiment is not None:
            return self.market_sentiment
        if callable(self.market_sentiment_getter):
            self.market_sentiment = self.market_sentiment_getter()
            return self.market_sentiment
        return None


class BacktestConfig(BaseModel):
    """组合回测参数配置（资金、仓位、止盈止损、交易费率与基准） / Portfolio backtest configuration (capital, positions, TP/SL, fees, and benchmark)."""

    initial_capital: float = Field(default=1_000_000.0, gt=0)
    max_positions: int = Field(default=10, ge=1, le=100)
    hold_days: int = Field(default=5, ge=1, le=250)
    take_profit_pct: float | None = Field(default=15.0, description="止盈比例(%)，None或<=0表示关闭")
    stop_loss_pct: float | None = Field(default=8.0, description="止损比例(%)，None或<=0表示关闭")
    commission_rate: float = Field(default=0.0003, ge=0.0, le=0.05)
    stamp_duty_rate: float = Field(default=0.0005, ge=0.0, le=0.05)
    slippage_rate: float = Field(default=0.001, ge=0.0, le=0.05)
    benchmark_symbol: str = Field(default="000300.SH")


class BacktestCurvePoint(BaseModel):
    """回测净值曲线单日采样点 / Single daily point on the backtest equity curve."""

    trade_date: str
    strategy_nav: float
    benchmark_nav: float | None = None
    drawdown_pct: float
    position_count: int


class BacktestTradeRecord(BaseModel):
    """回测单笔完整买卖交易记录 / Single closed round-trip trade record in backtest."""

    symbol: str
    code: str
    name: str
    signal_date: str
    entry_date: str
    entry_price: float
    exit_date: str
    exit_price: float
    hold_days: int
    return_pct: float
    net_pnl: float
    exit_reason: str


class BacktestMetrics(BaseModel):
    """组合回测绩效汇总指标 / Summary performance metrics for a portfolio backtest."""

    total_return_pct: float
    annual_return_pct: float
    benchmark_return_pct: float | None = None
    excess_return_pct: float | None = None
    max_drawdown_pct: float
    sharpe_ratio: float
    win_rate_pct: float
    profit_loss_ratio: float
    trade_count: int
    avg_hold_days: float
    skipped_limit_or_suspend: int = 0


class BacktestResponse(BaseModel):
    """组合回测接口响应模型 / Portfolio backtest API response model."""

    strategy_id: str
    strategy_name: str
    start_date: str
    end_date: str
    benchmark_symbol: str
    elapsed_ms: float
    config: BacktestConfig
    metrics: BacktestMetrics
    equity_curve: list[BacktestCurvePoint]
    trades: list[BacktestTradeRecord]


class LabSyncStatus(BaseModel):
    """策略工坊同步/生成任务状态 / Strategy lab task status."""

    running: bool = False
    stage: str = "idle"
    completed: int = 0
    total: int = 0
    current_symbol: str = ""
    message: str = "就绪"
    errors: list[str] = Field(default_factory=list)


class CommoditySyncStatus(BaseModel):
    """大宗商品/化工品数据同步状态 / Commodity and chemical data synchronization status."""

    running: bool = False
    mode: Literal["idle", "seed", "all", "symbols", "csv"] = "idle"
    completed: int = 0
    total: int = 0
    current_symbol: str = ""
    message: str = "就绪"
    errors: list[str] = Field(default_factory=list)
