"""AI 策略实验室包入口，导出 DSL、编译器、代码生成器、LLM 适配器与持久化存储 / AI Strategy Lab package entrypoint exporting DSL, compiler, codegen, LLM adapter, and store."""

from quant4me.strategy_lab.codegen import render_standalone_strategy_py
from quant4me.strategy_lab.compiler import compile_dsl_to_strategy_cls
from quant4me.strategy_lab.dsl import (
    INDICATOR_CATALOG,
    KNOWN_UNSUPPORTED_CATALOG,
    ConditionGroup,
    LeafCondition,
    OperandSpec,
    StrategyDSL,
)
from quant4me.strategy_lab.llm import (
    GenerationResult,
    LLMProviderPublicInfo,
    RequirementAnalysis,
    UnsupportedRequirement,
    generate_strategy_from_prompt,
    list_llm_providers,
)
from quant4me.strategy_lab.store import LabStrategyStore

__all__ = [
    "ConditionGroup",
    "GenerationResult",
    "INDICATOR_CATALOG",
    "KNOWN_UNSUPPORTED_CATALOG",
    "LLMProviderPublicInfo",
    "LabStrategyStore",
    "LeafCondition",
    "OperandSpec",
    "RequirementAnalysis",
    "StrategyDSL",
    "UnsupportedRequirement",
    "compile_dsl_to_strategy_cls",
    "generate_strategy_from_prompt",
    "list_llm_providers",
    "render_standalone_strategy_py",
]
