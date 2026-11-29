from __future__ import annotations

from pathlib import Path
from typing import Any

import yaml
from pydantic import BaseModel, Field


def get_project_root() -> Path:
    return Path(__file__).resolve().parent.parent.parent


class StorageSettings(BaseModel):
    data_dir: str = "data"


class SyncSettings(BaseModel):
    default_years: int = 3
    concurrency: int = 10
    chunk_size: int = 50
    provider_priority: list[str] = Field(
        default_factory=lambda: ["tencent", "eastmoney", "baostock"]
    )


class AppSettings(BaseModel):
    storage: StorageSettings = Field(default_factory=StorageSettings)
    sync: SyncSettings = Field(default_factory=SyncSettings)
    configs_dir: str = "configs"
    strategies_dir: str = "configs/strategies"


def load_settings(project_root: Path | None = None) -> AppSettings:
    root = project_root or get_project_root()
    settings_path = root / "configs" / "settings.yaml"
    if not settings_path.exists():
        return AppSettings()
    with settings_path.open("r", encoding="utf-8") as f:
        raw: dict[str, Any] = yaml.safe_load(f) or {}
    return AppSettings.model_validate(raw)


def resolve_data_dir(settings: AppSettings, project_root: Path | None = None) -> Path:
    root = project_root or get_project_root()
    p = Path(settings.storage.data_dir)
    if p.is_absolute():
        return p
    return (root / p).resolve()


def resolve_strategies_dir(settings: AppSettings, project_root: Path | None = None) -> Path:
    root = project_root or get_project_root()
    p = Path(settings.strategies_dir)
    if p.is_absolute():
        return p
    return (root / p).resolve()
