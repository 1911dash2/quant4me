from __future__ import annotations

import ast
import datetime as dt
import json
from pathlib import Path
from typing import Any

from quant4me.strategy_lab.codegen import render_standalone_strategy_py
from quant4me.strategy_lab.dsl import STRATEGY_ID_RE, StrategyDSL

_RESERVED_BUILTIN_IDS = {"volume_surge", "shrink_surge", "chem_cycle_resonance", "base", "registry"}


class LabStrategyStore:
    """Manages third-party experimental strategies in lab_strategies/ and promotion to strategies/."""

    def __init__(self, lab_dir: Path, main_strategies_dir: Path) -> None:
        self.lab_dir = Path(lab_dir)
        self.main_strategies_dir = Path(main_strategies_dir)
        self.lab_dir.mkdir(parents=True, exist_ok=True)

    @staticmethod
    def validate_strategy_id(strategy_id: str) -> str:
        sid = (strategy_id or "").strip()
        if not STRATEGY_ID_RE.match(sid):
            raise ValueError("策略 ID 需以小写字母开头，仅含小写字母、数字和下划线 (2~49字符)")
        if sid in _RESERVED_BUILTIN_IDS or sid.startswith("_"):
            raise ValueError(f"策略 ID '{sid}' 为系统保留名称")
        return sid

    def _json_path(self, strategy_id: str) -> Path:
        return self.lab_dir / f"{strategy_id}.json"

    def _py_path(self, strategy_id: str) -> Path:
        return self.lab_dir / f"{strategy_id}.py"

    def _main_py_path(self, strategy_id: str) -> Path:
        return self.main_strategies_dir / f"{strategy_id}.py"

    def save(self, dsl: StrategyDSL, strategy_id: str | None = None) -> dict[str, Any]:
        sid = self.validate_strategy_id(strategy_id or dsl.strategy_id)
        saved_dsl = dsl.model_copy(deep=True)
        saved_dsl.strategy_id = sid

        py_code = render_standalone_strategy_py(saved_dsl, strategy_id_override=sid)
        ast.parse(py_code)

        json_path = self._json_path(sid)
        py_path = self._py_path(sid)
        now_iso = dt.datetime.now().isoformat(timespec="seconds")

        payload = {
            "strategy_id": sid,
            "updated_at": now_iso,
            "dsl": saved_dsl.model_dump(),
        }
        json_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        py_path.write_text(py_code, encoding="utf-8")

        return {
            "strategy_id": sid,
            "display_name": saved_dsl.display_name,
            "description": saved_dsl.description,
            "updated_at": now_iso,
            "is_promoted": self._main_py_path(sid).exists(),
            "json_path": str(json_path),
            "py_path": str(py_path),
            "dsl": saved_dsl.model_dump(),
            "py_code": py_code,
        }

    def list_all(self) -> list[dict[str, Any]]:
        if not self.lab_dir.exists():
            return []
        items: list[dict[str, Any]] = []
        for jp in sorted(self.lab_dir.glob("*.json")):
            try:
                raw = json.loads(jp.read_text(encoding="utf-8"))
                dsl_dict = raw.get("dsl") or raw
                dsl = StrategyDSL.model_validate(dsl_dict)
                sid = raw.get("strategy_id") or jp.stem
                items.append(
                    {
                        "strategy_id": sid,
                        "display_name": dsl.display_name,
                        "description": dsl.description,
                        "required_domains": dsl.required_domains(),
                        "updated_at": raw.get("updated_at") or "",
                        "is_promoted": self._main_py_path(sid).exists(),
                        "has_py": self._py_path(sid).exists(),
                    }
                )
            except Exception:
                continue
        items.sort(key=lambda x: x.get("updated_at") or "", reverse=True)
        return items

    def load(self, strategy_id: str) -> dict[str, Any]:
        sid = self.validate_strategy_id(strategy_id)
        jp = self._json_path(sid)
        if not jp.exists():
            raise KeyError(f"未找到实验策略: {sid}")
        raw = json.loads(jp.read_text(encoding="utf-8"))
        dsl = StrategyDSL.model_validate(raw.get("dsl") or raw)
        pp = self._py_path(sid)
        py_code = pp.read_text(encoding="utf-8") if pp.exists() else render_standalone_strategy_py(dsl, sid)
        return {
            "strategy_id": sid,
            "display_name": dsl.display_name,
            "description": dsl.description,
            "updated_at": raw.get("updated_at") or "",
            "is_promoted": self._main_py_path(sid).exists(),
            "dsl": dsl.model_dump(),
            "py_code": py_code,
        }

    def delete(self, strategy_id: str) -> bool:
        sid = self.validate_strategy_id(strategy_id)
        removed = False
        for p in (self._json_path(sid), self._py_path(sid)):
            if p.exists():
                p.unlink()
                removed = True
        if not removed:
            raise KeyError(f"未找到实验策略: {sid}")
        return True

    def promote(self, strategy_id: str) -> Path:
        sid = self.validate_strategy_id(strategy_id)
        loaded = self.load(sid)
        py_code = loaded["py_code"]
        ast.parse(py_code)
        if "shift(-" in py_code:
            raise ValueError("Refusing to promote strategy containing negative shift")
        self.main_strategies_dir.mkdir(parents=True, exist_ok=True)
        dest = self._main_py_path(sid)
        dest.write_text(py_code, encoding="utf-8")
        return dest
