from __future__ import annotations

import os
from pathlib import Path
from typing import Any

import yaml
from pydantic import BaseModel, Field

DEFAULT_SNAPSHOT_URL = (
    "https://github.com/1911dash2/quant4me/releases/download/data-latest/"
    "quant4me-data-snapshot.tar.gz"
)


def get_project_root() -> Path:
    return Path(__file__).resolve().parent.parent.parent


class StorageSettings(BaseModel):
    data_dir: str = "data"


class SyncSettings(BaseModel):
    default_years: float = 1.0
    concurrency: int = 14
    chunk_size: int = 200
    auto_load_snapshot_on_startup: bool = False
    snapshot_url: str = DEFAULT_SNAPSHOT_URL
    provider_priority: list[str] = Field(
        default_factory=lambda: ["eastmoney", "sina", "tencent"]
    )


class LabSettings(BaseModel):
    lab_dir: str = "lab_strategies"
    enable_in_main: bool = False
    llm_config_path: str = "configs/llm.yaml"


class AppSettings(BaseModel):
    storage: StorageSettings = Field(default_factory=StorageSettings)
    sync: SyncSettings = Field(default_factory=SyncSettings)
    lab: LabSettings = Field(default_factory=LabSettings)
    configs_dir: str = "configs"


def load_settings(project_root: Path | None = None) -> AppSettings:
    root = project_root or get_project_root()
    settings_path = root / "configs" / "settings.yaml"
    if settings_path.exists():
        with settings_path.open("r", encoding="utf-8") as f:
            raw: dict[str, Any] = yaml.safe_load(f) or {}
        settings = AppSettings.model_validate(raw)
    else:
        settings = AppSettings()

    env_prio = os.environ.get("QUANT4ME_PROVIDER_PRIORITY", "").strip()
    if env_prio:
        parsed_prio = [p.strip() for p in env_prio.split(",") if p.strip()]
        if parsed_prio:
            settings.sync.provider_priority = parsed_prio

    env_conc = os.environ.get("QUANT4ME_SYNC_CONCURRENCY", "").strip()
    if env_conc.isdigit() and int(env_conc) > 0:
        settings.sync.concurrency = int(env_conc)

    env_lab_main = os.environ.get("QUANT4ME_LAB_ENABLE_IN_MAIN", "").strip().lower()
    if env_lab_main in {"1", "true", "yes", "on"}:
        settings.lab.enable_in_main = True
    elif env_lab_main in {"0", "false", "no", "off"}:
        settings.lab.enable_in_main = False

    return settings


def resolve_data_dir(settings: AppSettings, project_root: Path | None = None) -> Path:
    root = project_root or get_project_root()
    p = Path(settings.storage.data_dir)
    if p.is_absolute():
        return p
    return (root / p).resolve()


def resolve_lab_dir(settings: AppSettings, project_root: Path | None = None) -> Path:
    root = project_root or get_project_root()
    p = Path(settings.lab.lab_dir)
    if p.is_absolute():
        return p
    return (root / p).resolve()


def resolve_llm_config_path(settings: AppSettings, project_root: Path | None = None) -> Path:
    root = project_root or get_project_root()
    p = Path(settings.lab.llm_config_path)
    if p.is_absolute():
        return p
    return (root / p).resolve()


def resolve_snapshot_url(settings: AppSettings) -> str:
    env_url = os.environ.get("QUANT4ME_SNAPSHOT_URL", "").strip()
    return env_url or settings.sync.snapshot_url.strip()


def should_auto_load_snapshot(settings: AppSettings) -> bool:
    if "QUANT4ME_AUTO_SNAPSHOT" in os.environ:
        val = os.environ["QUANT4ME_AUTO_SNAPSHOT"].strip().lower()
        return val in {"1", "true", "yes", "on"}
    return bool(settings.sync.auto_load_snapshot_on_startup)
