"""AI 策略实验室声明式 DSL Schema 与指标目录定义 / Declarative Strategy DSL schema and supported indicator catalog for AI Strategy Lab."""

from __future__ import annotations

import re
from typing import Any, Literal, Union

from pydantic import BaseModel, ConfigDict, Field, model_validator

from quant4me.core.models import UniverseConfig

STRATEGY_ID_RE = re.compile(r"^[a-z][a-z0-9_]{1,48}$")

INDICATOR_CATALOG: dict[str, dict[str, Any]] = {
    "close": {"label": "收盘价", "domain": "bars", "default_params": {}, "lookback": 1, "is_bool": False},
    "open": {"label": "开盘价", "domain": "bars", "default_params": {}, "lookback": 1, "is_bool": False},
    "high": {"label": "最高价", "domain": "bars", "default_params": {}, "lookback": 1, "is_bool": False},
    "low": {"label": "最低价", "domain": "bars", "default_params": {}, "lookback": 1, "is_bool": False},
    "pct_chg": {"label": "日涨跌幅(%)", "domain": "bars", "default_params": {}, "lookback": 1, "is_bool": False},
    "volume": {"label": "成交量(手)", "domain": "bars", "default_params": {}, "lookback": 1, "is_bool": False},
    "amount": {"label": "成交额(元)", "domain": "bars", "default_params": {}, "lookback": 1, "is_bool": False},
    "amount_yi": {"label": "成交额(亿元)", "domain": "bars", "default_params": {}, "lookback": 1, "is_bool": False},
    "turnover": {"label": "换手率(%)", "domain": "bars", "default_params": {}, "lookback": 1, "is_bool": False},
    "amplitude": {"label": "振幅(%)", "domain": "bars", "default_params": {}, "lookback": 1, "is_bool": False},
    "ma": {"label": "简单均线 MA", "domain": "bars", "default_params": {"field": "close", "window": 20}, "lookback_param": "window", "is_bool": False},
    "ema": {"label": "指数均线 EMA", "domain": "bars", "default_params": {"field": "close", "window": 20}, "lookback_param": "window", "is_bool": False},
    "vol_ma": {"label": "均量线", "domain": "bars", "default_params": {"metric": "volume", "window": 5}, "lookback_param": "window", "is_bool": False},
    "vol_ratio": {"label": "量比(相对N日均量)", "domain": "bars", "default_params": {"metric": "volume", "window": 5}, "lookback_param": "window", "is_bool": False},
    "ret_n": {"label": "N日涨跌幅(%)", "domain": "bars", "default_params": {"window": 5}, "lookback_param": "window", "is_bool": False},
    "high_n": {"label": "N日最高价", "domain": "bars", "default_params": {"window": 20}, "lookback_param": "window", "is_bool": False},
    "prev_high_n": {"label": "前N日最高价(不含当日)", "domain": "bars", "default_params": {"window": 20}, "lookback_param": "window", "is_bool": False},
    "low_n": {"label": "N日最低价", "domain": "bars", "default_params": {"window": 20}, "lookback_param": "window", "is_bool": False},
    "prev_low_n": {"label": "前N日最低价(不含当日)", "domain": "bars", "default_params": {"window": 20}, "lookback_param": "window", "is_bool": False},
    "macd_dif": {"label": "MACD DIF", "domain": "bars", "default_params": {"fast": 12, "slow": 26, "signal": 9}, "lookback": 40, "is_bool": False},
    "macd_dea": {"label": "MACD DEA", "domain": "bars", "default_params": {"fast": 12, "slow": 26, "signal": 9}, "lookback": 40, "is_bool": False},
    "macd_hist": {"label": "MACD 柱(HIST)", "domain": "bars", "default_params": {"fast": 12, "slow": 26, "signal": 9}, "lookback": 40, "is_bool": False},
    "kdj_k": {"label": "KDJ K值", "domain": "bars", "default_params": {"n": 9, "m1": 3, "m2": 3}, "lookback": 20, "is_bool": False},
    "kdj_d": {"label": "KDJ D值", "domain": "bars", "default_params": {"n": 9, "m1": 3, "m2": 3}, "lookback": 20, "is_bool": False},
    "kdj_j": {"label": "KDJ J值", "domain": "bars", "default_params": {"n": 9, "m1": 3, "m2": 3}, "lookback": 20, "is_bool": False},
    "rsi": {"label": "RSI 相对强弱", "domain": "bars", "default_params": {"window": 14}, "lookback_param": "window", "is_bool": False},
    "boll_mid": {"label": "布林中轨", "domain": "bars", "default_params": {"window": 20, "num_std": 2.0}, "lookback_param": "window", "is_bool": False},
    "boll_upper": {"label": "布林上轨", "domain": "bars", "default_params": {"window": 20, "num_std": 2.0}, "lookback_param": "window", "is_bool": False},
    "boll_lower": {"label": "布林下轨", "domain": "bars", "default_params": {"window": 20, "num_std": 2.0}, "lookback_param": "window", "is_bool": False},
    "boll_width": {"label": "布林带宽(%)", "domain": "bars", "default_params": {"window": 20, "num_std": 2.0}, "lookback_param": "window", "is_bool": False},
    "is_limit_up": {"label": "是否涨停", "domain": "bars", "default_params": {}, "lookback": 1, "is_bool": True},
    "is_limit_down": {"label": "是否跌停", "domain": "bars", "default_params": {}, "lookback": 1, "is_bool": True},
    "boll_pct_b": {"label": "布林%B位置", "domain": "bars", "default_params": {"window": 20, "num_std": 2.0}, "lookback_param": "window", "is_bool": False},
    "atr_pct": {"label": "ATR波动率(%)", "domain": "bars", "default_params": {"window": 14}, "lookback_param": "window", "is_bool": False},
    "adx": {"label": "ADX趋势强度", "domain": "bars", "default_params": {"window": 14}, "lookback_param": "window", "is_bool": False},
    "cci": {"label": "CCI顺势指标", "domain": "bars", "default_params": {"window": 14}, "lookback_param": "window", "is_bool": False},
    "mfi": {"label": "MFI资金流指标", "domain": "bars", "default_params": {"window": 14}, "lookback_param": "window", "is_bool": False},
    "wr": {"label": "威廉指标 WR", "domain": "bars", "default_params": {"window": 14}, "lookback_param": "window", "is_bool": False},
    "obv_norm": {"label": "OBV能量潮比(%)", "domain": "bars", "default_params": {"window": 20}, "lookback_param": "window", "is_bool": False},
    "vwap_bias": {"label": "VWAP偏离度(%)", "domain": "bars", "default_params": {}, "lookback": 1, "is_bool": False},
    "limit_up_streak": {"label": "连板天数", "domain": "bars", "default_params": {}, "lookback": 10, "is_bool": False},
    "is_fried_board": {"label": "是否炸板", "domain": "bars", "default_params": {}, "lookback": 1, "is_bool": True},
    "is_hammer": {"label": "锤子线", "domain": "bars", "default_params": {}, "lookback": 1, "is_bool": True},
    "is_bullish_engulfing": {"label": "看涨吞没(阳包阴)", "domain": "bars", "default_params": {}, "lookback": 2, "is_bool": True},
    "is_bullish_reversal": {"label": "反包阳线", "domain": "bars", "default_params": {}, "lookback": 2, "is_bool": True},
    "upper_shadow_ratio": {"label": "上影线占比", "domain": "bars", "default_params": {}, "lookback": 1, "is_bool": False},
    "lower_shadow_ratio": {"label": "下影线占比", "domain": "bars", "default_params": {}, "lookback": 1, "is_bool": False},
    "volatility_n": {"label": "N日收益波动率(%)", "domain": "bars", "default_params": {"window": 20}, "lookback_param": "window", "is_bool": False},
    "ret_skew_n": {"label": "N日收益偏度", "domain": "bars", "default_params": {"window": 20}, "lookback_param": "window", "is_bool": False},
    "corr_close_vol_n": {"label": "N日量价相关系数", "domain": "bars", "default_params": {"window": 20}, "lookback_param": "window", "is_bool": False},
    "bias_n": {"label": "N日均线乖离率(%)", "domain": "bars", "default_params": {"window": 20}, "lookback_param": "window", "is_bool": False},
    "mkt_adv_ratio": {"label": "全市场上涨家数占比(%)", "domain": "sentiment", "default_params": {}, "lookback": 20, "is_bool": False},
    "mkt_limit_up_cnt": {"label": "全市场涨停家数", "domain": "sentiment", "default_params": {}, "lookback": 5, "is_bool": False},
    "excess_ret_1d": {"label": "相对市场中位数超额涨幅(%)", "domain": "sentiment", "default_params": {}, "lookback": 1, "is_bool": False},
    "pe_ttm": {"label": "市盈率 PE(TTM)", "domain": "valuation", "default_params": {}, "lookback": 1, "is_bool": False},
    "pb_mrq": {"label": "市净率 PB(MRQ)", "domain": "valuation", "default_params": {}, "lookback": 1, "is_bool": False},
    "ps_ttm": {"label": "市销率 PS(TTM)", "domain": "valuation", "default_params": {}, "lookback": 1, "is_bool": False},
    "pcf_ttm": {"label": "市现率 PCF(TTM)", "domain": "valuation", "default_params": {}, "lookback": 1, "is_bool": False},
    "total_mv": {"label": "总市值(亿元)", "domain": "valuation", "default_params": {}, "lookback": 1, "is_bool": False},
    "circ_mv": {"label": "流通市值(亿元)", "domain": "valuation", "default_params": {}, "lookback": 1, "is_bool": False},
}

