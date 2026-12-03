"""策略自动发现、注册表管理与 DuckDB 参数预设持久化模块 / Strategy auto-discovery, registry management, and DuckDB preset persistence."""

from __future__ import annotations

import importlib
import importlib.util
import pkgutil
from pathlib import Path
from typing import Any

import quant4me.strategies as _strategies_pkg
from quant4me.core.models import UniverseConfig
from quant4me.storage.repository import MarketRepository
from quant4me.strategies.base import BaseStrategy

_REGISTRY: dict[str, type[BaseStrategy]] = {}
_DISCOVERED = False
_EXTERNAL_LAB_IDS: set[str] = set()
_CUSTOM_PROMOTED_IDS: set[str] = set()
_BUILTIN_IDS: set[str] = set()


def _discover_strategies() -> None:
    """扫描并导入内置策略包下的所有策略模块 / Scan and import all built-in strategy modules."""
    global _DISCOVERED
    if _DISCOVERED:
        return
    for module_info in pkgutil.iter_modules(_strategies_pkg.__path__):
        name = module_info.name
        if name.startswith("_") or name in {"base", "registry"}:
            continue
        importlib.import_module(f"quant4me.strategies.{name}")
    _BUILTIN_IDS.update(sid for sid in _REGISTRY if not sid.startswith("_") and sid not in _EXTERNAL_LAB_IDS)
    _DISCOVERED = True


def register_strategy(cls: type[BaseStrategy]) -> type[BaseStrategy]:
    """装饰器：将策略类注册到全局策略注册表 / Decorator to register a strategy class in the global registry."""
    _REGISTRY[cls.strategy_id] = cls
    return cls


def register_ephemeral_strategy(strategy_id: str, cls: type[BaseStrategy]) -> None:
    """注册临时草稿策略（如 _lab_draft）用于 K 线预览而不公开展示 / Register an internal draft strategy (e.g. _lab_draft) for K-line inspection without listing it."""
    _REGISTRY[strategy_id] = cls


def refresh_strategies(
    lab_dir: Path | None = None,
    include_lab: bool = False,
    extra_builtin_dir: Path | None = None,
) -> None:
    """重新扫描内置策略，并按需加载或卸载外部实验策略及晋升策略 / Re-scan builtin strategies and optionally load/unload external lab or extra promoted strategies."""
    global _DISCOVERED
    for sid in list(_EXTERNAL_LAB_IDS) + list(_CUSTOM_PROMOTED_IDS):
        _REGISTRY.pop(sid, None)
    _EXTERNAL_LAB_IDS.clear()
    _CUSTOM_PROMOTED_IDS.clear()

    importlib.invalidate_caches()
    _DISCOVERED = False
    _discover_strategies()

    default_strat_dir = Path(_strategies_pkg.__file__).resolve().parent
    if (
        extra_builtin_dir is not None
        and extra_builtin_dir.exists()
        and extra_builtin_dir.resolve() != default_strat_dir
    ):
        for py_path in sorted(extra_builtin_dir.glob("*.py")):
            if py_path.name.startswith("_") or py_path.stem in {"base", "registry"}:
                continue
            mod_name = f"_quant4me_promoted_{py_path.stem}"
            spec = importlib.util.spec_from_file_location(mod_name, py_path)
            if spec is None or spec.loader is None:
                continue
            before_keys = set(_REGISTRY.keys())
            try:
                mod = importlib.util.module_from_spec(spec)
                spec.loader.exec_module(mod)
                for sid in set(_REGISTRY.keys()) - before_keys:
                    if not sid.startswith("_"):
                        _CUSTOM_PROMOTED_IDS.add(sid)
            except Exception:
                continue

    if include_lab and lab_dir is not None and lab_dir.exists():
        for py_path in sorted(lab_dir.glob("*.py")):
            if py_path.name.startswith("_"):
                continue
            mod_name = f"_quant4me_lab_ext_{py_path.stem}"
            spec = importlib.util.spec_from_file_location(mod_name, py_path)
            if spec is None or spec.loader is None:
                continue
            before_keys = set(_REGISTRY.keys())
            protected = _BUILTIN_IDS | _CUSTOM_PROMOTED_IDS
            saved_builtins = {k: _REGISTRY[k] for k in protected if k in _REGISTRY}
            try:
                mod = importlib.util.module_from_spec(spec)
                spec.loader.exec_module(mod)
                for k, v in saved_builtins.items():
                    _REGISTRY[k] = v
                added = set(_REGISTRY.keys()) - before_keys
                for sid in added:
                    if sid not in protected and not sid.startswith("_"):
                        _EXTERNAL_LAB_IDS.add(sid)
            except Exception:
                for k, v in saved_builtins.items():
                    _REGISTRY[k] = v


