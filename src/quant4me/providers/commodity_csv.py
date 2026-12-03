"""大宗商品 CSV 文件导入解析器，支持长表与万得/百川宽表格式 / Commodity CSV importer supporting long-format and Wind/Baichuan wide-format files."""

from __future__ import annotations

import csv
import datetime as dt
import hashlib
import io
from pathlib import Path
from typing import Any

import polars as pl

from quant4me.core.models import normalize_commodity_symbol

_DATE_COL_ALIASES = {"trade_date", "date", "日期", "时间", "交易日期"}
_SYMBOL_COL_ALIASES = {"symbol", "code", "品种", "品种代码", "代码"}
_PRICE_COL_ALIASES = {"price", "close", "spot", "spot_price", "价格", "现货价", "参考价", "收盘价"}
_FUT_COL_ALIASES = {"ref_futures_price", "futures", "futures_price", "期货价", "主力期货"}


def _decode_bytes(raw_bytes: bytes, encoding: str | None = None) -> str:
    """按指定编码或常见中文编码顺序解码原始字节流 / Decode raw bytes using explicit encoding or common Chinese encodings."""
    if encoding:
        return raw_bytes.decode(encoding)
    for enc in ("utf-8-sig", "utf-8", "gb18030", "gbk"):
        try:
            return raw_bytes.decode(enc)
        except UnicodeDecodeError:
            continue
    return raw_bytes.decode("utf-8", errors="replace")


def _parse_date(raw: str) -> dt.date | None:
    """解析多种常见日期字符串为 date 对象 / Parse various date string formats into a date object."""
    s = (raw or "").strip()
    if not s:
        return None
    s = s.replace("/", "-").replace(".", "-")
    if len(s) >= 10:
        s = s[:10]
    for fmt in ("%Y-%m-%d", "%Y-%m-%d"):
        try:
            return dt.datetime.strptime(s, fmt).date()
        except ValueError:
            pass
    if len(s) == 8 and s.isdigit():
        try:
            return dt.date(int(s[:4]), int(s[4:6]), int(s[6:8]))
        except ValueError:
            return None
    return None


def _parse_float(raw: Any) -> float | None:
    """清洗千分位与单位后解析为浮点数，无效值返回 None / Parse numeric string into float after stripping commas and units, or None."""
    if raw is None:
        return None
    s = str(raw).replace(",", "").replace("元/吨", "").strip()
    if not s or s in {"-", "--", "N/A", "nan", "NaN", "null"}:
        return None
    try:
        val = float(s)
        return val if val == val else None
    except ValueError:
        return None