KNOWN_UNSUPPORTED_CATALOG: list[dict[str, Any]] = [
    {
        "field": "financial_fundamentals",
        "label": "财务报表指标 (ROE / 净利润增长 / 营收增速 / 毛利率 / 负债率)",
        "patterns": ["roe", "净资产收益率", "净利润", "营收", "营业收入", "业绩", "毛利率", "净利率", "资产负债率", "eps", "每股收益", "扣非"],
        "suggested_source": "BaoStock 季频财务表 (query_profit_data / query_growth_data) 或 Tushare fina_indicator",
    },
    {
        "field": "fund_flow",
        "label": "资金流向与盘口数据 (主力资金 / 超大单 / 龙虎榜 / 封单额)",
        "patterns": ["主力资金", "资金净流入", "净流入", "大单", "超大单", "龙虎榜", "游资", "席位", "封单"],
        "suggested_source": "东方财富资金流接口 (push2.eastmoney.com) 或 Tushare moneyflow",
    },
    {
        "field": "northbound",
        "label": "北向资金 / 陆股通持股",
        "patterns": ["北向", "外资", "陆股通", "沪股通", "深股通"],
        "suggested_source": "东方财富沪深港通持股接口或 AKShare stock_hsgt",
    },
    {
        "field": "industry_concept",
        "label": "行业分类 / 概念题材板块",
        "patterns": ["概念", "题材", "申万", "中信行业", "所属行业", "人工智能", "半导体", "新能源", "低空经济", "算力", "医药", "军工", "白酒"],
        "suggested_source": "BaoStock 行业分类 (query_stock_industry) 或 东方财富概念板块接口",
    },
    {
        "field": "dividend",
        "label": "股息率 / 分红派息",
        "patterns": ["股息率", "分红", "派息"],
        "suggested_source": "BaoStock 除权除息表 (query_dividend_data) 或 Tushare daily_basic",
    },
]

