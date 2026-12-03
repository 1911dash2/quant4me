"""
策略实验室全流程编排服务 / Strategy Lab orchestration service.

负责自然语言策略生成、数据完备性检查、按需自动同步、信号/组合双轨回测以及策略保存与晋升 /
Orchestrates NL strategy synthesis, data sufficiency verification, auto-sync, dual backtesting, and promotion.
"""

from __future__ import annotations

import asyncio
import datetime as dt
from pathlib import Path
from typing import Any

import httpx
import polars as pl
import yaml
from pydantic import BaseModel, Field

from quant4me.config import AppSettings, resolve_lab_dir, resolve_llm_config_path
from quant4me.core.models import (
    ALL_BOARDS,
    BacktestConfig,
    LabSyncStatus,
    UniverseConfig,
    normalize_symbol,
)
from quant4me.evaluator.portfolio_backtester import PortfolioBacktester
from quant4me.evaluator.signal_evaluator import SignalEvaluator
from quant4me.pipelines.sync_service import DataSyncService
from quant4me.providers.baostock_provider import BaoStockProvider
from quant4me.providers.base import DataProvider
from quant4me.providers.seed import SeedDataProvider
from quant4me.storage.repository import MarketRepository
from quant4me.strategies.registry import (
    ensure_builtin_presets,
    refresh_strategies,
    register_ephemeral_strategy,
)
from quant4me.strategy_lab.compiler import compile_dsl_to_strategy_cls
from quant4me.strategy_lab.dsl import StrategyDSL
from quant4me.strategy_lab.llm import (
    RequirementAnalysis,
    UnsupportedRequirement,
    generate_strategy_from_prompt,
    list_llm_providers,
)
from quant4me.strategy_lab.store import LabStrategyStore


class SyncTaskItem(BaseModel):
    """按需数据补齐同步任务描述模型 / On-demand missing data sync task descriptor."""

    domain: str
    title: str
    symbols: list[str] = Field(default_factory=list)
    start_date: str
    end_date: str
    estimated_seconds: int = 10


class DataCheckReport(BaseModel):
    """策略数据完备性检查报告模型 / Strategy data sufficiency check report."""

    ready: bool
    status: str  # 状态："ready" 就绪 | "sync_required" 需同步 | "unsupported" 不支持 / Status: "ready" | "sync_required" | "unsupported"
    summary_message: str
    required_domains: list[str] = Field(default_factory=list)
    required_lookback_days: int = 20
    missing_sync_tasks: list[SyncTaskItem] = Field(default_factory=list)
    unsupported_items: list[UnsupportedRequirement] = Field(default_factory=list)
    cleaned_prompt: str = ""
    auto_sync_recommended: bool = False


def _resolve_target_symbols(
    repo: MarketRepository,
    universe: UniverseConfig,
    symbols: list[str] | None,
) -> list[str]:
    """根据用户指定代码或股票池配置解析目标标的列表 / Resolve target symbols from explicit list or universe configuration."""
    if symbols:
        norm = [normalize_symbol(s) for s in symbols if s and s.strip()]
        if norm:
            return norm
    stocks_df = repo.load_stocks()
    if stocks_df.is_empty():
        return []
    df = stocks_df
    if universe.boards:
        df = df.filter(pl.col("board").is_in(universe.boards))
    if universe.exclude_st:
        df = df.filter(~pl.col("is_st"))
    synced = repo.get_synced_symbols()
    syms = df["symbol"].to_list()
    if synced:
        in_synced = [s for s in syms if s in synced]
        if in_synced:
            return in_synced
    return syms


