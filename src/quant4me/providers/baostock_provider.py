"""BaoStock 行情与估值数据源提供器，用于历史数据与元数据回退 / BaoStock market & valuation data provider for historical and metadata fallback."""

from __future__ import annotations

import asyncio
import atexit
import datetime as dt
import threading
from typing import Any

import baostock as bs
import polars as pl

from quant4me.core.models import infer_board, infer_is_st, normalize_symbol
from quant4me.providers.base import DataProvider
from quant4me.providers.validator import validate_bars_df

_BS_LOCK = threading.Lock()
_BS_LOGGED_IN = False


def _ensure_bs_session() -> None:
    """确保 BaoStock 全局会话处于已登录状态（需在 _BS_LOCK 内调用） / Ensure BaoStock global session is logged in (call inside _BS_LOCK)."""
    global _BS_LOGGED_IN
    if _BS_LOGGED_IN:
        return
    lg = bs.login()
    if lg.error_code != "0":
        raise RuntimeError(f"baostock login failed: {lg.error_msg}")
    _BS_LOGGED_IN = True


def _reset_bs_session() -> None:
    """登出并重置 BaoStock 全局会话以便重连（需在 _BS_LOCK 内调用） / Logout and reset BaoStock global session for reconnect (call inside _BS_LOCK)."""
    global _BS_LOGGED_IN
    if _BS_LOGGED_IN:
        try:
            bs.logout()
        except Exception:
            pass
    _BS_LOGGED_IN = False


def _atexit_bs_logout() -> None:
    """进程退出时安全登出 BaoStock 会话 / Safely logout BaoStock session on process exit."""
    with _BS_LOCK:
        _reset_bs_session()


atexit.register(_atexit_bs_logout)


def _to_bs_code(symbol: str) -> str:
    """将标准股票代码转换为 BaoStock 格式（如 sh.600000） / Convert normalized symbol to BaoStock format (e.g., sh.600000)."""
    norm = normalize_symbol(symbol)
    code, market = norm.split(".", 1)
    return f"{market.lower()}.{code}"


def _fetch_stock_list_sync() -> pl.DataFrame:
    """同步拉取 BaoStock A 股股票列表 / Synchronously fetch A-share stock list from BaoStock."""
    now_iso = dt.datetime.now().isoformat(timespec="seconds")
    with _BS_LOCK:
        _ensure_bs_session()
        rows: list[dict[str, Any]] = []
        seen: set[str] = set()

        # 优先使用 query_stock_basic()，可同时获取上市日期与状态 / Prefer query_stock_basic() which also returns ipoDate and listing status
        rs_basic = bs.query_stock_basic()
        if rs_basic.error_code != "0":
            _reset_bs_session()
            _ensure_bs_session()
            rs_basic = bs.query_stock_basic()
        if rs_basic.error_code == "0":
            while rs_basic.next():
                item = rs_basic.get_row_data()
                # 字段顺序：代码、名称、上市日期、退市日期、证券类型、上市状态 / fields: code, code_name, ipoDate, outDate, type, status
                if not item:
                    continue
                bs_code = str(item[0]).strip()
                name = str(item[1]).strip() if len(item) > 1 else ""
                ipo_date = str(item[2]).strip() if len(item) > 2 and item[2] else None
                sec_type = str(item[4]).strip() if len(item) > 4 else "1"
                status = str(item[5]).strip() if len(item) > 5 else "1"
                if sec_type != "1" or status != "1":
                    continue
                if not bs_code.startswith(("sh.6", "sz.0", "sz.3", "bj.")):
                    continue
                if name.startswith("PT") or name.endswith("退") or "退市" in name:
                    continue
                market, code = bs_code.split(".", 1)
                norm = normalize_symbol(f"{code}.{market.upper()}")
                if norm in seen:
                    continue
                seen.add(norm)
                rows.append(
                    {
                        "symbol": norm,
                        "code": code,
                        "name": name,
                        "board": infer_board(norm),
                        "list_date": ipo_date,
                        "is_st": infer_is_st(name),
                        "updated_at": now_iso,
                    }
                )
            if rows:
                return pl.DataFrame(rows)

        # 回退至近 10 天内的 query_all_stock 查询 / Fallback to query_all_stock across recent days
        for delta in range(0, 10):
            day = (dt.date.today() - dt.timedelta(days=delta)).isoformat()
            rs = bs.query_all_stock(day=day)
            if rs.error_code != "0":
                continue
            data = []
            while rs.next():
                data.append(rs.get_row_data())
            if data:
                for item in data:
                    bs_code = item[0]
                    name = item[2] if len(item) > 2 else ""
                    if not bs_code.startswith(("sh.6", "sz.0", "sz.3", "bj.")):
                        continue
                    if name.startswith("PT") or name.endswith("退") or "退市" in name:
                        continue
                    market, code = bs_code.split(".", 1)
                    norm = normalize_symbol(f"{code}.{market.upper()}")
                    if norm in seen:
                        continue
                    seen.add(norm)
                    rows.append(
                        {
                            "symbol": norm,
                            "code": code,
                            "name": name,
                            "board": infer_board(norm),
                            "list_date": None,
                            "is_st": infer_is_st(name),
                            "updated_at": now_iso,
                        }
                    )
                break
        return pl.DataFrame(rows) if rows else pl.DataFrame()