ConditionOp = Literal["gt", "gte", "lt", "lte", "eq", "cross_up", "cross_down", "is_true", "is_false"]


class OperandSpec(BaseModel):
    """条件表达式操作数规格（技术指标或可调常量）/ Operand specification in a condition expression (indicator or tunable constant)."""

    kind: Literal["indicator", "constant"]
    name: str | None = None
    params: dict[str, Any] = Field(default_factory=dict)
    value: float | bool | None = None
    param_key: str | None = None
    param_title: str | None = None

    @model_validator(mode="after")
    def _validate_operand(self) -> "OperandSpec":
        """校验操作数类型并补全默认指标参数 / Validate operand fields and populate default indicator parameters."""
        if self.kind == "indicator":
            if not self.name or self.name not in INDICATOR_CATALOG:
                raise ValueError(f"Unsupported indicator name: {self.name}")
            defaults = dict(INDICATOR_CATALOG[self.name].get("default_params") or {})
            defaults.update(self.params or {})
            self.params = defaults
        else:
            if self.value is None:
                raise ValueError("Constant operand requires 'value'")
            if self.param_key and not re.match(r"^[a-z][a-z0-9_]{0,40}$", self.param_key):
                self.param_key = re.sub(r"[^a-z0-9_]", "_", self.param_key.lower()).strip("_") or None
        return self


class LeafCondition(BaseModel):
    """单个原子选股条件节点（支持连续/近期时间窗口语义）/ Atomic leaf condition node supporting streak and within-days temporal semantics."""

    id: str = "cond_1"
    label: str = ""
    op: ConditionOp
    left: OperandSpec
    right: OperandSpec | None = None
    streak_days: int = Field(default=1, ge=1, le=60)
    within_days: int = Field(default=1, ge=1, le=60)

    @model_validator(mode="after")
    def _validate_leaf(self) -> "LeafCondition":
        """校验二元运算符必须提供右操作数 / Ensure binary operators specify a right operand."""
        if self.op in {"is_true", "is_false"}:
            return self
        if self.right is None:
            raise ValueError(f"Operator '{self.op}' requires a right operand")
        return self


