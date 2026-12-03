"""自然语言选股需求解析与 StrategyDSL 生成器（支持本地规则引擎及 OpenAI/Anthropic 大模型）/ Natural-language stock selection parser and StrategyDSL generator supporting local rule engine and OpenAI/Anthropic LLMs."""

from __future__ import annotations

import json
import os
import re
from pathlib import Path
from typing import Any, Literal

import httpx
import yaml
from pydantic import BaseModel, Field

from quant4me.core.models import ALL_BOARDS, UniverseConfig
from quant4me.strategy_lab.dsl import (
    INDICATOR_CATALOG,
    KNOWN_UNSUPPORTED_CATALOG,
    ConditionGroup,
    LeafCondition,
    OperandSpec,
    StrategyDSL,
)


class LLMProviderConfig(BaseModel):
    """大模型或本地规则提供方内部配置 / Internal configuration for an LLM or local rule provider."""

    id: str
    name: str
    protocol: Literal["local_rule", "openai", "anthropic"]
    base_url: str = ""
    model: str = ""
    api_key_env: str = ""
    requires_key: bool = True
    description: str = ""


class LLMProviderPublicInfo(BaseModel):
    """暴露给前端的模型提供方公开信息（不含敏感 Key）/ Public LLM provider metadata exposed to the UI (excludes secret keys)."""

    id: str
    name: str
    protocol: str
    model: str
    requires_key: bool
    configured: bool
    api_key_env: str = ""
    description: str = ""


class UnsupportedRequirement(BaseModel):
    """当前数据域暂不支持的自然语言条件项及替代数据源建议 / Unsupported natural-language requirement item with suggested external data source."""

    field: str
    label: str
    matched_text: str = ""
    suggested_source: str = ""


class RequirementAnalysis(BaseModel):
    """第一阶段自然语言需求分析结果 / Stage-1 natural-language requirement analysis result."""

    required_domains: list[str] = Field(default_factory=lambda: ["bars"])
    estimated_lookback_days: int = Field(default=30, ge=1, le=500)
    unsupported_items: list[UnsupportedRequirement] = Field(default_factory=list)
    cleaned_prompt: str = ""


class GenerationResult(BaseModel):
    """自然语言生成 StrategyDSL 的完整返回结果 / Complete result returned from natural-language StrategyDSL generation."""

    provider_id: str
    provider_name: str
    prompt: str
    analysis: RequirementAnalysis
    dsl: StrategyDSL | None = None


def load_llm_providers(config_path: Path | None = None) -> list[LLMProviderConfig]:
    """从 YAML 配置文件加载模型提供方列表，缺失时回退至内置规则引擎 / Load LLM provider configs from YAML, falling back to local_rule when missing."""
    if config_path is None or not config_path.exists():
        return [
            LLMProviderConfig(
                id="rule_local",
                name="内置规则解析引擎 (免Key直连)",
                protocol="local_rule",
                model="quant4me-rule-v1",
                requires_key=False,
                description="本地确定性中文选股句式解析，无需大模型 API Key 即可验证全流程。",
            )
        ]
    with config_path.open("r", encoding="utf-8") as f:
        raw = yaml.safe_load(f) or {}
    items = raw.get("providers") or []
    return [LLMProviderConfig.model_validate(item) for item in items]


def list_llm_providers(config_path: Path | None = None) -> list[LLMProviderPublicInfo]:
    """列出所有模型提供方及其环境变量 Key 配置状态 / List all LLM providers along with their API key configuration status."""
    configs = load_llm_providers(config_path)
    out: list[LLMProviderPublicInfo] = []
    for cfg in configs:
        configured = True
        if cfg.requires_key:
            env_name = cfg.api_key_env.strip()
            configured = bool(env_name and os.environ.get(env_name, "").strip())
        out.append(
            LLMProviderPublicInfo(
                id=cfg.id,
                name=cfg.name,
                protocol=cfg.protocol,
                model=cfg.model,
                requires_key=cfg.requires_key,
                configured=configured,
                api_key_env=cfg.api_key_env,
                description=cfg.description,
            )
        )
    return out


def _extract_json_block(text: str) -> dict[str, Any]:
    """从大模型返回的 Markdown 或纯文本中提取并解析 JSON 对象 / Extract and parse a JSON object from LLM Markdown or plain-text output."""
    s = (text or "").strip()
    fence = re.search(r"```(?:json)?\s*(\{.*\})\s*```", s, flags=re.DOTALL)
    if fence:
        s = fence.group(1)
    else:
        start = s.find("{")
        end = s.rfind("}")
        if start >= 0 and end > start:
            s = s[start : end + 1]
    return json.loads(s)


def _scan_unsupported_clauses(prompt: str) -> tuple[list[UnsupportedRequirement], str]:
    """扫描并剥离财务、资金流、题材等当前不支持的子句，返回剔除后的文本 / Scan and strip unsupported clauses (financials, fund flow, concepts), returning cleaned prompt."""
    clauses = [c.strip() for c in re.split(r"[，,。；;\n]+", prompt) if c.strip()]
    found: list[UnsupportedRequirement] = []
    seen_fields: set[str] = set()
    kept_clauses: list[str] = []

    for clause in clauses:
        low = clause.lower()
        clause_unsupported = False
        for item in KNOWN_UNSUPPORTED_CATALOG:
            matched_kw = None
            for kw in item["patterns"]:
                if kw.lower() in low:
                    matched_kw = kw
                    break
            if matched_kw:
                clause_unsupported = True
                if item["field"] not in seen_fields:
                    seen_fields.add(item["field"])
                    found.append(
                        UnsupportedRequirement(
                            field=item["field"],
                            label=item["label"],
                            matched_text=clause,
                            suggested_source=item["suggested_source"],
                        )
                    )
        if not clause_unsupported:
            kept_clauses.append(clause)

    cleaned = "，".join(kept_clauses) if kept_clauses else ""
    return found, cleaned


