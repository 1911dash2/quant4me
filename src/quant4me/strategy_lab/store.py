"""AI 策略实验室沙盒策略持久化存储与晋升管理模块 / Sandbox strategy persistence and promotion manager for AI Strategy Lab."""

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
    """管理 lab_strategies/ 下的实验策略文件，并支持安全晋升至内置 strategies/ 目录 / Manages third-party experimental strategies in lab_strategies/ and promotion to strategies/.

    Attributes:
        lab_dir: 实验策略存储目录 / Directory for experimental lab strategies.
        main_strategies_dir: 主策略包目录 / Directory for promoted built-in strategies.
    """

    def __init__(self, lab_dir: Path, main_strategies_dir: Path) -> None:
        """初始化实验策略存储并确保目录存在 / Initialize the store and ensure lab_dir exists."""
        self.lab_dir = Path(lab_dir)
        self.main_strategies_dir = Path(main_strategies_dir)
        self.lab_dir.mkdir(parents=True, exist_ok=True)

    @staticmethod
    def validate_strategy_id(strategy_id: str) -> str:
        """校验 strategy_id 格式与保留字冲突 / Validate strategy_id format and check against reserved names."""
        sid = (strategy_id or "").strip()
        if not STRATEGY_ID_RE.match(sid):
            raise ValueError("策略 ID 需以小写字母开头，仅含小写字母、数字和下划线 (2~49字符)")
        if sid in _RESERVED_BUILTIN_IDS or sid.startswith("_"):
            raise ValueError(f"策略 ID '{sid}' 为系统保留名称")
        return sid

    def _json_path(self, strategy_id: str) -> Path:
        """返回实验策略 DSL JSON 文件路径 / Return the DSL JSON file path for a lab strategy."""
        return self.lab_dir / f"{strategy_id}.json"

    def _py_path(self, strategy_id: str) -> Path:
        """返回实验策略生成代码 .py 文件路径 / Return the generated .py file path for a lab strategy."""
        return self.lab_dir / f"{strategy_id}.py"

    def _main_py_path(self, strategy_id: str) -> Path:
        """返回晋升至主策略目录后的 .py 文件路径 / Return the promoted .py path in the main strategies directory."""
        return self.main_strategies_dir / f"{strategy_id}.py"

    def save(self, dsl: StrategyDSL, strategy_id: str | None = None) -> dict[str, Any]:
        """将 StrategyDSL 及其生成的独立 Python 代码保存到沙盒目录 / Persist a StrategyDSL and its rendered standalone Python code to lab_dir."""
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
        """列出沙盒目录下所有有效实验策略元信息（按更新时间倒序）/ List metadata for all valid lab strategies sorted by updated_at descending."""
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
        """按 strategy_id 加载实验策略 DSL 与 Python 源码 / Load a lab strategy's DSL and Python source by strategy_id."""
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
        """删除沙盒目录中的实验策略 JSON 与 .py 文件 / Delete a lab strategy's JSON and .py files from lab_dir."""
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
        """将实验策略晋升复制到主策略包目录（含语法与零未来函数校验）/ Promote a lab strategy to main_strategies_dir after AST and lookahead checks."""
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