class ConditionGroup(BaseModel):
    """逻辑条件组合节点（AND / OR 嵌套树）/ Logical condition group node (nested AND / OR tree)."""

    model_config = ConfigDict(extra="forbid")

    logic: Literal["and", "or"] = "and"
    conditions: list[Union[LeafCondition, "ConditionGroup"]] = Field(default_factory=list)


ConditionGroup.model_rebuild()


class StrategyDSL(BaseModel):
    """完整 AI 选股策略 DSL 定义（含股票池配置与条件树）/ Complete AI stock selection strategy DSL with universe config and condition tree.

    Attributes:
        strategy_id: 策略唯一标识符 / Unique strategy identifier.
        display_name: 策略展示名称 / Strategy display name.
        description: 策略描述 / Strategy description.
        explanation: 条件拆解说明列表 / Human-readable condition explanations.
        universe: 选股范围配置 / Universe filter configuration.
        root: 根逻辑条件组 / Root logical condition group.
    """

    strategy_id: str = Field(default="lab_draft")
    display_name: str = Field(default="AI 生成选股策略")
    description: str = Field(default="")
    explanation: list[str] = Field(default_factory=list)
    universe: UniverseConfig = Field(default_factory=UniverseConfig)
    root: ConditionGroup

    def iter_leaves(self) -> list[LeafCondition]:
        """遍历并返回条件树中的所有叶子条件节点 / Traverse and return all LeafCondition nodes in the tree."""
        leaves: list[LeafCondition] = []

        def _walk(node: Union[LeafCondition, ConditionGroup]) -> None:
            """递归遍历条件树节点 / Recursively walk condition tree nodes."""
            if isinstance(node, LeafCondition):
                leaves.append(node)
            else:
                for ch in node.conditions:
                    _walk(ch)

        _walk(self.root)
        return leaves

    def required_domains(self) -> list[str]:
        """推断策略运行所需的数据域（bars / sentiment / valuation）/ Infer required data domains (bars, sentiment, valuation) from leaf indicators."""
        domains: set[str] = {"bars"}
        for leaf in self.iter_leaves():
            for op in (leaf.left, leaf.right):
                if op and op.kind == "indicator" and op.name:
                    dom = str(INDICATOR_CATALOG[op.name].get("domain") or "bars")
                    domains.add(dom)
        return sorted(domains)

    def required_lookback_days(self) -> int:
        """估算策略指标及时间窗口所需的最大历史回溯天数 / Estimate minimum historical lookback trading days required by indicators and temporal windows."""
        max_lb = 5
        for leaf in self.iter_leaves():
            extra = max(leaf.streak_days, leaf.within_days) - 1
            for op in (leaf.left, leaf.right):
                if op and op.kind == "indicator" and op.name:
                    meta = INDICATOR_CATALOG[op.name]
                    if "lookback_param" in meta:
                        lb = int(op.params.get(meta["lookback_param"], 20))
                    else:
                        lb = int(meta.get("lookback", 1))
                    max_lb = max(max_lb, lb + extra + 5)
        return max_lb

    def extract_tunable_params(self) -> dict[str, dict[str, Any]]:
        """提取所有带 param_key 标注的常量操作数用于生成 ParamModel / Collect all constant operands annotated with param_key for ParamModel generation."""
        out: dict[str, dict[str, Any]] = {}
        for leaf in self.iter_leaves():
            for op in (leaf.left, leaf.right):
                if op and op.kind == "constant" and op.param_key:
                    out[op.param_key] = {
                        "default": op.value,
                        "title": op.param_title or leaf.label or op.param_key,
                    }
        return out

    def with_param_overrides(self, overrides: dict[str, Any] | None) -> "StrategyDSL":
        """返回应用外部参数覆盖后的深拷贝 StrategyDSL / Return a deep-copied StrategyDSL with parameter overrides applied."""
        if not overrides:
            return self
        cloned = self.model_copy(deep=True)
        for leaf in cloned.iter_leaves():
            for op in (leaf.left, leaf.right):
                if op and op.kind == "constant" and op.param_key and op.param_key in overrides:
                    raw = overrides[op.param_key]
                    if isinstance(op.value, bool):
                        op.value = bool(raw)
                    elif raw is not None and raw != "":
                        op.value = float(raw)
        return cloned