def _build_catalog_prompt_summary() -> str:
    """构建注入 Stage-2 系统提示词的可用指标目录摘要 / Build the supported indicator catalog summary injected into the Stage-2 system prompt."""
    lines = []
    for k, meta in INDICATOR_CATALOG.items():
        lines.append(
            f"- {k}: {meta['label']} (domain={meta['domain']}, default_params={json.dumps(meta['default_params'], ensure_ascii=False)})"
        )
    return "\n".join(lines)


_STAGE1_SYSTEM_PROMPT = """你是 Quant4Mine A股量化策略需求分析器（严格禁止未来函数）。
请先分析用户的自然语言选股需求，识别：
1. required_domains: 仅允许 ["bars"]、["bars", "sentiment"]、["bars", "valuation"] 或 ["bars", "sentiment", "valuation"]
2. estimated_lookback_days: 所需最大历史K线回溯交易日数（整数）
3. unsupported_items: 若用户要求了以下无法通过日线OHLCV、日线派生市场情绪或日频估值(PE_TTM/PB_MRQ/PS_TTM/PCF_TTM/总市值/流通市值)满足的条件（如财务ROE/净利同比、主力资金流/龙虎榜/封单额、北向资金、行业/概念题材、股息率等），列出数组元素 {"field": "...", "label": "...", "matched_text": "...", "suggested_source": "..."}；若全部满足则返回 []。
4. cleaned_prompt: 去掉不支持条件后的剩余可用中文描述。

仅输出合法 JSON 对象，不要包含额外解释。"""

_STAGE2_SYSTEM_PROMPT = f"""你是 Quant4Mine A股量化策略 DSL 生成器（严格禁止未来函数）。
只能使用以下指标目录中的字段与参数：
{_build_catalog_prompt_summary()}

输出 JSON 必须符合 StrategyDSL 结构：
{{
  "strategy_id": "snake_case_id",
  "display_name": "中文策略名称",
  "description": "一句话说明",
  "explanation": ["条件1说明", "条件2说明"],
  "universe": {{
    "exclude_suspended": true,
    "exclude_st": false,
    "min_listed_days": 0,
    "boards": ["sh_main", "sz_main", "chinext", "star", "bse"],
    "period": "day"
  }},
  "root": {{
    "logic": "and",
    "conditions": [
      {{
        "id": "c1",
        "label": "中文条件标题",
        "op": "gt | gte | lt | lte | eq | cross_up | cross_down | is_true | is_false",
        "left": {{"kind": "indicator", "name": "...", "params": {{}}}},
        "right": {{"kind": "constant", "value": 2.0, "param_key": "min_ratio", "param_title": "中文参数名"}},
        "streak_days": 1,
        "within_days": 1
      }}
    ]
  }}
}}
注意：
- 涉及「成交额大于X亿」请用 amount_yi (单位: 亿元)；「总市值/流通市值」单位也是亿元。
- 涉及「低市盈率/PE小于X」建议同时约束 pe_ttm > 0，排除亏损负PE干扰。
- 为可调数值常量设置唯一的 snake_case param_key 与 param_title。
- 仅输出合法 JSON，不要输出 Markdown 或其他多余文本。"""