class StrategyLabService:
    """编排自然语言策略合成、数据完备性检查、自动同步、双轨回测与策略晋升 / Orchestrates NL strategy synthesis, data sufficiency verification, auto-sync, dual backtesting, and promotion."""

    def __init__(
        self,
        repo: MarketRepository,
        sync_service: DataSyncService,
        settings: AppSettings,
        project_root: Path,
        provider: DataProvider | None = None,
    ) -> None:
        """初始化策略实验室服务及依赖组件 / Initialize Strategy Lab service and its dependencies."""
        self.repo = repo
        self.sync_service = sync_service
        self.settings = settings
        self.project_root = Path(project_root)
        self.provider = provider
        self.lab_dir = resolve_lab_dir(settings, self.project_root)
        self.llm_config_path = resolve_llm_config_path(settings, self.project_root)
        self.main_strategies_dir = (
            Path(__file__).resolve().parent.parent / "strategies"
        )
        # 测试传入临时 project_root 时将晋升目录隔离在 project_root/src/quant4me/strategies 下 / Keep promotion isolated inside project_root/src/quant4me/strategies when tests pass tmp project_root
        custom_strat_dir = self.project_root / "src" / "quant4me" / "strategies"
        if self.project_root != Path(__file__).resolve().parent.parent.parent.parent:
            self.main_strategies_dir = custom_strat_dir
        self.store = LabStrategyStore(self.lab_dir, self.main_strategies_dir)
        self.evaluator = SignalEvaluator(repo)
        self.backtester = PortfolioBacktester(repo)

        self._sync_status = LabSyncStatus()
        self._sync_task: asyncio.Task[None] | None = None
        self._cancel_event = asyncio.Event()

    def list_providers(self) -> list[dict[str, Any]]:
        """列出可用的大模型与本地规则适配器配置 / List available LLM and local rule providers."""
        return [p.model_dump() for p in list_llm_providers(self.llm_config_path)]

    def get_config(self) -> dict[str, Any]:
        """获取策略实验室运行配置 / Get current Strategy Lab configuration."""
        return {
            "enable_in_main": bool(self.settings.lab.enable_in_main),
            "lab_dir": str(self.lab_dir),
        }

    def update_config(self, enable_in_main: bool) -> dict[str, Any]:
        """更新实验室策略是否接入主看板配置并刷新策略注册表 / Update enable_in_main setting and refresh strategy registry."""
        self.settings.lab.enable_in_main = bool(enable_in_main)
        settings_path = self.project_root / "configs" / "settings.yaml"
        if settings_path.exists():
            raw = yaml.safe_load(settings_path.read_text(encoding="utf-8")) or {}
            raw.setdefault("lab", {})
            raw["lab"]["enable_in_main"] = bool(enable_in_main)
            settings_path.write_text(
                yaml.safe_dump(raw, allow_unicode=True, sort_keys=False),
                encoding="utf-8",
            )
        refresh_strategies(
            lab_dir=self.lab_dir,
            include_lab=bool(enable_in_main),
            extra_builtin_dir=self.main_strategies_dir,
        )
        if enable_in_main:
            ensure_builtin_presets(self.repo)
        return self.get_config()

    def check_data(
        self,
        dsl: StrategyDSL | None = None,
        analysis: RequirementAnalysis | None = None,
        universe: UniverseConfig | None = None,
        symbols: list[str] | None = None,
        start_date: str | None = None,
        end_date: str | None = None,
        benchmark_symbol: str = "000300.SH",
    ) -> DataCheckReport:
        """检查本地行情、估值与基准指数数据是否覆盖策略回测需求 / Check whether local bars, valuation, and benchmark index data cover the strategy requirements."""
        if analysis is not None and analysis.unsupported_items:
            return DataCheckReport(
                ready=False,
                status="unsupported",
                summary_message="策略包含当前本地数据尚不支持的字段，请补充数据源或去掉相关条件。",
                required_domains=analysis.required_domains,
                required_lookback_days=analysis.estimated_lookback_days,
                unsupported_items=analysis.unsupported_items,
                cleaned_prompt=analysis.cleaned_prompt,
            )

        eff_universe = universe or (dsl.universe if dsl else UniverseConfig())
        domains = dsl.required_domains() if dsl else (analysis.required_domains if analysis else ["bars"])
        lookback_days = (
            dsl.required_lookback_days()
            if dsl
            else (analysis.estimated_lookback_days if analysis else 30)
        )

        latest_str = self.repo.get_latest_trade_date()
        today = dt.date.today()
        eff_end = dt.date.fromisoformat(end_date) if end_date else (
            dt.date.fromisoformat(latest_str) if latest_str else today
        )
        eff_start = dt.date.fromisoformat(start_date) if start_date else (eff_end - dt.timedelta(days=180))
        needed_min_dt = eff_start - dt.timedelta(days=int(lookback_days * 1.7) + 15)

        target_syms = _resolve_target_symbols(self.repo, eff_universe, symbols)
        tasks: list[SyncTaskItem] = []

        # 1. 检查日线行情覆盖范围与历史深度 / 1. Check daily bars coverage & depth
        bar_state = self.repo.get_sync_state_map()
        if not target_syms:
            tasks.append(
                SyncTaskItem(
                    domain="bars",
                    title="股票日线行情 (本地库为空)",
                    symbols=[],
                    start_date=needed_min_dt.isoformat(),
                    end_date=eff_end.isoformat(),
                    estimated_seconds=15,
                )
            )
        else:
            missing_bar_syms: list[str] = []
            for sym in target_syms:
                st = bar_state.get(sym)
                if not st or not st.get("min_date") or not st.get("max_date"):
                    missing_bar_syms.append(sym)
                    continue
                s_min = dt.date.fromisoformat(str(st["min_date"]))
                s_max = dt.date.fromisoformat(str(st["max_date"]))
                # 边界处允许 10 天弹性以兼容节假日或新股上市 / Allow 10-day slack at boundaries for holidays/IPOs
                if s_min > needed_min_dt + dt.timedelta(days=15) or s_max < eff_end - dt.timedelta(days=10):
                    missing_bar_syms.append(sym)
            if missing_bar_syms:
                tasks.append(
                    SyncTaskItem(
                        domain="bars",
                        title=f"补充 {len(missing_bar_syms)} 只标的日线历史深度 (回溯 {lookback_days} 日)",
                        symbols=missing_bar_syms,
                        start_date=needed_min_dt.isoformat(),
                        end_date=eff_end.isoformat(),
                        estimated_seconds=max(5, len(missing_bar_syms) // 10 + 3),
                    )
                )

        # 2. 若策略需要估值域，检查估值数据覆盖度 / 2. Check valuation coverage if valuation domain is required
        if "valuation" in domains:
            val_state = self.repo.get_valuation_sync_state_map()
            non_bse_syms = [s for s in target_syms if not s.endswith(".BJ")]
            missing_val_syms: list[str] = []
            for sym in non_bse_syms:
                st = val_state.get(sym)
                if not st or not st.get("min_date") or not st.get("max_date"):
                    missing_val_syms.append(sym)
                    continue
                v_min = dt.date.fromisoformat(str(st["min_date"]))
                v_max = dt.date.fromisoformat(str(st["max_date"]))
                if v_min > eff_start + dt.timedelta(days=10) or v_max < eff_end - dt.timedelta(days=10):
                    missing_val_syms.append(sym)
            if missing_val_syms or not non_bse_syms:
                tasks.append(
                    SyncTaskItem(
                        domain="valuation",
                        title=f"按需同步 {len(missing_val_syms)} 只标的日频估值 (PE/PB/市值)",
                        symbols=missing_val_syms,
                        start_date=eff_start.isoformat(),
                        end_date=eff_end.isoformat(),
                        estimated_seconds=max(4, len(missing_val_syms) * 2),
                    )
                )

        # 3. 检查业绩基准指数数据覆盖度 / 3. Check benchmark index coverage
        idx_norm = normalize_symbol(benchmark_symbol)
        idx_state = self.repo.get_index_sync_state_map()
        idx_info = idx_state.get(idx_norm)
        need_idx = False
        if not idx_info or not idx_info.get("min_date") or not idx_info.get("max_date"):
            need_idx = True
        else:
            i_min = dt.date.fromisoformat(str(idx_info["min_date"]))
            i_max = dt.date.fromisoformat(str(idx_info["max_date"]))
            if i_min > eff_start + dt.timedelta(days=10) or i_max < eff_end - dt.timedelta(days=10):
                need_idx = True
        if need_idx:
            tasks.append(
                SyncTaskItem(
                    domain="index",
                    title=f"同步业绩基准指数日线 ({idx_norm})",
                    symbols=[idx_norm],
                    start_date=eff_start.isoformat(),
                    end_date=eff_end.isoformat(),
                    estimated_seconds=3,
                )
            )

        if tasks:
            return DataCheckReport(
                ready=False,
                status="sync_required",
                summary_message="当前数据尚未完全覆盖策略回测区间，已为您识别缺失数据，可自动触发按需同步。",
                required_domains=domains,
                required_lookback_days=lookback_days,
                missing_sync_tasks=tasks,
                auto_sync_recommended=True,
            )

        return DataCheckReport(
            ready=True,
            status="ready",
            summary_message="本地行情、估值与基准指数数据均已就绪，可直接执行回测验证。",
            required_domains=domains,
            required_lookback_days=lookback_days,
        )

    async def generate(
        self,
        prompt: str,
        provider_id: str = "rule_local",
        ignore_unsupported: bool = False,
        universe: UniverseConfig | None = None,
        symbols: list[str] | None = None,
        start_date: str | None = None,
        end_date: str | None = None,
        benchmark_symbol: str = "000300.SH",
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> dict[str, Any]:
        """根据自然语言描述生成策略 DSL、Python 代码预览并执行数据检查 / Generate strategy DSL and Python code preview from natural language prompt and run data check."""
        gen = await generate_strategy_from_prompt(
            prompt=prompt,
            provider_id=provider_id,
            config_path=self.llm_config_path,
            ignore_unsupported=ignore_unsupported,
            transport=transport,
        )
        eff_universe = universe or (gen.dsl.universe if gen.dsl else UniverseConfig())
        check = self.check_data(
            dsl=gen.dsl,
            analysis=gen.analysis,
            universe=eff_universe,
            symbols=symbols,
            start_date=start_date,
            end_date=end_date,
            benchmark_symbol=benchmark_symbol,
        )
        py_preview = None
        if gen.dsl is not None:
            from quant4me.strategy_lab.codegen import render_standalone_strategy_py

            py_preview = render_standalone_strategy_py(gen.dsl)

        return {
            "provider_id": gen.provider_id,
            "provider_name": gen.provider_name,
            "prompt": gen.prompt,
            "analysis": gen.analysis.model_dump(),
            "dsl": gen.dsl.model_dump() if gen.dsl else None,
            "py_preview": py_preview,
            "data_check": check.model_dump(),
        }

    def get_sync_status(self) -> LabSyncStatus:
        """获取实验室按需数据同步状态 / Get current Lab on-demand sync status."""
        return self._sync_status.model_copy()

    def stop_sync(self) -> LabSyncStatus:
        """请求取消当前正在运行的实验室按需同步任务 / Request cancellation of the running Lab sync task."""
        self._cancel_event.set()
        if self._sync_status.running:
            self._sync_status.message = "正在取消同步..."
        return self._sync_status.model_copy()

    async def start_sync(
        self,
        tasks: list[SyncTaskItem],
    ) -> LabSyncStatus:
        """启动后台任务按需补齐缺失的日线、估值与基准指数数据 / Start background task to sync missing bars, valuation, and index data."""
        if self._sync_status.running:
            raise RuntimeError("已有数据同步任务正在运行")

        self._cancel_event.clear()
        total_items = sum(max(1, len(t.symbols)) for t in tasks)
        self._sync_status = LabSyncStatus(
            running=True,
            stage="preparing",
            completed=0,
            total=total_items,
            current_symbol="",
            message=f"准备按需同步 {len(tasks)} 类缺失数据...",
            errors=[],
        )

        async def _runner() -> None:
            """按需同步任务后台执行协程 / Background runner coroutine for on-demand sync tasks."""
            done_count = 0
            try:
                bs_provider = self.provider or BaoStockProvider()
                seed_provider = SeedDataProvider()

                for task in tasks:
                    if self._cancel_event.is_set():
                        break
                    sd = dt.date.fromisoformat(task.start_date)
                    ed = dt.date.fromisoformat(task.end_date)

                    if task.domain == "bars":
                        self._sync_status.stage = "bars"
                        self._sync_status.message = task.title
                        if not task.symbols:
                            await self.sync_service.sync_sample(
                                sample_size=30,
                                start_date=task.start_date,
                                end_date=task.end_date,
                            )
                            done_count += 1
                            self._sync_status.completed = min(total_items, done_count)
                        else:
                            real_syms = [s for s in task.symbols if not s.startswith("999")]
                            seed_syms = [s for s in task.symbols if s.startswith("999")]
                            if real_syms:
                                await self.sync_service.sync_symbols(
                                    real_syms,
                                    start_date=task.start_date,
                                    end_date=task.end_date,
                                )
                            for ss in seed_syms:
                                if self._cancel_event.is_set():
                                    break
                                df = await seed_provider.fetch_daily_bars(ss, sd, ed)
                                if not df.is_empty():
                                    self.repo.upsert_daily_bars(df, source="seed")
                            done_count += len(task.symbols)
                            self._sync_status.completed = min(total_items, done_count)

                    elif task.domain == "valuation":
                        self._sync_status.stage = "valuation"
                        for sym in task.symbols:
                            if self._cancel_event.is_set():
                                break
                            self._sync_status.current_symbol = sym
                            self._sync_status.message = f"同步估值数据: {sym} ({done_count + 1}/{total_items})"
                            try:
                                if self.provider is not None:
                                    src_provider = self.provider
                                    src_tag = self.provider.name
                                elif sym.startswith("999"):
                                    src_provider = seed_provider
                                    src_tag = "seed"
                                else:
                                    src_provider = bs_provider
                                    src_tag = bs_provider.name
                                val_df = await src_provider.fetch_valuation_bars(sym, sd, ed)
                                if not val_df.is_empty():
                                    self.repo.upsert_valuation_bars(val_df, source=src_tag)
                            except Exception as exc:
                                self._sync_status.errors.append(f"{sym}: {exc}")
                            done_count += 1
                            self._sync_status.completed = min(total_items, done_count)

                    elif task.domain == "index":
                        self._sync_status.stage = "index"
                        has_seed_only = self.repo.load_stocks().filter(
                            ~pl.col("symbol").str.starts_with("999")
                        ).is_empty()
                        for sym in (task.symbols or ["000300.SH"]):
                            if self._cancel_event.is_set():
                                break
                            self._sync_status.current_symbol = sym
                            self._sync_status.message = f"同步基准指数: {sym}"
                            try:
                                if self.provider is not None:
                                    idx_df = await self.provider.fetch_index_bars(sym, sd, ed)
                                    src_tag = self.provider.name
                                elif has_seed_only:
                                    idx_df = await seed_provider.fetch_index_bars(sym, sd, ed)
                                    src_tag = "seed"
                                else:
                                    idx_df = await bs_provider.fetch_index_bars(sym, sd, ed)
                                    src_tag = bs_provider.name
                                if not idx_df.is_empty():
                                    self.repo.upsert_index_bars(idx_df, source=src_tag)
                            except Exception as exc:
                                self._sync_status.errors.append(f"{sym}: {exc}")
                            done_count += 1
                            self._sync_status.completed = min(total_items, done_count)

                self._sync_status.running = False
                self._sync_status.current_symbol = ""
                if self._cancel_event.is_set():
                    self._sync_status.stage = "cancelled"
                    self._sync_status.message = "已取消同步"
                else:
                    self._sync_status.stage = "done"
                    self._sync_status.message = "按需数据同步完成"
            except Exception as exc:
                self._sync_status.running = False
                self._sync_status.stage = "error"
                self._sync_status.errors.append(str(exc))
                self._sync_status.message = f"同步失败: {exc}"

        self._sync_task = asyncio.create_task(_runner())
        return self._sync_status.model_copy()

    def run_backtest(
        self,
        dsl_dict: dict[str, Any],
        param_overrides: dict[str, Any] | None = None,
        universe_dict: dict[str, Any] | None = None,
        symbols: list[str] | None = None,
        start_date: str | None = None,
        end_date: str | None = None,
        backtest_config_dict: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """编译 DSL 草稿策略并执行信号胜率评估与组合净值回测 / Compile draft DSL strategy and run both signal evaluation and portfolio backtest."""
        dsl = StrategyDSL.model_validate(dsl_dict).with_param_overrides(param_overrides)
        eff_universe = UniverseConfig.model_validate(universe_dict or dsl.universe.model_dump())
        bt_cfg = BacktestConfig.model_validate(backtest_config_dict or {})

        draft_cls = compile_dsl_to_strategy_cls(dsl, strategy_id_override="_lab_draft")
        register_ephemeral_strategy("_lab_draft", draft_cls)

        sig_eval = self.evaluator.evaluate(
            strategy_id="_lab_draft",
            params_dict=draft_cls.default_params(),
            universe_config=eff_universe,
            start_date=start_date,
            end_date=end_date,
            symbols=symbols,
            limit=300,
            strategy_cls=draft_cls,
        )
        portfolio = self.backtester.run(
            strategy_id="_lab_draft",
            params_dict=draft_cls.default_params(),
            universe_config=eff_universe,
            config=bt_cfg,
            start_date=start_date,
            end_date=end_date,
            symbols=symbols,
            strategy_cls=draft_cls,
        )
        return {
            "kline_strategy_id": "_lab_draft",
            "signal_eval": sig_eval.model_dump(),
            "portfolio": portfolio.model_dump(),
            "dsl": dsl.model_dump(),
        }

    def list_saved(self) -> list[dict[str, Any]]:
        """列出所有已保存的实验室草稿策略 / List all saved Lab draft strategies."""
        return self.store.list_all()

    def get_saved(self, strategy_id: str) -> dict[str, Any]:
        """读取指定实验室策略的完整定义与代码 / Load full definition and code for a saved Lab strategy."""
        return self.store.load(strategy_id)

    def save_strategy(
        self,
        strategy_id: str,
        dsl_dict: dict[str, Any],
        display_name: str | None = None,
        description: str | None = None,
        param_overrides: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """保存或更新实验室草稿策略并按需刷新策略注册表 / Save or update a Lab strategy and refresh registry if enabled in main."""
        dsl = StrategyDSL.model_validate(dsl_dict).with_param_overrides(param_overrides)
        if display_name and display_name.strip():
            dsl.display_name = display_name.strip()
        if description is not None:
            dsl.description = description.strip()
        saved = self.store.save(dsl, strategy_id=strategy_id)
        if self.settings.lab.enable_in_main:
            refresh_strategies(
                lab_dir=self.lab_dir,
                include_lab=True,
                extra_builtin_dir=self.main_strategies_dir,
            )
            ensure_builtin_presets(self.repo)
        return saved

    def delete_strategy(self, strategy_id: str) -> dict[str, Any]:
        """删除指定的实验室草稿策略并刷新注册表 / Delete a Lab draft strategy and refresh registry."""
        self.store.delete(strategy_id)
        if self.settings.lab.enable_in_main:
            refresh_strategies(
                lab_dir=self.lab_dir,
                include_lab=True,
                extra_builtin_dir=self.main_strategies_dir,
            )
        return {"deleted": strategy_id, "strategies": self.store.list_all()}

    def promote_strategy(self, strategy_id: str) -> dict[str, Any]:
        """将实验室策略晋升为主策略目录下的正式策略文件 / Promote a Lab strategy to a built-in strategy file under the main strategies directory."""
        dest = self.store.promote(strategy_id)
        refresh_strategies(
            lab_dir=self.lab_dir,
            include_lab=bool(self.settings.lab.enable_in_main),
            extra_builtin_dir=self.main_strategies_dir,
        )
        ensure_builtin_presets(self.repo)
        return {
            "promoted": strategy_id,
            "dest_path": str(dest),
            "strategies": self.store.list_all(),
        }
