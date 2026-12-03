"""选股策略包入口，导出策略基类及注册表管理接口 / Stock selection strategies package entrypoint, exporting base strategy class and registry helpers."""

from quant4me.strategies.base import BaseStrategy
from quant4me.strategies.registry import (
    get_strategy_cls,
    list_strategies,
    load_preset,
    load_presets,
    register_strategy,
    save_preset,
)

__all__ = [
    "BaseStrategy",
    "get_strategy_cls",
    "list_strategies",
    "load_preset",
    "load_presets",
    "register_strategy",
    "save_preset",
]
