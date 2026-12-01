from __future__ import annotations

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


def normalize_symbol(code_or_symbol: str) -> str:
    """Normalize A-share ticker code to XXXXXX.SH / XXXXXX.SZ / XXXXXX.BJ."""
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
    return normalize_symbol(symbol).split(".", 1)[0]


def to_tencent_code(symbol: str) -> str:
    norm = normalize_symbol(symbol)
    code, market = norm.split(".", 1)
    return f"{market.lower()}{code}"


def to_eastmoney_secid(symbol: str) -> str:
    norm = normalize_symbol(symbol)
    code, market = norm.split(".", 1)
    if market == "SH":
        return f"1.{code}"
    return f"0.{code}"


def infer_board(symbol: str) -> str:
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
    return "ST" in (name or "").upper()


class UniverseConfig(BaseModel):
    """Universe pre-filter config. Defaults to full A-share coverage except suspended."""

    exclude_suspended: bool = Field(default=True, description="剔除停牌或零成交量标的")
    exclude_st: bool = Field(default=False, description="剔除 ST / *ST 标的")
    min_listed_days: int = Field(default=0, ge=0, description="最小上市天数 (0表示不限制)")
    boards: list[str] = Field(
        default_factory=lambda: list(ALL_BOARDS),
        description="纳入扫描的板块列表",
    )


class StockMeta(BaseModel):
    symbol: str
    code: str
    name: str
    board: str
    list_date: str | None = None
    is_st: bool = False


class SignalHit(BaseModel):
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
    matched_rule: str
    anchor_date: str
    offset_days: int
    anchor_volume: float
    trigger_volume: float
    volume_ratio: float
    extra: dict[str, Any] = Field(default_factory=dict)


class ScreenResponse(BaseModel):
    strategy_id: str
    strategy_name: str
    target_date: str
    start_date: str = ""
    end_date: str = ""
    total_candidates: int
    hit_count: int
    elapsed_ms: float
    hits: list[SignalHit]


class HorizonStat(BaseModel):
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
    month: str
    count: int


class HistoricalSignalRecord(BaseModel):
    symbol: str
    code: str
    name: str
    board: str
    trade_date: str
    anchor_date: str
    offset_days: int
    matched_rule: str
    close: float
    pct_chg: float
    volume_ratio: float
    anchor_volume: float = 0.0
    trigger_volume: float = 0.0
    fwd_ret_1: float | None = None
    fwd_ret_3: float | None = None
    fwd_ret_5: float | None = None
    fwd_ret_10: float | None = None


class EvaluateResponse(BaseModel):
    strategy_id: str
    strategy_name: str
    start_date: str
    end_date: str
    total_signals: int
    elapsed_ms: float
    horizon_stats: list[HorizonStat]
    monthly_counts: list[MonthlySignalCount]
    recent_signals: list[HistoricalSignalRecord]


class SyncStatus(BaseModel):
    running: bool = False
    mode: Literal["idle", "seed", "snapshot", "symbols", "sample", "backfill", "progressive"] = "idle"
    completed: int = 0
    total: int = 0
    current_symbol: str = ""
    message: str = "就绪"
    errors: list[str] = Field(default_factory=list)