class LocalRuleAdapter:
    """免 Key 确定性中文选股句式解析器（自然语言 -> StrategyDSL）/ Zero-key deterministic Chinese prompt -> StrategyDSL parser."""

    def analyze(self, prompt: str, ignore_unsupported: bool = False) -> RequirementAnalysis:
        """分析中文提示词所需的数据域、回溯天数及不支持条件 / Analyze required domains, lookback days, and unsupported clauses for a Chinese prompt."""
        unsupported, cleaned = _scan_unsupported_clauses(prompt)
        eff_prompt = cleaned if (ignore_unsupported and cleaned) else prompt
        domains = {"bars"}
        low_p = eff_prompt.lower()
        if any(k in low_p for k in ("市盈率", "pe", "市净率", "pb", "市销率", "ps", "市现率", "pcf", "市值")):
            domains.add("valuation")
        if any(k in low_p for k in ("市场上涨", "上涨家数", "涨跌比", "市场涨停", "超额涨幅")):
            domains.add("sentiment")
        windows = [int(m.group(1)) for m in re.finditer(r"(\d+)\s*[日天]", eff_prompt)]
        lookback = max([20, *windows]) + 10
        if "macd" in eff_prompt.lower():
            lookback = max(lookback, 45)
        return RequirementAnalysis(
            required_domains=sorted(domains),
            estimated_lookback_days=min(500, lookback),
            unsupported_items=[] if ignore_unsupported else unsupported,
            cleaned_prompt=cleaned,
        )

    def _parse_universe(self, text: str) -> UniverseConfig:
        """从自然语言描述中提取板块范围、ST 剔除与上市天数约束 / Extract board filters, ST exclusion, and min listed days into UniverseConfig."""
        boards = list(ALL_BOARDS)
        if any(k in text for k in ("只看创业板", "仅创业板")):
            boards = ["chinext"]
        elif any(k in text for k in ("只看科创板", "仅科创板")):
            boards = ["star"]
        elif any(k in text for k in ("只看主板", "仅主板", "沪深主板")):
            boards = ["sh_main", "sz_main"]
        else:
            if re.search(r"(排除|剔除|不要)[^，,。；;]*创业板", text):
                boards = [b for b in boards if b != "chinext"]
            if re.search(r"(排除|剔除|不要)[^，,。；;]*科创板", text):
                boards = [b for b in boards if b != "star"]
            if re.search(r"(排除|剔除|不要)[^，,。；;]*北交", text):
                boards = [b for b in boards if b != "bse"]

        exclude_st = bool(re.search(r"(剔除|排除|非|不要)\s*\*?st", text, flags=re.IGNORECASE))
        min_listed = 0
        m_list = re.search(r"上市(?:满|超过|大于)\s*(\d+)\s*天", text)
        if m_list:
            min_listed = int(m_list.group(1))
        elif re.search(r"(剔除|排除)次新", text):
            min_listed = 60

        return UniverseConfig(
            exclude_suspended=True,
            exclude_st=exclude_st,
            min_listed_days=min_listed,
            boards=boards or list(ALL_BOARDS),
            period="day",
        )

    def _parse_clause(self, clause: str, idx: int) -> list[LeafCondition]:
        """将单条中文条件子句解析为一个或多个 LeafCondition / Parse a single Chinese condition clause into one or more LeafCondition objects."""
        c = clause.strip()
        low = c.lower()
        leaves: list[LeafCondition] = []

        streak = 1
        within = 1
        m_streak = re.search(r"连续\s*(\d+)\s*[日天]", c)
        if m_streak:
            streak = max(1, min(60, int(m_streak.group(1))))
        m_within = re.search(r"(?:最近|近|过去)\s*(\d+)\s*[日天]内?", c)
        if m_within:
            within = max(1, min(60, int(m_within.group(1))))

        def _leaf(
            label: str,
            op: str,
            left: OperandSpec,
            right: OperandSpec | None = None,
            s: int = streak,
            w: int = within,
        ) -> LeafCondition:
            """构造带自增 ID 与时间窗口参数的 LeafCondition / Build a LeafCondition with auto-incremented ID and temporal parameters."""
            return LeafCondition(
                id=f"c{idx}_{len(leaves) + 1}",
                label=label,
                op=op,  # type: ignore[arg-type]
                left=left,
                right=right,
                streak_days=s,
                within_days=w,
            )

        # 1. 纯股票池过滤子句不生成指标叶子条件 / Pure universe clauses produce no leaf conditions
        if re.search(r"^(剔除|排除|只看|仅|非)\s*(\*?st|创业板|科创板|北交所|主板|次新)", low) and not any(
            k in low for k in ("均线", "ma", "放量", "量比", "市盈率", "pe", "pb", "市值", "涨", "跌", "macd", "kdj", "rsi", "布林")
        ):
            return []

        # 2. 均线金叉/死叉：5日均线上穿10日均线 / Moving average cross: 5日均线上穿10日均线 / MA5金叉MA10
        m_cross = re.search(
            r"(?:ma|ema)?\s*(\d+)\s*[日天]?(?:均线)?\s*(上穿|金叉|下穿|死叉)\s*(?:ma|ema)?\s*(\d+)\s*[日天]?(?:均线)?",
            low,
        )
        if m_cross:
            w1, act, w2 = int(m_cross.group(1)), m_cross.group(2), int(m_cross.group(3))
            ind_name = "ema" if "ema" in low else "ma"
            op = "cross_up" if act in {"上穿", "金叉"} else "cross_down"
            leaves.append(
                _leaf(
                    f"{w1}日均线{'金叉' if op == 'cross_up' else '死叉'}{w2}日均线",
                    op,
                    OperandSpec(kind="indicator", name=ind_name, params={"field": "close", "window": w1}),
                    OperandSpec(kind="indicator", name=ind_name, params={"field": "close", "window": w2}),
                )
            )
            return leaves

        # 3. 多头排列
        if "多头排列" in c:
            leaves.append(
                _leaf(
                    "MA5 大于 MA10",
                    "gt",
                    OperandSpec(kind="indicator", name="ma", params={"field": "close", "window": 5}),
                    OperandSpec(kind="indicator", name="ma", params={"field": "close", "window": 10}),
                )
            )
            leaves.append(
                _leaf(
                    "MA10 大于 MA20",
                    "gt",
                    OperandSpec(kind="indicator", name="ma", params={"field": "close", "window": 10}),
                    OperandSpec(kind="indicator", name="ma", params={"field": "close", "window": 20}),
                )
            )
            return leaves

        # 4. 站上 / 跌破 N日均线
        m_ma = re.search(r"(站上|高于|突破|大于|跌破|低于|小于)\s*(?:ma|ema)?\s*(\d+)\s*[日天]?(?:均线)?", low)
        if m_ma and ("均线" in c or "ma" in low or "ema" in low):
            act, win = m_ma.group(1), int(m_ma.group(2))
            ind_name = "ema" if "ema" in low else "ma"
            op = "gt" if act in {"站上", "高于", "突破", "大于"} else "lt"
            leaves.append(
                _leaf(
                    f"收盘价{'站上' if op == 'gt' else '跌破'}{win}日均线",
                    op,
                    OperandSpec(kind="indicator", name="close"),
                    OperandSpec(kind="indicator", name=ind_name, params={"field": "close", "window": win}),
                )
            )
            return leaves

        # 5. MACD / KDJ / RSI / BOLL
        if "macd" in low:
            if "死叉" in c or "下穿" in c:
                leaves.append(
                    _leaf(
                        "MACD 死叉",
                        "cross_down",
                        OperandSpec(kind="indicator", name="macd_dif"),
                        OperandSpec(kind="indicator", name="macd_dea"),
                    )
                )
            elif "红柱" in c or "零轴上" in c or "水上" in c:
                leaves.append(
                    _leaf(
                        "MACD HIST > 0",
                        "gt",
                        OperandSpec(kind="indicator", name="macd_hist"),
                        OperandSpec(kind="constant", value=0.0, param_key=f"macd_hist_min_{idx}", param_title="MACD柱最小值"),
                    )
                )
            else:
                leaves.append(
                    _leaf(
                        "MACD 金叉",
                        "cross_up",
                        OperandSpec(kind="indicator", name="macd_dif"),
                        OperandSpec(kind="indicator", name="macd_dea"),
                    )
                )
            return leaves

        if "kdj" in low:
            if "死叉" in c:
                leaves.append(
                    _leaf(
                        "KDJ 死叉",
                        "cross_down",
                        OperandSpec(kind="indicator", name="kdj_k"),
                        OperandSpec(kind="indicator", name="kdj_d"),
                    )
                )
            elif "超卖" in c:
                leaves.append(
                    _leaf(
                        "KDJ J值超卖",
                        "lt",
                        OperandSpec(kind="indicator", name="kdj_j"),
                        OperandSpec(kind="constant", value=20.0, param_key=f"kdj_j_max_{idx}", param_title="KDJ J值上限"),
                    )
                )
            else:
                leaves.append(
                    _leaf(
                        "KDJ 金叉",
                        "cross_up",
                        OperandSpec(kind="indicator", name="kdj_k"),
                        OperandSpec(kind="indicator", name="kdj_d"),
                    )
                )
            return leaves

        if "rsi" in low:
            m_rsi = re.search(r"(大于|高于|超过|小于|低于|>|<)\s*(\d+(?:\.\d+)?)", low)
            val = float(m_rsi.group(2)) if m_rsi else 30.0
            op = "gt" if (m_rsi and m_rsi.group(1) in {"大于", "高于", "超过", ">"}) else "lt"
            leaves.append(
                _leaf(
                    f"RSI {'大于' if op == 'gt' else '小于'} {val}",
                    op,
                    OperandSpec(kind="indicator", name="rsi", params={"window": 14}),
                    OperandSpec(kind="constant", value=val, param_key=f"rsi_thresh_{idx}", param_title="RSI 阈值"),
                )
            )
            return leaves

        if "布林" in c or "boll" in low:
            if "下轨" in c:
                op = "lt" if any(k in c for k in ("跌破", "低于", "小于")) else "gt"
                leaves.append(
                    _leaf(
                        f"收盘价{'跌破' if op == 'lt' else '站上'}布林下轨",
                        op,
                        OperandSpec(kind="indicator", name="close"),
                        OperandSpec(kind="indicator", name="boll_lower"),
                    )
                )
            elif "收口" in c:
                leaves.append(
                    _leaf(
                        "布林带宽收窄 (<12%)",
                        "lt",
                        OperandSpec(kind="indicator", name="boll_width"),
                        OperandSpec(kind="constant", value=12.0, param_key=f"boll_width_max_{idx}", param_title="布林带宽上限(%)"),
                    )
                )
            else:
                leaves.append(
                    _leaf(
                        "收盘价突破布林上轨",
                        "gt",
                        OperandSpec(kind="indicator", name="close"),
                        OperandSpec(kind="indicator", name="boll_upper"),
                    )
                )
            return leaves

        # 6. 涨停 / 跌停 / 炸板 / 连板 / K线形态
        def _extract_num(text: str, default: float) -> float:
            """从子句中提取数值常量（忽略 N 日/天 字样）/ Extract a numeric threshold from text while ignoring 'N日/天' patterns."""
            cleaned = re.sub(r"\d+\s*[日天]", "", text)
            m = re.search(r"(-?\d+(?:\.\d+)?)", cleaned)
            return float(m.group(1)) if m else default

        if "炸板" in c:
            is_false = any(k in c for k in ("不", "非", "排除", "剔除", "去掉", "未", "无"))
            leaves.append(
                _leaf(
                    "排除炸板" if is_false else "当日炸板",
                    "is_false" if is_false else "is_true",
                    OperandSpec(kind="indicator", name="is_fried_board"),
                )
            )
            return leaves
        if "连板" in c:
            m_st = re.search(r"(\d+)\s*连板", c)
            st_val = float(m_st.group(1)) if m_st else 2.0
            leaves.append(
                _leaf(
                    f"连板天数 >= {int(st_val)}",
                    "gte",
                    OperandSpec(kind="indicator", name="limit_up_streak"),
                    OperandSpec(kind="constant", value=st_val, param_key=f"streak_min_{idx}", param_title="最小连板天数"),
                )
            )
            return leaves
        if "锤子线" in c:
            leaves.append(_leaf("锤子线形态", "is_true", OperandSpec(kind="indicator", name="is_hammer")))
            return leaves
        if "阳包阴" in c or "看涨吞没" in c:
            leaves.append(_leaf("看涨吞没(阳包阴)", "is_true", OperandSpec(kind="indicator", name="is_bullish_engulfing")))
            return leaves
        if "反包" in c:
            leaves.append(_leaf("反包阳线", "is_true", OperandSpec(kind="indicator", name="is_bullish_reversal")))
            return leaves
        if "涨停" in c:
            leaves.append(
                _leaf("触发涨停", "is_true", OperandSpec(kind="indicator", name="is_limit_up"))
            )
            return leaves
        if "跌停" in c:
            leaves.append(
                _leaf("触发跌停", "is_true", OperandSpec(kind="indicator", name="is_limit_down"))
            )
            return leaves

        # 6b. ATR / ADX / MFI / CCI / 乖离率 / 波动率 / 量价相关 / 市场情绪
        if "atr" in low:
            val = _extract_num(c, 3.0)
            op = "lte" if any(k in c for k in ("小于", "低于")) else "gte"
            leaves.append(
                _leaf(
                    f"ATR波动率 {'<=' if op == 'lte' else '>='} {val}%",
                    op,
                    OperandSpec(kind="indicator", name="atr_pct", params={"window": 14}),
                    OperandSpec(kind="constant", value=val, param_key=f"atr_pct_{idx}", param_title="ATR波动率阈值(%)"),
                )
            )
            return leaves
        if "adx" in low:
            val = _extract_num(c, 20.0)
            op = "lte" if any(k in c for k in ("小于", "低于")) else "gte"
            leaves.append(
                _leaf(
                    f"ADX趋势强度 {'<=' if op == 'lte' else '>='} {val}",
                    op,
                    OperandSpec(kind="indicator", name="adx", params={"window": 14}),
                    OperandSpec(kind="constant", value=val, param_key=f"adx_{idx}", param_title="ADX趋势强度阈值"),
                )
            )
            return leaves
        if "mfi" in low:
            val = _extract_num(c, 50.0)
            op = "lte" if any(k in c for k in ("小于", "低于", "超卖")) else "gte"
            leaves.append(
                _leaf(
                    f"MFI资金流 {'<=' if op == 'lte' else '>='} {val}",
                    op,
                    OperandSpec(kind="indicator", name="mfi", params={"window": 14}),
                    OperandSpec(kind="constant", value=val, param_key=f"mfi_{idx}", param_title="MFI阈值"),
                )
            )
            return leaves
        if "cci" in low:
            val = _extract_num(c, 100.0)
            op = "lte" if any(k in c for k in ("小于", "低于", "超卖")) else "gte"
            leaves.append(
                _leaf(
                    f"CCI {'<=' if op == 'lte' else '>='} {val}",
                    op,
                    OperandSpec(kind="indicator", name="cci", params={"window": 14}),
                    OperandSpec(kind="constant", value=val, param_key=f"cci_{idx}", param_title="CCI阈值"),
                )
            )
            return leaves
        if "乖离率" in c or "bias" in low:
            val = _extract_num(c, 5.0)
            op = "lte" if any(k in c for k in ("小于", "低于")) else "gte"
            leaves.append(
                _leaf(
                    f"20日均线乖离率 {'<=' if op == 'lte' else '>='} {val}%",
                    op,
                    OperandSpec(kind="indicator", name="bias_n", params={"window": 20}),
                    OperandSpec(kind="constant", value=val, param_key=f"bias_{idx}", param_title="乖离率阈值(%)"),
                )
            )
            return leaves
        if "波动率" in c:
            val = _extract_num(c, 3.0)
            op = "lte" if any(k in c for k in ("小于", "低于", "低波动")) else "gte"
            leaves.append(
                _leaf(
                    f"20日收益波动率 {'<=' if op == 'lte' else '>='} {val}%",
                    op,
                    OperandSpec(kind="indicator", name="volatility_n", params={"window": 20}),
                    OperandSpec(kind="constant", value=val, param_key=f"vol_std_{idx}", param_title="波动率阈值(%)"),
                )
            )
            return leaves
        if "量价相关" in c:
            val = _extract_num(c, 0.3)
            op = "lte" if any(k in c for k in ("小于", "低于", "负相关")) else "gte"
            leaves.append(
                _leaf(
                    f"20日量价相关系数 {'<=' if op == 'lte' else '>='} {val}",
                    op,
                    OperandSpec(kind="indicator", name="corr_close_vol_n", params={"window": 20}),
                    OperandSpec(kind="constant", value=val, param_key=f"corr_cv_{idx}", param_title="量价相关系数阈值"),
                )
            )
            return leaves
        if "市场上涨" in c or "上涨家数占比" in c:
            val = _extract_num(c, 40.0)
            op = "lte" if any(k in c for k in ("小于", "低于")) else "gte"
            leaves.append(
                _leaf(
                    f"全市场上涨家数占比 {'<=' if op == 'lte' else '>='} {val}%",
                    op,
                    OperandSpec(kind="indicator", name="mkt_adv_ratio"),
                    OperandSpec(kind="constant", value=val, param_key=f"mkt_adv_{idx}", param_title="市场上涨占比阈值(%)"),
                )
            )
            return leaves
        if "市场涨停" in c:
            val = _extract_num(c, 30.0)
            op = "lte" if any(k in c for k in ("小于", "低于")) else "gte"
            leaves.append(
                _leaf(
                    f"全市场涨停家数 {'<=' if op == 'lte' else '>='} {int(val)}",
                    op,
                    OperandSpec(kind="indicator", name="mkt_limit_up_cnt"),
                    OperandSpec(kind="constant", value=val, param_key=f"mkt_lu_{idx}", param_title="市场涨停家数阈值"),
                )
            )
            return leaves

        # 7. 新高 / 新低
        m_hl = re.search(r"(\d+)\s*[日天]?\s*(新高|新低)", c)
        if m_hl:
            win, kind = int(m_hl.group(1)), m_hl.group(2)
            if kind == "新高":
                leaves.append(
                    _leaf(
                        f"收盘突破前{win}日新高",
                        "gt",
                        OperandSpec(kind="indicator", name="close"),
                        OperandSpec(kind="indicator", name="prev_high_n", params={"window": win}),
                    )
                )
            else:
                leaves.append(
                    _leaf(
                        f"收盘跌破前{win}日新低",
                        "lt",
                        OperandSpec(kind="indicator", name="close"),
                        OperandSpec(kind="indicator", name="prev_low_n", params={"window": win}),
                    )
                )
            return leaves

        # 8. Volume ratio / 放量 / 缩量
        if any(k in c for k in ("放量", "量比", "缩量")):
            if "缩量" in c and not re.search(r"(\d+(?:\.\d+)?)\s*倍", c):
                leaves.append(
                    _leaf(
                        "5日缩量 (量比 <= 0.7)",
                        "lte",
                        OperandSpec(kind="indicator", name="vol_ratio", params={"metric": "volume", "window": 5}),
                        OperandSpec(kind="constant", value=0.7, param_key=f"shrink_ratio_{idx}", param_title="缩量最大量比"),
                    )
                )
                return leaves
            cleaned_vol_c = re.sub(r"[Tt]\s*[+-]\s*\d+", "", c)
            m_vr = re.search(r"(\d+(?:\.\d+)?)\s*倍", cleaned_vol_c) or re.search(
                r"(?:量比|放量)[^0-9]*(\d+(?:\.\d+)?)", cleaned_vol_c
            )
            ratio = float(m_vr.group(1)) if m_vr else 2.0
            op = "lte" if any(k in c for k in ("小于", "低于")) else "gte"
            leaves.append(
                _leaf(
                    f"5日量比 {'<=' if op == 'lte' else '>='} {ratio}倍",
                    op,
                    OperandSpec(kind="indicator", name="vol_ratio", params={"metric": "volume", "window": 5}),
                    OperandSpec(kind="constant", value=ratio, param_key=f"vol_ratio_{idx}", param_title="量比阈值(倍)"),
                )
            )
            return leaves

        # 9. 换手率 / 成交额 / 振幅
        if "换手率" in c:
            m_v = re.search(r"(\d+(?:\.\d+)?)", c)
            val = float(m_v.group(1)) if m_v else 3.0
            op = "lte" if any(k in c for k in ("小于", "低于")) else "gte"
            leaves.append(
                _leaf(
                    f"换手率 {'<=' if op == 'lte' else '>='} {val}%",
                    op,
                    OperandSpec(kind="indicator", name="turnover"),
                    OperandSpec(kind="constant", value=val, param_key=f"turnover_{idx}", param_title="换手率阈值(%)"),
                )
            )
            return leaves

        if "成交额" in c:
            m_v = re.search(r"(\d+(?:\.\d+)?)", c)
            val = float(m_v.group(1)) if m_v else 1.0
            if "万" in c and "亿" not in c:
                val = round(val / 10000.0, 4)
            op = "lte" if any(k in c for k in ("小于", "低于")) else "gte"
            leaves.append(
                _leaf(
                    f"成交额 {'<=' if op == 'lte' else '>='} {val}亿元",
                    op,
                    OperandSpec(kind="indicator", name="amount_yi"),
                    OperandSpec(kind="constant", value=val, param_key=f"amount_yi_{idx}", param_title="成交额阈值(亿元)"),
                )
            )
            return leaves

        if "振幅" in c:
            m_v = re.search(r"(\d+(?:\.\d+)?)", c)
            val = float(m_v.group(1)) if m_v else 5.0
            op = "lte" if any(k in c for k in ("小于", "低于")) else "gte"
            leaves.append(
                _leaf(
                    f"日振幅 {'<=' if op == 'lte' else '>='} {val}%",
                    op,
                    OperandSpec(kind="indicator", name="amplitude"),
                    OperandSpec(kind="constant", value=val, param_key=f"amplitude_{idx}", param_title="振幅阈值(%)"),
                )
            )
            return leaves

        # 10. Valuation: PE / PB / PS / PCF / 总市值 / 流通市值
        val_specs = [
            (("市盈率", "pe"), "pe_ttm", "市盈率 PE(TTM)", True),
            (("市净率", "pb"), "pb_mrq", "市净率 PB(MRQ)", True),
            (("市销率", "ps"), "ps_ttm", "市销率 PS(TTM)", True),
            (("市现率", "pcf"), "pcf_ttm", "市现率 PCF(TTM)", False),
            (("流通市值",), "circ_mv", "流通市值(亿元)", False),
            (("总市值", "市值"), "total_mv", "总市值(亿元)", False),
        ]
        for kws, field_name, label_name, positive_guard in val_specs:
            if any(k in low for k in kws):
                m_range = re.search(r"(\d+(?:\.\d+)?)\s*(?:到|-|~|至)\s*(\d+(?:\.\d+)?)", c)
                if m_range:
                    v_min, v_max = float(m_range.group(1)), float(m_range.group(2))
                    leaves.append(
                        _leaf(
                            f"{label_name} >= {v_min}",
                            "gte",
                            OperandSpec(kind="indicator", name=field_name),
                            OperandSpec(kind="constant", value=v_min, param_key=f"{field_name}_min_{idx}", param_title=f"{label_name}下限"),
                        )
                    )
                    leaves.append(
                        _leaf(
                            f"{label_name} <= {v_max}",
                            "lte",
                            OperandSpec(kind="indicator", name=field_name),
                            OperandSpec(kind="constant", value=v_max, param_key=f"{field_name}_max_{idx}", param_title=f"{label_name}上限"),
                        )
                    )
                    return leaves

                m_num = re.search(r"(\d+(?:\.\d+)?)", c)
                val = float(m_num.group(1)) if m_num else (30.0 if field_name == "pe_ttm" else 3.0 if field_name == "pb_mrq" else 100.0)
                if any(k in c for k in ("大于", "高于", "超过", ">")):
                    op = "gte"
                else:
                    op = "lte"
                if positive_guard and op == "lte":
                    leaves.append(
                        _leaf(
                            f"{label_name} > 0 (剔除负值)",
                            "gt",
                            OperandSpec(kind="indicator", name=field_name),
                            OperandSpec(kind="constant", value=0.0),
                        )
                    )
                leaves.append(
                    _leaf(
                        f"{label_name} {'<=' if op == 'lte' else '>='} {val}",
                        op,
                        OperandSpec(kind="indicator", name=field_name),
                        OperandSpec(kind="constant", value=val, param_key=f"{field_name}_thresh_{idx}", param_title=f"{label_name}阈值"),
                    )
                )
                return leaves

        # 11. N日涨跌幅 / 当日涨跌幅 / 上涨 / 下跌
        m_ret_n = re.search(r"(\d+)\s*[日天]\s*(?:累计)?(?:涨幅|涨跌幅)[^0-9\-]*(-?\d+(?:\.\d+)?)", c)
        if m_ret_n:
            win, pct = int(m_ret_n.group(1)), float(m_ret_n.group(2))
            op = "lte" if any(k in c for k in ("小于", "低于")) else "gte"
            leaves.append(
                _leaf(
                    f"{win}日涨跌幅 {'<=' if op == 'lte' else '>='} {pct}%",
                    op,
                    OperandSpec(kind="indicator", name="ret_n", params={"window": win}),
                    OperandSpec(kind="constant", value=pct, param_key=f"ret_{win}d_{idx}", param_title=f"{win}日涨跌幅阈值(%)"),
                )
            )
            return leaves

        if any(k in c for k in ("涨幅", "涨跌幅", "上涨", "收阳", "收盘红", "收红", "红盘", "阳线", "下跌", "收阴", "收绿", "绿盘")):
            stripped_c = re.sub(r"(?:最近|近|过去|连续)\s*\d+\s*[日天]内?", "", c)
            m_pct = re.search(r"(-?\d+(?:\.\d+)?)\s*%?", stripped_c)
            if any(k in c for k in ("下跌", "收阴", "收绿", "绿盘")):
                pct = float(m_pct.group(1)) if m_pct else 0.0
                if pct > 0 and "跌" in c:
                    pct = -pct
                leaves.append(
                    _leaf(
                        f"日涨跌幅 < {pct}%",
                        "lt",
                        OperandSpec(kind="indicator", name="pct_chg"),
                        OperandSpec(kind="constant", value=pct, param_key=f"pct_chg_max_{idx}", param_title="最大日涨跌幅(%)"),
                    )
                )
            else:
                pct = float(m_pct.group(1)) if m_pct else 0.0
                op = "lte" if any(k in c for k in ("小于", "低于")) else "gte"
                if m_pct is None:
                    op = "gt"
                    pct = 0.0
                leaves.append(
                    _leaf(
                        f"日涨跌幅 {'>' if op == 'gt' else '<=' if op == 'lte' else '>='} {pct}%",
                        op,
                        OperandSpec(kind="indicator", name="pct_chg"),
                        OperandSpec(kind="constant", value=pct, param_key=f"pct_chg_{idx}", param_title="日涨跌幅阈值(%)"),
                    )
                )
            return leaves

        return leaves

    def synthesize_dsl(self, prompt: str, strategy_id: str = "lab_draft") -> StrategyDSL:
        """将完整中文选股描述合成为结构化 StrategyDSL / Synthesize a complete Chinese stock selection prompt into a structured StrategyDSL."""
        universe = self._parse_universe(prompt)
        or_parts = [p.strip() for p in re.split(r"或者|或(?=\s*[^，,]*)", prompt) if p.strip()]
        if len(or_parts) <= 1:
            clauses = [c.strip() for c in re.split(r"[，,。；;\n]+|且|并且|同时", prompt) if c.strip()]
            leaves: list[Any] = []
            idx = 1
            for cl in clauses:
                parsed = self._parse_clause(cl, idx)
                if parsed:
                    leaves.extend(parsed)
                    idx += 1
            if not leaves:
                leaves.append(
                    LeafCondition(
                        id="c1",
                        label="放量上涨 (兜底默认规则)",
                        op="gte",
                        left=OperandSpec(kind="indicator", name="vol_ratio", params={"metric": "volume", "window": 5}),
                        right=OperandSpec(kind="constant", value=1.8, param_key="min_vol_ratio", param_title="5日最小量比"),
                    )
                )
                leaves.append(
                    LeafCondition(
                        id="c2",
                        label="日涨跌幅 >= 2%",
                        op="gte",
                        left=OperandSpec(kind="indicator", name="pct_chg"),
                        right=OperandSpec(kind="constant", value=2.0, param_key="min_pct_chg", param_title="最小日涨幅(%)"),
                    )
                )
            root = ConditionGroup(logic="and", conditions=leaves)
        else:
            or_nodes: list[Any] = []
            idx = 1
            for part in or_parts:
                sub_clauses = [c.strip() for c in re.split(r"[，,。；;\n]+|且|并且|同时", part) if c.strip()]
                sub_leaves: list[Any] = []
                for cl in sub_clauses:
                    parsed = self._parse_clause(cl, idx)
                    if parsed:
                        sub_leaves.extend(parsed)
                        idx += 1
                if len(sub_leaves) == 1:
                    or_nodes.append(sub_leaves[0])
                elif len(sub_leaves) > 1:
                    or_nodes.append(ConditionGroup(logic="and", conditions=sub_leaves))
            root = ConditionGroup(logic="or", conditions=or_nodes)

        explanation = [leaf.label for leaf in StrategyDSL(root=root).iter_leaves() if leaf.label]
        short_title = prompt.strip().replace("\n", " ")[:24]
        return StrategyDSL(
            strategy_id=strategy_id,
            display_name=f"AI策略: {short_title}" if short_title else "AI 实验策略",
            description=prompt.strip(),
            explanation=explanation,
            universe=universe,
            root=root,
        )