def _fetch_daily_bars_sync(
    symbol: str,
    start_date: dt.date,
    end_date: dt.date,
) -> pl.DataFrame:
    """同步拉取单只股票日线行情并计算后复权因子 / Synchronously fetch daily bars and backward adjustment factors for a symbol."""
    norm = normalize_symbol(symbol)
    bs_code = _to_bs_code(norm)
    with _BS_LOCK:
        _ensure_bs_session()
        rs = bs.query_history_k_data_plus(
            bs_code,
            "date,open,high,low,close,preclose,volume,amount,turn,pctChg,isST",
            start_date=start_date.isoformat(),
            end_date=end_date.isoformat(),
            frequency="d",
            adjustflag="3",  # 不复权原始行情 / raw unadjusted
        )
        if rs.error_code != "0":
            _reset_bs_session()
            _ensure_bs_session()
            rs = bs.query_history_k_data_plus(
                bs_code,
                "date,open,high,low,close,preclose,volume,amount,turn,pctChg,isST",
                start_date=start_date.isoformat(),
                end_date=end_date.isoformat(),
                frequency="d",
                adjustflag="3",
            )
            if rs.error_code != "0":
                return pl.DataFrame()
        parsed: list[dict[str, Any]] = []
        while rs.next():
            row = rs.get_row_data()
            if not row or not row[0]:
                continue
            td = dt.date.fromisoformat(row[0])
            o = float(row[1] or 0)
            h = float(row[2] or 0)
            l = float(row[3] or 0)
            c = float(row[4] or 0)
            pre_c = float(row[5] or o)
            # BaoStock 成交量单位为股，统一换算为手（100 股）/ BaoStock volume is in shares (股); convert to lots (手 = 100股)
            vol_lots = round(float(row[6] or 0) / 100.0, 2)
            amount = float(row[7] or 0)
            turn = float(row[8] or 0) if row[8] else 0.0
            pct_chg = float(row[9] or 0) if row[9] else 0.0
            parsed.append(
                {
                    "symbol": norm,
                    "trade_date": td,
                    "open": o,
                    "high": h,
                    "low": l,
                    "close": c,
                    "pre_close": pre_c,
                    "pct_chg": pct_chg,
                    "volume": vol_lots,
                    "amount": amount,
                    "turnover": turn,
                    "adj_factor": 1.0,
                    "is_suspended": vol_lots <= 0,
                }
            )
        if not parsed:
            return pl.DataFrame()

        adj_factors: list[tuple[str, float]] = []
        if not norm.endswith(".BJ"):
            try:
                rs_adj = bs.query_adjust_factor(
                    code=bs_code,
                    start_date="1990-01-01",
                    end_date=end_date.isoformat(),
                )
                if rs_adj.error_code == "0":
                    fields = getattr(rs_adj, "fields", []) or []
                    date_idx = fields.index("dividOperateDate") if "dividOperateDate" in fields else 1
                    back_idx = fields.index("backAdjustFactor") if "backAdjustFactor" in fields else 3
                    while rs_adj.next():
                        arow = rs_adj.get_row_data()
                        if not arow or len(arow) <= max(date_idx, back_idx):
                            continue
                        op_date = str(arow[date_idx] or "").strip()
                        raw_back = str(arow[back_idx] or "").strip()
                        if op_date and raw_back:
                            try:
                                val = float(raw_back)
                                if val > 0:
                                    adj_factors.append((op_date, val))
                            except ValueError:
                                pass
                    adj_factors.sort(key=lambda x: x[0])
            except Exception:
                adj_factors = []

        if adj_factors:
            parsed.sort(key=lambda x: x["trade_date"])
            af_idx = 0
            cur_af = 1.0
            for item in parsed:
                td_str = item["trade_date"].isoformat()
                while af_idx < len(adj_factors) and adj_factors[af_idx][0] <= td_str:
                    cur_af = adj_factors[af_idx][1]
                    af_idx += 1
                item["adj_factor"] = round(cur_af, 6)

        return validate_bars_df(pl.DataFrame(parsed))


