"""
选股结果导出工具模块 / Screening result export utilities.

支持导出带 UTF-8 BOM 的 CSV 文件与通达信/同花顺自选股 TXT 文件 /
Supports exporting UTF-8 with BOM CSV files and Tongdaxin/Tonghuashun block TXT files.
"""

from __future__ import annotations

import csv
import io

from quant4me.core.models import BOARD_LABELS, SignalHit


def export_csv(hits: list[SignalHit]) -> bytes:
    """将命中信号导出为带 BOM 的 UTF-8 CSV 字节流以便 Windows Excel 正常显示中文表头 / Export hits to UTF-8 with BOM CSV so Windows Excel renders Chinese headers cleanly."""
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(
        [
            "股票代码",
            "标准代码",
            "股票名称",
            "板块",
            "是否ST",
            "选股日期",
            "收盘价",
            "涨跌幅(%)",
            "成交量(手)",
            "成交额(元)",
            "换手率(%)",
            "触发规则",
            "基准日T",
            "偏移天数",
            "基准日量能",
            "触发日量能",
            "放量倍数",
        ]
    )
    for h in hits:
        writer.writerow(
            [
                h.code,
                h.symbol,
                h.name,
                BOARD_LABELS.get(h.board, h.board),
                "是" if h.is_st else "否",
                h.trade_date,
                h.close,
                h.pct_chg,
                h.volume,
                h.amount,
                h.turnover,
                h.matched_rule,
                h.anchor_date,
                h.offset_days,
                h.anchor_volume,
                h.trigger_volume,
                h.volume_ratio,
            ]
        )
    return ("\ufeff" + buf.getvalue()).encode("utf-8")


def export_tdx_txt(hits: list[SignalHit]) -> bytes:
    """每行导出一个 6 位纯股票代码用于通达信/同花顺板块导入 / Export bare 6-digit codes one per line for Tongdaxin / Tonghuashun block import."""
    seen: set[str] = set()
    lines: list[str] = []
    for h in hits:
        if h.code not in seen:
            seen.add(h.code)
            lines.append(h.code)
    return ("\r\n".join(lines) + ("\r\n" if lines else "")).encode("utf-8")