async def _call_openai_chat(
    cfg: LLMProviderConfig,
    system_prompt: str,
    user_prompt: str,
    transport: httpx.AsyncBaseTransport | None = None,
) -> str:
    """异步调用 OpenAI 兼容 Chat Completions 接口 / Call an OpenAI-compatible Chat Completions endpoint asynchronously."""
    api_key = os.environ.get(cfg.api_key_env, "").strip() if cfg.api_key_env else "ollama"
    if cfg.requires_key and not api_key:
        raise RuntimeError(f"未检测到环境变量 {cfg.api_key_env}，请先配置 API Key 或切换为「内置规则解析引擎」")
    headers = {"Content-Type": "application/json"}
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"
    url = cfg.base_url.rstrip("/") + "/chat/completions"
    payload = {
        "model": cfg.model,
        "temperature": 0.1,
        "messages": [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_prompt},
        ],
    }
    async with httpx.AsyncClient(timeout=45.0, transport=transport) as client:
        resp = await client.post(url, headers=headers, json=payload)
        resp.raise_for_status()
        data = resp.json()
    return str(data["choices"][0]["message"]["content"])


async def _call_anthropic_messages(
    cfg: LLMProviderConfig,
    system_prompt: str,
    user_prompt: str,
    transport: httpx.AsyncBaseTransport | None = None,
) -> str:
    """异步调用 Anthropic Messages 接口 / Call an Anthropic Messages API endpoint asynchronously."""
    api_key = os.environ.get(cfg.api_key_env, "").strip()
    if cfg.requires_key and not api_key:
        raise RuntimeError(f"未检测到环境变量 {cfg.api_key_env}，请先配置 API Key 或切换为「内置规则解析引擎」")
    headers = {
        "Content-Type": "application/json",
        "x-api-key": api_key,
        "anthropic-version": "2023-06-01",
    }
    url = cfg.base_url.rstrip("/") + "/messages"
    payload = {
        "model": cfg.model,
        "max_tokens": 2048,
        "temperature": 0.1,
        "system": system_prompt,
        "messages": [{"role": "user", "content": user_prompt}],
    }
    async with httpx.AsyncClient(timeout=45.0, transport=transport) as client:
        resp = await client.post(url, headers=headers, json=payload)
        resp.raise_for_status()
        data = resp.json()
    blocks = data.get("content") or []
    return "".join(str(b.get("text", "")) for b in blocks if b.get("type") == "text")