_INDEX_NAMES: dict[str, str] = {
    "000300.SH": "沪深300",
    "000905.SH": "中证500",
    "000001.SH": "上证指数",
    "399006.SZ": "创业板指",
}


def _safe_float(val: Any) -> float | None:
    """安全将任意值转换为浮点数，无效值返回 None / Safely convert value to float, returning None if invalid."""
    if val is None:
        return None
    s = str(val).strip()
    if not s or s.lower() in {"nan", "none", "null"}:
        return None
    try:
        num = float(s)
    except ValueError:
        return None
    return num


def _fetch_valuation_bars_sync(
    symbol: str,
    start_date: dt.date,
    end_date: dt.date,
) -> pl.DataFrame:
    """同步拉取个股日频估值指标（PE/PB/PS/PCF 及总市值、流通市值） / Synchronously fetch daily valuation metrics (PE/PB/PS/PCF and market caps)."""
    norm = normalize_symbol(symbol)
    if norm.endswith(".BJ") or norm.startswith("999"):
        return pl.DataFrame()
    bs_code = _to_bs_code(norm)
    with _BS_LOCK:
        _ensure_bs_session()
        rs = bs.query_history_k_data_plus(
            bs_code,
            "date,close,peTTM,pbMRQ,psTTM,pcfNcfTTM",
            start_date=start_date.isoformat(),
            end_date=end_date.isoformat(),
            frequency="d",
            adjustflag="3",
        )
        if rs.error_code != "0":
            _reset_bs_session()
            _ensure_bs_session()
            rs = bs.query_history_k_data_plus(
                bs_code,
                "date,close,peTTM,pbMRQ,psTTM,pcfNcfTTM",
                start_date=start_date.isoformat(),
                end_date=end_date.isoformat(),
                frequency="d",
                adjustflag="3",
            )
            if rs.error_code != "0":
                return pl.DataFrame()
        daily_rows: list[dict[str, Any]] = []
        while rs.next():
            row = rs.get_row_data()
            if not row or not row[0]:
                continue
            close_v = _safe_float(row[1])
            if close_v is None or close_v <= 0:
                continue
            daily_rows.append(
                {
                    "symbol": norm,
                    "trade_date": dt.date.fromisoformat(row[0]),
                    "_close": close_v,
                    "pe_ttm": _safe_float(row[2]),
                    "pb_mrq": _safe_float(row[3]),
                    "ps_ttm": _safe_float(row[4]),
                    "pcf_ttm": _safe_float(row[5]),
                }
            )
        if not daily_rows:
            return pl.DataFrame()

        share_rows: list[dict[str, Any]] = []
        for y in range(start_date.year - 1, end_date.year + 1):
            for q in (1, 2, 3, 4):
                approx_q_end = dt.date(y, q * 3, 28)
                if approx_q_end > end_date + dt.timedelta(days=120):
                    continue
                rs_p = bs.query_profit_data(code=bs_code, year=y, quarter=q)
                if rs_p.error_code != "0":
                    continue
                fields = list(rs_p.fields or [])
                idx_pub = fields.index("pubDate") if "pubDate" in fields else -1
                idx_stat = fields.index("statDate") if "statDate" in fields else -1
                idx_tot = fields.index("totalShare") if "totalShare" in fields else -1
                idx_liq = fields.index("liqaShare") if "liqaShare" in fields else -1
                while rs_p.next():
                    prow = rs_p.get_row_data()
                    pub_str = prow[idx_pub] if idx_pub >= 0 and idx_pub < len(prow) else ""
                    stat_str = prow[idx_stat] if idx_stat >= 0 and idx_stat < len(prow) else ""
                    eff_str = (pub_str or stat_str or "").strip()
                    if not eff_str:
                        continue
                    try:
                        eff_dt = dt.date.fromisoformat(eff_str[:10])
                    except ValueError:
                        continue
                    tot_sh = _safe_float(prow[idx_tot]) if idx_tot >= 0 else None
                    liq_sh = _safe_float(prow[idx_liq]) if idx_liq >= 0 else None
                    if tot_sh is None and liq_sh is None:
                        continue
                    share_rows.append(
                        {
                            "symbol": norm,
                            "eff_date": eff_dt,
                            "total_share": tot_sh,
                            "liqa_share": liq_sh,
                        }
                    )

        daily_df = pl.DataFrame(daily_rows).sort("trade_date")
        if share_rows:
            shares_df = (
                pl.DataFrame(share_rows)
                .unique(subset=["symbol", "eff_date"], keep="last")
                .sort("eff_date")
            )
            joined = daily_df.join_asof(
                shares_df,
                left_on="trade_date",
                right_on="eff_date",
                by="symbol",
                strategy="backward",
            )
            joined = joined.with_columns(
                pl.when(pl.col("total_share").is_not_null())
                .then((pl.col("_close") * pl.col("total_share") / 1e8).round(4))
                .otherwise(None)
                .cast(pl.Float64)
                .alias("total_mv"),
                pl.when(pl.col("liqa_share").is_not_null())
                .then((pl.col("_close") * pl.col("liqa_share") / 1e8).round(4))
                .otherwise(None)
                .cast(pl.Float64)
                .alias("circ_mv"),
            )
        else:
            joined = daily_df.with_columns(
                pl.lit(None).cast(pl.Float64).alias("total_mv"),
                pl.lit(None).cast(pl.Float64).alias("circ_mv"),
            )

        return joined.select(
            [
                "symbol",
                "trade_date",
                "pe_ttm",
                "pb_mrq",
                "ps_ttm",
                "pcf_ttm",
                "total_mv",
                "circ_mv",
                pl.lit("baostock").cast(pl.Utf8).alias("source"),
            ]
        )


