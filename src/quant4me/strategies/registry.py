from __future__ import annotations

import importlib
import pkgutil
from typing import Any

import quant4me.strategies as _strategies_pkg
from quant4me.core.models import UniverseConfig
from quant4me.storage.repository import MarketRepository
from quant4me.strategies.base import BaseStrategy

_REGISTRY: dict[str, type[BaseStrategy]] = {}
_DISCOVERED = False


def _discover_strategies() -> None:
    global _DISCOVERED
    if _DISCOVERED:
        return
    for module_info in pkgutil.iter_modules(_strategies_pkg.__path__):
        name = module_info.name
        if name.startswith("_") or name in {"base", "registry"}:
            continue
        importlib.import_module(f"quant4me.strategies.{name}")
    _DISCOVERED = True


def register_strategy(cls: type[BaseStrategy]) -> type[BaseStrategy]:
    _REGISTRY[cls.strategy_id] = cls
    return cls


def get_strategy_cls(strategy_id: str) -> type[BaseStrategy]:
    _discover_strategies()
    if strategy_id not in _REGISTRY:
        raise KeyError(f"Unknown strategy: {strategy_id}")
    return _REGISTRY[strategy_id]


def list_strategies() -> list[dict[str, Any]]:
    _discover_strategies()
    result = []
    for sid, cls in _REGISTRY.items():
        result.append(
            {
                "strategy_id": sid,
                "display_name": cls.display_name,
                "description": cls.description,
                "default_params": cls.default_params(),
                "param_schema": cls.param_schema(),
            }
        )
    return result


def ensure_builtin_presets(repo: MarketRepository) -> None:
    """Seed one default DuckDB preset per registered strategy if missing."""
    _discover_strategies()
    existing_names = {p["preset_name"] for p in repo.list_strategy_presets()}
    default_universe = UniverseConfig().model_dump()
    for sid, cls in _REGISTRY.items():
        if sid not in existing_names:
            repo.upsert_strategy_preset(
                preset_name=sid,
                strategy_id=sid,
                name=cls.display_name,
                description=cls.description,
                universe=default_universe,
                params=cls.default_params(),
            )


def _format_preset(row: dict[str, Any]) -> dict[str, Any]:
    return {
        **row,
        "is_builtin": row["preset_name"] in _REGISTRY,
    }


def load_presets(repo: MarketRepository) -> list[dict[str, Any]]:
    ensure_builtin_presets(repo)
    rows = [_format_preset(r) for r in repo.list_strategy_presets()]

    def _sort_key(item: dict[str, Any]) -> tuple[int, str]:
        pname = item["preset_name"]
        if pname == "volume_surge":
            return (0, pname)
        if item["is_builtin"]:
            return (1, pname)
        return (2, pname)

    rows.sort(key=_sort_key)
    return rows


def load_preset(repo: MarketRepository, preset_name: str) -> dict[str, Any]:
    ensure_builtin_presets(repo)
    row = repo.get_strategy_preset(preset_name)
    if row is None:
        raise KeyError(f"Preset not found: {preset_name}")
    return _format_preset(row)


def save_preset(
    repo: MarketRepository,
    preset_name: str,
    payload: dict[str, Any],
) -> dict[str, Any]:
    clean_name = preset_name.strip()
    if not clean_name:
        raise ValueError("Preset name cannot be empty")
    ensure_builtin_presets(repo)

    existing = repo.get_strategy_preset(clean_name)
    sid = payload.get("strategy_id") or (existing["strategy_id"] if existing else clean_name)
    cls = get_strategy_cls(sid)
    validated_params = cls.ParamModel.model_validate(payload.get("params") or {}).model_dump()
    validated_universe = UniverseConfig.model_validate(payload.get("universe") or {}).model_dump()
    name = (payload.get("name") or "").strip() or (
        existing["name"]
        if existing
        else (cls.display_name if clean_name == sid else clean_name)
    )
    description = (
        payload.get("description")
        if payload.get("description") is not None
        else (existing["description"] if existing else cls.description)
    )
    saved = repo.upsert_strategy_preset(
        preset_name=clean_name,
        strategy_id=sid,
        name=name,
        description=description,
        universe=validated_universe,
        params=validated_params,
    )
    return _format_preset(saved)


def delete_preset(repo: MarketRepository, preset_name: str) -> None:
    _discover_strategies()
    if preset_name in _REGISTRY:
        raise ValueError(f"内置默认预设 '{preset_name}' 不可删除，可直接修改参数后保存")
    if not repo.delete_strategy_preset(preset_name):
        raise KeyError(f"Preset not found: {preset_name}")