async def generate_strategy_from_prompt(
    prompt: str,
    provider_id: str = "rule_local",
    config_path: Path | None = None,
    ignore_unsupported: bool = False,
    transport: httpx.AsyncBaseTransport | None = None,
) -> GenerationResult:
    """两阶段自然语言选股策略生成入口（需求与不支持检查 -> DSL 合成）/ Two-stage natural-language strategy generator (requirement analysis -> DSL synthesis)."""
    clean_prompt = (prompt or "").strip()
    if not clean_prompt:
        raise ValueError("请输入选股策略的自然语言描述")

    providers = {p.id: p for p in load_llm_providers(config_path)}
    if provider_id not in providers:
        raise ValueError(f"未知的模型提供方: {provider_id}")
    cfg = providers[provider_id]

    local_engine = LocalRuleAdapter()

    if cfg.protocol == "local_rule":
        analysis = local_engine.analyze(clean_prompt, ignore_unsupported=ignore_unsupported)
        if analysis.unsupported_items and not ignore_unsupported:
            return GenerationResult(
                provider_id=cfg.id,
                provider_name=cfg.name,
                prompt=clean_prompt,
                analysis=analysis,
                dsl=None,
            )
        target_text = analysis.cleaned_prompt if (ignore_unsupported and analysis.cleaned_prompt) else clean_prompt
        dsl = local_engine.synthesize_dsl(target_text)
        return GenerationResult(
            provider_id=cfg.id,
            provider_name=cfg.name,
            prompt=clean_prompt,
            analysis=analysis,
            dsl=dsl,
        )

    caller = _call_openai_chat if cfg.protocol == "openai" else _call_anthropic_messages

    # 第一阶段：需求与不支持条件检查 / Stage 1: Requirement & Unsupported Check
    stage1_raw = await caller(cfg, _STAGE1_SYSTEM_PROMPT, clean_prompt, transport=transport)
    stage1_obj = _extract_json_block(stage1_raw)
    local_unsup, local_cleaned = _scan_unsupported_clauses(clean_prompt)

    llm_unsup = [
        UnsupportedRequirement.model_validate(u)
        for u in (stage1_obj.get("unsupported_items") or [])
    ]
    merged_unsup: list[UnsupportedRequirement] = []
    seen_fields: set[str] = set()
    for u in [*llm_unsup, *local_unsup]:
        if u.field not in seen_fields:
            seen_fields.add(u.field)
            merged_unsup.append(u)

    eff_cleaned = str(stage1_obj.get("cleaned_prompt") or local_cleaned or "").strip()
    analysis = RequirementAnalysis(
        required_domains=list(stage1_obj.get("required_domains") or ["bars"]),
        estimated_lookback_days=max(5, int(stage1_obj.get("estimated_lookback_days") or 30)),
        unsupported_items=[] if ignore_unsupported else merged_unsup,
        cleaned_prompt=eff_cleaned,
    )

    if analysis.unsupported_items and not ignore_unsupported:
        return GenerationResult(
            provider_id=cfg.id,
            provider_name=cfg.name,
            prompt=clean_prompt,
            analysis=analysis,
            dsl=None,
        )

    # 第二阶段：生成 StrategyDSL / Stage 2: DSL Generation
    target_text = eff_cleaned if (ignore_unsupported and eff_cleaned) else clean_prompt
    stage2_raw = await caller(cfg, _STAGE2_SYSTEM_PROMPT, target_text, transport=transport)
    dsl_dict = _extract_json_block(stage2_raw)
    dsl = StrategyDSL.model_validate(dsl_dict)
    analysis.required_domains = dsl.required_domains()
    analysis.estimated_lookback_days = max(
        analysis.estimated_lookback_days, dsl.required_lookback_days()
    )
    return GenerationResult(
        provider_id=cfg.id,
        provider_name=cfg.name,
        prompt=clean_prompt,
        analysis=analysis,
        dsl=dsl,
    )