def _fetch_index_bars_sync(
    index_symbol: str,
    start_date: dt.date,
    end_date: dt.date,
) -> pl.DataFrame:
    """同步拉取基准指数日线行情 / Synchronously fetch daily bars for a benchmark index."""
    norm = normalize_symbol(index_symbol)
    bs_code = _to_bs_code(norm)
    idx_name = _INDEX_NAMES.get(norm, norm)
    with _BS_LOCK:
        _ensure_bs_session()
        rs = bs.query_history_k_data_plus(
            bs_code,
            "date,open,high,low,close,volume,amount,pctChg",
            start_date=start_date.isoformat(),
            end_date=end_date.isoformat(),
            frequency="d",
            adjustflag="3",
        )
        if rs.error_code != "0":
            _reset_bs_session()
            _ensure_bs_session()
            rs = bs.query_history_k_data_plus(
                bs_code,
                "date,open,high,low,close,volume,amount,pctChg",
                start_date=start_date.isoformat(),
                end_date=end_date.isoformat(),
                frequency="d",
                adjustflag="3",
            )
            if rs.error_code != "0":
                return pl.DataFrame()
        parsed: list[dict[str, Any]] = []
        while rs.next():
            row = rs.get_row_data()
            if not row or not row[0]:
                continue
            close_v = _safe_float(row[4])
            if close_v is None or close_v <= 0:
                continue
            parsed.append(
                {
                    "symbol": norm,
                    "name": idx_name,
                    "trade_date": dt.date.fromisoformat(row[0]),
                    "open": _safe_float(row[1]) or close_v,
                    "high": _safe_float(row[2]) or close_v,
                    "low": _safe_float(row[3]) or close_v,
                    "close": close_v,
                    "volume": _safe_float(row[5]) or 0.0,
                    "amount": _safe_float(row[6]) or 0.0,
                    "pct_chg": _safe_float(row[7]) or 0.0,
                    "source": "baostock",
                }
            )
        return pl.DataFrame(parsed) if parsed else pl.DataFrame()


class BaoStockProvider(DataProvider):
    """BaoStock 数据提供器，作为稳定的历史行情与元数据回退源 / BaoStock provider acting as stable historical & metadata fallback."""

    name = "baostock"

    async def fetch_stock_list(self) -> pl.DataFrame:
        """异步获取 A 股股票列表 / Asynchronously fetch A-share stock list."""
        return await asyncio.wait_for(asyncio.to_thread(_fetch_stock_list_sync), timeout=45.0)

    async def fetch_daily_bars(
        self,
        symbol: str,
        start_date: dt.date,
        end_date: dt.date,
    ) -> pl.DataFrame:
        """异步获取个股日线行情 / Asynchronously fetch daily bars for a symbol."""
        return await asyncio.wait_for(
            asyncio.to_thread(_fetch_daily_bars_sync, symbol, start_date, end_date),
            timeout=20.0,
        )

    async def fetch_valuation_bars(
        self,
        symbol: str,
        start_date: dt.date,
        end_date: dt.date,
    ) -> pl.DataFrame:
        """异步获取个股日频估值序列 / Asynchronously fetch daily valuation series for a symbol."""
        return await asyncio.wait_for(
            asyncio.to_thread(_fetch_valuation_bars_sync, symbol, start_date, end_date),
            timeout=35.0,
        )

    async def fetch_index_bars(
        self,
        index_symbol: str,
        start_date: dt.date,
        end_date: dt.date,
    ) -> pl.DataFrame:
        """异步获取基准指数日线行情 / Asynchronously fetch daily bars for a benchmark index."""
        return await asyncio.wait_for(
            asyncio.to_thread(_fetch_index_bars_sync, index_symbol, start_date, end_date),
            timeout=20.0,
        )
