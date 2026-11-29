from __future__ import annotations

import importlib
import pkgutil
from pathlib import Path
from typing import Any

import yaml

import quant4me.strategies as _strategies_pkg
from quant4me.core.models import UniverseConfig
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


def load_presets(strategies_dir: Path) -> list[dict[str, Any]]:
    if not strategies_dir.exists():
        return []
    presets: list[dict[str, Any]] = []
    for path in sorted(strategies_dir.glob("*.yaml")):
        raw_text = path.read_text(encoding="utf-8")
        data = yaml.safe_load(raw_text) or {}
        presets.append(
            {
                "preset_name": data.get("preset_name") or path.stem,
                "strategy_id": data.get("strategy_id", path.stem),
                "name": data.get("name", path.stem),
                "description": data.get("description", ""),
                "universe": UniverseConfig.model_validate(data.get("universe") or {}).model_dump(),
                "params": data.get("params") or {},
                "yaml_text": raw_text,
            }
        )
    return presets


def load_preset(strategies_dir: Path, preset_name: str) -> dict[str, Any]:
    path = strategies_dir / f"{preset_name}.yaml"
    if not path.exists():
        raise FileNotFoundError(f"Preset not found: {preset_name}")
    raw_text = path.read_text(encoding="utf-8")
    data = yaml.safe_load(raw_text) or {}
    return {
        "preset_name": data.get("preset_name") or preset_name,
        "strategy_id": data.get("strategy_id", preset_name),
        "name": data.get("name", preset_name),
        "description": data.get("description", ""),
        "universe": UniverseConfig.model_validate(data.get("universe") or {}).model_dump(),
        "params": data.get("params") or {},
        "yaml_text": raw_text,
    }


def save_preset(
    strategies_dir: Path,
    preset_name: str,
    yaml_text: str | None = None,
    payload: dict[str, Any] | None = None,
) -> dict[str, Any]:
    strategies_dir.mkdir(parents=True, exist_ok=True)
    path = strategies_dir / f"{preset_name}.yaml"

    if yaml_text is not None:
        parsed = yaml.safe_load(yaml_text) or {}
        sid = parsed.get("strategy_id") or preset_name
        cls = get_strategy_cls(sid)
        cls.ParamModel.model_validate(parsed.get("params") or {})
        UniverseConfig.model_validate(parsed.get("universe") or {})
        path.write_text(yaml_text, encoding="utf-8")
        return load_preset(strategies_dir, preset_name)

    if payload is None:
        raise ValueError("Either yaml_text or payload must be provided")

    sid = payload.get("strategy_id") or preset_name
    cls = get_strategy_cls(sid)
    validated_params = cls.ParamModel.model_validate(payload.get("params") or {}).model_dump()
    validated_universe = UniverseConfig.model_validate(payload.get("universe") or {}).model_dump()
    doc = {
        "preset_name": preset_name,
        "strategy_id": sid,
        "name": payload.get("name") or cls.display_name,
        "description": payload.get("description") or cls.description,
        "universe": validated_universe,
        "params": validated_params,
    }
    dumped = yaml.safe_dump(doc, allow_unicode=True, sort_keys=False)
    path.write_text(dumped, encoding="utf-8")
    return load_preset(strategies_dir, preset_name)