class CsvCommodityImporter:
    """解析长表或万得/百川多列宽表格式的大宗商品 CSV 文件 / Parse long-format or Wind/Baichuan multi-column wide-format commodity CSV files."""

    @staticmethod
    def _build_lookup(meta_df: pl.DataFrame) -> dict[str, str]:
        """根据大宗商品元数据构建名称/代码到标准符号的映射表 / Build name/code-to-symbol lookup dictionary from commodity metadata."""
        lookup: dict[str, str] = {}
        if meta_df.is_empty():
            return lookup
        for r in meta_df.iter_rows(named=True):
            sym = str(r["symbol"]).strip().upper()
            lookup[sym] = sym
            code = str(r.get("code") or "").strip().upper()
            if code:
                lookup[code] = sym
            name = str(r.get("name") or "").strip()
            if name:
                lookup[name.upper()] = sym
                short_name = name.split("(", 1)[0].split("（", 1)[0].strip().upper()
                if short_name:
                    lookup[short_name] = sym
        return lookup

    @classmethod
    def _resolve_symbol(cls, raw_key: str, lookup: dict[str, str]) -> str:
        """将原始品种名称或代码解析为标准大宗商品符号 / Resolve raw commodity name or code into a normalized commodity symbol."""
        k = (raw_key or "").strip()
        if not k:
            raise ValueError("Missing commodity symbol")
        upper = k.upper()
        if upper in lookup:
            return lookup[upper]
        short = k.split("(", 1)[0].split("（", 1)[0].strip().upper()
        if short in lookup:
            return lookup[short]
        for known_key, sym in lookup.items():
            if len(known_key) >= 2 and known_key in upper:
                return sym
        try:
            return normalize_commodity_symbol(k)
        except ValueError:
            digest = hashlib.md5(k.encode("utf-8")).hexdigest()[:6].upper()
            return f"CHEM.C{digest}.SPOT"

    @classmethod
    def parse_csv_bytes(
        cls,
        raw_bytes: bytes,
        meta_df: pl.DataFrame,
        default_symbol: str | None = None,
        encoding: str | None = None,
        source: str = "csv_import",
    ) -> tuple[pl.DataFrame, list[dict[str, str]]]:
        """解析 CSV 字节流并返回 (行情 DataFrame, 新发现的品种元数据列表) / Return (bars_df, discovered_new_meta_rows)."""
        text = _decode_bytes(raw_bytes, encoding=encoding)
        reader = csv.reader(io.StringIO(text))
        all_rows = [row for row in reader if any(cell.strip() for cell in row)]
        if len(all_rows) < 2:
            return pl.DataFrame(), []

        # 查找表头行（前 5 行中首个包含可识别日期列名的行） / Find header row (first row containing a recognizable date header or >=2 columns)
        header_idx = 0
        for idx, row in enumerate(all_rows[:5]):
            norm_cells = {c.strip().lower() for c in row if c.strip()}
            if norm_cells & _DATE_COL_ALIASES:
                header_idx = idx
                break

        headers = [h.strip() for h in all_rows[header_idx]]
        data_rows = all_rows[header_idx + 1 :]
        lookup = cls._build_lookup(meta_df)
        known_symbols = set(meta_df["symbol"].to_list()) if not meta_df.is_empty() else set()

        date_col_idx: int | None = None
        sym_col_idx: int | None = None
        price_col_idx: int | None = None
        fut_col_idx: int | None = None
        extra_col_idx: dict[str, int] = {}

        for i, h in enumerate(headers):
            hl = h.lower()
            if date_col_idx is None and hl in _DATE_COL_ALIASES:
                date_col_idx = i
            elif sym_col_idx is None and hl in _SYMBOL_COL_ALIASES:
                sym_col_idx = i
            elif price_col_idx is None and hl in _PRICE_COL_ALIASES:
                price_col_idx = i
            elif fut_col_idx is None and hl in _FUT_COL_ALIASES:
                fut_col_idx = i
            elif hl in {"open", "high", "low", "volume", "open_interest"}:
                extra_col_idx[hl] = i

        if date_col_idx is None:
            date_col_idx = 0

        parsed_rows: list[dict[str, Any]] = []
        discovered_meta: dict[str, dict[str, str]] = {}

        def _register_meta(sym: str, raw_label: str) -> None:
            """为未收录的导入品种登记默认元数据 / Register default metadata for a newly discovered imported commodity symbol."""
            if sym not in known_symbols and sym not in discovered_meta:
                code = sym.split(".")[1] if "." in sym else sym
                discovered_meta[sym] = {
                    "symbol": sym,
                    "code": code,
                    "name": raw_label.strip() or code,
                    "category": "自定义导入",
                    "asset_type": "spot",
                    "unit": "元/吨",
                    "freq": "D",
                    "em_code": "",
                    "sina_fut": "",
                    "sunsirs_code": "",
                }

        # 模式 A：长表格式（包含显式价格列） / Mode A: Long format (has explicit price column)
        if price_col_idx is not None:
            for row in data_rows:
                if len(row) <= max(date_col_idx, price_col_idx):
                    continue
                td = _parse_date(row[date_col_idx])
                price = _parse_float(row[price_col_idx])
                if td is None or price is None or price <= 0:
                    continue
                raw_sym = (
                    row[sym_col_idx].strip()
                    if sym_col_idx is not None and sym_col_idx < len(row) and row[sym_col_idx].strip()
                    else (default_symbol or "")
                )
                if not raw_sym:
                    raise ValueError("长表 CSV 缺少 symbol 列，请指定 --symbol 参数")
                sym = cls._resolve_symbol(raw_sym, lookup)
                _register_meta(sym, raw_sym)
                fut_p = (
                    _parse_float(row[fut_col_idx])
                    if fut_col_idx is not None and fut_col_idx < len(row)
                    else None
                )
                parsed_rows.append(
                    {
                        "symbol": sym,
                        "trade_date": td,
                        "price": price,
                        "ref_futures_price": fut_p if (fut_p is not None and fut_p > 0) else None,
                        "basis": None,
                        "basis_rate": None,
                        "open": _parse_float(row[extra_col_idx["open"]])
                        if "open" in extra_col_idx and extra_col_idx["open"] < len(row)
                        else None,
                        "high": _parse_float(row[extra_col_idx["high"]])
                        if "high" in extra_col_idx and extra_col_idx["high"] < len(row)
                        else None,
                        "low": _parse_float(row[extra_col_idx["low"]])
                        if "low" in extra_col_idx and extra_col_idx["low"] < len(row)
                        else None,
                        "volume": _parse_float(row[extra_col_idx["volume"]])
                        if "volume" in extra_col_idx and extra_col_idx["volume"] < len(row)
                        else None,
                        "open_interest": _parse_float(row[extra_col_idx["open_interest"]])
                        if "open_interest" in extra_col_idx and extra_col_idx["open_interest"] < len(row)
                        else None,
                        "pct_chg": None,
                        "source": source,
                    }
                )
        else:
            # 模式 B：宽表格式（日期列 + 多列品种价格） / Mode B: Wide format (Date col + multiple commodity columns)
            value_cols = [
                (i, h)
                for i, h in enumerate(headers)
                if i != date_col_idx and h.strip()
            ]
            if not value_cols:
                return pl.DataFrame(), []
            col_sym_map: dict[int, str] = {}
            for i, h in value_cols:
                sym = (
                    normalize_commodity_symbol(default_symbol)
                    if (default_symbol and len(value_cols) == 1)
                    else cls._resolve_symbol(h, lookup)
                )
                col_sym_map[i] = sym
                _register_meta(sym, h)

            for row in data_rows:
                if date_col_idx >= len(row):
                    continue
                td = _parse_date(row[date_col_idx])
                if td is None:
                    continue
                for col_i, sym in col_sym_map.items():
                    if col_i >= len(row):
                        continue
                    price = _parse_float(row[col_i])
                    if price is None or price <= 0:
                        continue
                    parsed_rows.append(
                        {
                            "symbol": sym,
                            "trade_date": td,
                            "price": price,
                            "ref_futures_price": None,
                            "basis": None,
                            "basis_rate": None,
                            "open": None,
                            "high": None,
                            "low": None,
                            "volume": None,
                            "open_interest": None,
                            "pct_chg": None,
                            "source": source,
                        }
                    )

        if not parsed_rows:
            return pl.DataFrame(), []
        df = (
            pl.DataFrame(
                parsed_rows,
                schema_overrides={
                    "symbol": pl.Utf8,
                    "trade_date": pl.Date,
                    "price": pl.Float64,
                    "ref_futures_price": pl.Float64,
                    "basis": pl.Float64,
                    "basis_rate": pl.Float64,
                    "open": pl.Float64,
                    "high": pl.Float64,
                    "low": pl.Float64,
                    "volume": pl.Float64,
                    "open_interest": pl.Float64,
                    "pct_chg": pl.Float64,
                    "source": pl.Utf8,
                },
            )
            .unique(subset=["symbol", "trade_date"], keep="last")
            .sort(["symbol", "trade_date"])
        )
        return df, list(discovered_meta.values())

    @classmethod
    def parse_csv_file(
        cls,
        file_path: str | Path,
        meta_df: pl.DataFrame,
        default_symbol: str | None = None,
        encoding: str | None = None,
    ) -> tuple[pl.DataFrame, list[dict[str, str]]]:
        """从本地路径读取并解析大宗商品 CSV 文件 / Read and parse a commodity CSV file from disk."""
        path = Path(file_path)
        return cls.parse_csv_bytes(
            path.read_bytes(),
            meta_df=meta_df,
            default_symbol=default_symbol,
            encoding=encoding,
            source=f"csv:{path.name}",
        )