def get_strategy_cls(strategy_id: str) -> type[BaseStrategy]:
    """根据 strategy_id 获取已注册的策略类 / Retrieve a registered strategy class by strategy_id."""
    _discover_strategies()
    if strategy_id not in _REGISTRY:
        raise KeyError(f"Unknown strategy: {strategy_id}")
    return _REGISTRY[strategy_id]


def list_strategies() -> list[dict[str, Any]]:
    """列出所有公开已注册策略的元信息与参数 Schema / List metadata and parameter schemas for all public registered strategies."""
    _discover_strategies()
    result = []
    for sid, cls in _REGISTRY.items():
        if sid.startswith("_"):
            continue
        result.append(
            {
                "strategy_id": sid,
                "display_name": cls.display_name,
                "description": cls.description,
                "default_params": cls.default_params(),
                "param_schema": cls.param_schema(),
                "is_lab_external": sid in _EXTERNAL_LAB_IDS,
            }
        )
    return result


def ensure_builtin_presets(repo: MarketRepository) -> None:
    """若缺失则为每个已注册策略在 DuckDB 中初始化默认预设 / Seed one default DuckDB preset per registered strategy if missing."""
    _discover_strategies()
    existing_names = {p["preset_name"] for p in repo.list_strategy_presets()}
    default_universe = UniverseConfig().model_dump()
    for sid, cls in _REGISTRY.items():
        if sid.startswith("_"):
            continue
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
    """为预设记录附加 is_builtin 标识 / Attach the is_builtin flag to a preset record."""
    return {
        **row,
        "is_builtin": row["preset_name"] in _REGISTRY,
    }


def load_presets(repo: MarketRepository) -> list[dict[str, Any]]:
    """加载并排序所有策略参数预设（内置默认预设优先）/ Load and sort all strategy parameter presets (built-ins first)."""
    ensure_builtin_presets(repo)
    rows = [_format_preset(r) for r in repo.list_strategy_presets()]

    def _sort_key(item: dict[str, Any]) -> tuple[int, str]:
        """预设排序键：volume_surge 最前，其次其余内置，最后自定义 / Sort key: volume_surge first, then built-ins, then custom presets."""
        pname = item["preset_name"]
        if pname == "volume_surge":
            return (0, pname)
        if item["is_builtin"]:
            return (1, pname)
        return (2, pname)

    rows.sort(key=_sort_key)
    return rows


def load_preset(repo: MarketRepository, preset_name: str) -> dict[str, Any]:
    """按名称加载单个策略参数预设 / Load a single strategy preset by name."""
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
    """校验并保存策略参数预设到 DuckDB / Validate and save a strategy preset into DuckDB."""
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
    """删除自定义策略预设（内置默认预设受保护不可删除）/ Delete a custom strategy preset (built-in defaults are protected)."""
    _discover_strategies()
    if preset_name in _REGISTRY:
        raise ValueError(f"内置默认预设 '{preset_name}' 不可删除，可直接修改参数后保存")
    if not repo.delete_strategy_preset(preset_name):
        raise KeyError(f"Preset not found: {preset_name}")
