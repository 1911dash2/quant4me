"""quant4me 命令行入口（数据同步、选股、评估、快照、大宗商品雷达与 Web 服务） / quant4me CLI entrypoint (data sync, screening, evaluation, snapshots, commodity radar, and web server)."""

from __future__ import annotations

import argparse
import asyncio
import os
import socket
from pathlib import Path

import uvicorn
from uvicorn.supervisors import ChangeReload

from quant4me.config import (
    get_project_root,
    load_settings,
    resolve_data_dir,
    resolve_lab_dir,
    resolve_llm_config_path,
    resolve_snapshot_url,
)
from quant4me.core.models import UniverseConfig
from quant4me.evaluator.signal_evaluator import SignalEvaluator
from quant4me.pipelines.commodity_service import CommodityService
from quant4me.pipelines.exporter import export_csv, export_tdx_txt
from quant4me.pipelines.screen_service import ScreeningService
from quant4me.pipelines.snapshot_service import export_snapshot_archive
from quant4me.pipelines.sync_service import DataSyncService, effective_eod_date
from quant4me.providers.validator import audit_repository_quality
from quant4me.storage.repository import MarketRepository
from quant4me.strategies.registry import ensure_builtin_presets, load_preset, refresh_strategies
from quant4me.strategy_lab.llm import generate_strategy_from_prompt
from quant4me.strategy_lab.store import LabStrategyStore


def _build_services(project_root: Path | None = None):
    """初始化项目根目录、全局配置与本地行情仓库 / Initialize project root, application settings, and local market repository."""
    root = project_root or get_project_root()
    settings = load_settings(root)
    repo = MarketRepository(resolve_data_dir(settings, root))
    return root, settings, repo


def main(argv: list[str] | None = None, project_root: Path | None = None) -> None:
    """解析 CLI 子命令并执行对应量化业务流程 / Parse CLI subcommands and execute the corresponding quantitative workflows."""
    parser = argparse.ArgumentParser(prog="quant4me", description="A股盘后选股与监控框架")
    sub = parser.add_subparsers(dest="command", required=True)

    p_seed = sub.add_parser("seed", help="初始化内置3年演示行情数据")
    p_seed.add_argument("--years", type=int, default=3)

    p_sync = sub.add_parser("sync", help="同步真实A股行情数据与差量补齐")
    p_sync.add_argument("--symbols", type=str, default="", help="逗号分隔代码，如 000001,600519")
    p_sync.add_argument("--sample", type=int, default=0, help="拉取前 N 只A股")
    p_sync.add_argument("--backfill", action="store_true", help="按已有标的 min_date/max_date 差量补齐缺口")
    p_sync.add_argument("--progressive", action="store_true", help="全A股渐进式补数与差量补齐")
    p_sync.add_argument("--years", type=float, default=None, help="回溯窗口年数（默认最近 1 年，如 0.5, 1, 2, 3, 5）")
    p_sync.add_argument("--start-date", type=str, default=None, help="自定义起始日期 YYYY-MM-DD")
    p_sync.add_argument("--end-date", type=str, default=None, help="自定义截止日期 YYYY-MM-DD")

    p_screen = sub.add_parser("screen", help="运行选股策略（单日或区间异动扫描）")
    p_screen.add_argument("--preset", type=str, default="volume_surge")
    p_screen.add_argument("--date", type=str, default=None)
    p_screen.add_argument("--start-date", type=str, default=None)
    p_screen.add_argument("--end-date", type=str, default=None)
    p_screen.add_argument("--symbols", type=str, default="", help="逗号分隔代码，留空扫全池")
    p_screen.add_argument(
        "--period",
        type=str,
        default=None,
        choices=["day", "week", "month", "quarter", "year"],
        help="K线周期 (默认读取预设，缺省为 day)",
    )
    p_screen.add_argument("--export-tdx", type=str, default=None)
    p_screen.add_argument("--export-csv", type=str, default=None)

    p_eval = sub.add_parser("evaluate", help="统计策略历史信号胜率与N日收益")
    p_eval.add_argument("--preset", type=str, default="volume_surge")
    p_eval.add_argument("--start-date", type=str, default=None)
    p_eval.add_argument("--end-date", type=str, default=None)
    p_eval.add_argument("--symbols", type=str, default="", help="逗号分隔代码，留空扫全池")
    p_eval.add_argument(
        "--period",
        type=str,
        default=None,
        choices=["day", "week", "month", "quarter", "year"],
        help="K线周期 (默认读取预设，缺省为 day)",
    )

    p_check = sub.add_parser("check-data", help="审计本地行情数据质量并可选清理或定向修复")
    p_check.add_argument("--clean", action="store_true", help="清理模拟演示(seed)、截断残缺股票并原地校准复权因子")
    p_check.add_argument("--repair", action="store_true", help="自动清理校准后对零换手/漏复权/缺口股票执行定向重拉修复")
    p_check.add_argument("--years", type=float, default=3.0, help="定向修复回溯年数（默认 3 年）")

    p_snap = sub.add_parser("snapshot", help="打包导出或导入历史基线行情快照 (.tar.gz)")
    snap_sub = p_snap.add_subparsers(dest="snap_cmd", required=True)
    p_snap_exp = snap_sub.add_parser("export", help="将本地清洗后的真实股票清单与日线打包导出")
    p_snap_exp.add_argument("--output", type=str, default=None, help="自定义导出压缩包路径")
    p_snap_exp.add_argument("--strict", action="store_true", help="开启严格质量门禁，存在复权断层或大面积零换手时拒绝导出")
    p_snap_imp = snap_sub.add_parser("import", help="从本地文件或 Release URL 导入历史基线快照")
    p_snap_imp.add_argument("--file", type=str, default=None, help="本地 .tar.gz 快照路径")
    p_snap_imp.add_argument("--url", type=str, default=None, help="远程快照包 URL")

    p_comm = sub.add_parser("commodity", help="管理大宗商品/化工品数据、价差与景气度雷达")
    comm_sub = p_comm.add_subparsers(dest="comm_cmd", required=True)
    p_comm_seed = comm_sub.add_parser("seed", help="初始化内置3年化工/大宗商品演示行情")
    p_comm_seed.add_argument("--years", type=int, default=3)
    p_comm_sync = comm_sub.add_parser("sync", help="在线同步大宗商品/化工品现货与期货基差序列")
    p_comm_sync.add_argument("--symbols", type=str, default="", help="逗号分隔品种代码，如 CHEM.PTA.SPOT,SA")
    p_comm_sync.add_argument("--years", type=float, default=3.0)
    p_comm_sync.add_argument("--start-date", type=str, default=None)
    p_comm_sync.add_argument("--end-date", type=str, default=None)
    p_comm_csv = comm_sub.add_parser("import-csv", help="从本地 CSV（长表或宽表）导入商品行情")
    p_comm_csv.add_argument("--file", type=str, required=True, help="CSV 文件路径")
    p_comm_csv.add_argument("--symbol", type=str, default=None, help="单品种 CSV 缺省代码")
    p_comm_csv.add_argument("--encoding", type=str, default=None, help="可选文件编码，如 gbk / utf-8")
    comm_sub.add_parser("list", help="列出已配置的化工/大宗商品品种及本地数据跨度")
    p_comm_radar = comm_sub.add_parser("radar", help="输出化工品景气度分位数与异动雷达")
    p_comm_radar.add_argument("--category", type=str, default=None)
    p_comm_radar.add_argument("--signal", type=str, default=None)

    p_serve = sub.add_parser("serve", help="启动 Web 看板服务")
    p_serve.add_argument("--host", type=str, default="dual")
    p_serve.add_argument("--port", type=int, default=8000)
    p_serve.add_argument(
        "--reload",
        action="store_true",
        help="监听 src/quant4me 与 configs 下的 .py/.yaml/.html 改动并自动重启",
    )

    p_lab = sub.add_parser("lab", help="策略工坊：AI生成、管理实验策略与吸收进主模块")
    lab_sub = p_lab.add_subparsers(dest="lab_cmd", required=True)
    lab_sub.add_parser("list", help="列出第三方实验区 (lab_strategies/) 中的策略")
    p_lab_prom = lab_sub.add_parser("promote", help="将实验策略吸收进主策略目录 (strategies/)")
    p_lab_prom.add_argument("strategy_id", type=str, help="实验策略 ID")
    p_lab_gen = lab_sub.add_parser("generate", help="使用自然语言生成策略 DSL")
    p_lab_gen.add_argument("prompt", type=str, help="自然语言选股策略描述")
    p_lab_gen.add_argument("--provider", type=str, default="rule_local", help="模型提供方 ID")
    p_lab_gen.add_argument("--save", type=str, default="", help="可选保存的实验策略 ID")

    args = parser.parse_args(argv)
    root, settings, repo = _build_services(project_root)

    if args.command == "seed":
        svc = DataSyncService(
            repo,
            concurrency=settings.sync.concurrency,
            chunk_size=settings.sync.chunk_size,
            provider_priority=settings.sync.provider_priority,
        )
        st = asyncio.run(svc.load_seed_data(years=args.years))
        print(st.message)
        return

    if args.command == "sync":
        svc = DataSyncService(
            repo,
            concurrency=settings.sync.concurrency,
            chunk_size=settings.sync.chunk_size,
            provider_priority=settings.sync.provider_priority,
        )
        eff_years = args.years if args.years is not None else settings.sync.default_years
        if args.symbols:
            codes = [c.strip() for c in args.symbols.split(",") if c.strip()]
            st = asyncio.run(
                svc.sync_symbols(
                    codes, years=eff_years, start_date=args.start_date, end_date=args.end_date
                )
            )
            print(st.message)
        elif args.sample > 0:
            st = asyncio.run(
                svc.sync_sample(
                    sample_size=args.sample,
                    years=eff_years,
                    start_date=args.start_date,
                    end_date=args.end_date,
                )
            )
            print(st.message)
        elif args.progressive:
            asyncio.run(
                svc._run_progressive_sync(
                    years=eff_years, start_date=args.start_date, end_date=args.end_date
                )
            )
            print(svc.get_status().message)
        elif args.backfill or repo.get_synced_symbols():
            st = asyncio.run(
                svc.sync_backfill(
                    years=eff_years, start_date=args.start_date, end_date=args.end_date
                )
            )
            print(st.message)
        else:
            print("请指定 --symbols、--sample N、--backfill 或 --progressive")
        return

    if args.command == "screen":
        preset = load_preset(repo, args.preset)
        svc = ScreeningService(repo)
        codes = [c.strip() for c in args.symbols.split(",") if c.strip()] if args.symbols else None
        res = svc.run_screen(
            strategy_id=preset["strategy_id"],
            params_dict=preset["params"],
            universe_dict=preset["universe"],
            target_date=args.date,
            start_date=args.start_date,
            end_date=args.end_date,
            symbols=codes,
            period=args.period,
        )
        date_label = (
            f"{res.start_date}~{res.end_date}"
            if res.start_date and res.end_date and res.start_date != res.end_date
            else res.target_date
        )
        print(
            f"[{res.strategy_name}] 区间={date_label} 候选={res.total_candidates} "
            f"命中={res.hit_count} 耗时={res.elapsed_ms}ms"
        )
        for h in res.hits:
            print(
                f"  {h.trade_date} {h.symbol} {h.name:<8} 收盘={h.close:<7} 涨幅={h.pct_chg:+.2f}% "
                f"规则={h.matched_rule} (T={h.anchor_date})"
            )
        if args.export_tdx:
            Path(args.export_tdx).write_bytes(export_tdx_txt(res.hits))
            print(f"已导出通达信代码列表 -> {args.export_tdx}")
        if args.export_csv:
            Path(args.export_csv).write_bytes(export_csv(res.hits))
            print(f"已导出CSV -> {args.export_csv}")
        return

    if args.command == "evaluate":
        preset = load_preset(repo, args.preset)
        ev = SignalEvaluator(repo)
        codes = [c.strip() for c in args.symbols.split(",") if c.strip()] if args.symbols else None
        res = ev.evaluate(
            strategy_id=preset["strategy_id"],
            params_dict=preset["params"],
            universe_config=UniverseConfig.model_validate(preset["universe"]),
            start_date=args.start_date,
            end_date=args.end_date,
            symbols=codes,
            period=args.period,
        )
        print(
            f"[{res.strategy_name}] 区间={res.start_date}~{res.end_date} "
            f"总信号={res.total_signals} 耗时={res.elapsed_ms}ms"
        )
        for st in res.horizon_stats:
            print(
                f"  {st.horizon}: 样本={st.sample_count} 胜率={st.win_rate}% "
                f"均收益={st.avg_return:+.2f}% 中位数={st.median_return:+.2f}%"
            )
        return

    if args.command == "check-data":
        if args.clean or args.repair:
            cleaned = repo.clean_invalid_and_seed_data(
                purge_seed=True,
                purge_truncated_max_bars=5,
                max_eod_date=effective_eod_date(),
            )
            print(f"已清理与校准数据: {cleaned}")
        if args.repair:
            svc = DataSyncService(
                repo,
                concurrency=settings.sync.concurrency,
                chunk_size=settings.sync.chunk_size,
                provider_priority=settings.sync.provider_priority,
            )
            st = asyncio.run(svc.sync_repair(years=args.years))
            print(st.message)
        report = audit_repository_quality(repo)
        print(
            f"数据质量审计: clean={report['is_clean']} | 总标的={report['total_stocks']} "
            f"| 总K线={report['total_bars']} | 模拟演示={report['seed_stocks']} "
            f"| 残缺截断={report['truncated_count']} | OHLC异常={report['ohlc_anomalies']} "
            f"| 涨跌幅偏差={report['pct_chg_anomalies']} "
            f"| 虚假复权跳变={report['false_adj_jump_stocks']}只 "
            f"| 除权漏复权={report['unadjusted_exdiv_stocks']}只 "
            f"| 零换手={report['zero_turnover_stocks']}只 "
            f"| 最新日({report['latest_trade_date']})覆盖={report['latest_coverage_pct']}% "
            f"| 待修复={report['repair_needed_count']}只"
        )
        print(f"来源分布: {report['source_breakdown']}")
        return

    if args.command == "snapshot":
        if args.snap_cmd == "export":
            out_path = Path(args.output) if args.output else None
            info = export_snapshot_archive(
                repo, output_path=out_path, strict_quality=bool(args.strict)
            )
            print(
                f"快照打包完成: {info['path']} | 体积={info['size_mb']} MB "
                f"| 标的={info['synced_stocks']}只 | 日线={info['total_bars']}条 "
                f"[{info['min_date']} ~ {info['max_date']}]"
            )
            return
        svc = DataSyncService(
            repo,
            concurrency=settings.sync.concurrency,
            chunk_size=settings.sync.chunk_size,
            provider_priority=settings.sync.provider_priority,
        )
        if args.file:
            st = asyncio.run(svc.import_snapshot(file_path=args.file))
        else:
            url = args.url or resolve_snapshot_url(settings)
            st = asyncio.run(svc.import_snapshot(url=url))
        print(st.message)
        return

    if args.command == "commodity":
        csvc = CommodityService(repo)
        if args.comm_cmd == "seed":
            st = asyncio.run(csvc.load_seed_commodities(years=args.years))
            print(st.message)
            return
        if args.comm_cmd == "sync":
            syms = [s.strip() for s in args.symbols.split(",") if s.strip()] if args.symbols else None
            st = asyncio.run(
                csvc.sync_commodities(
                    symbols=syms,
                    years=args.years,
                    start_date=args.start_date,
                    end_date=args.end_date,
                )
            )
            print(st.message)
            for err in st.errors[:10]:
                print(f"  [提示] {err}")
            return
        if args.comm_cmd == "import-csv":
            res = csvc.import_csv_file(
                args.file, default_symbol=args.symbol, encoding=args.encoding
            )
            print(
                f"CSV 导入完成: {res['filename']} | 写入={res['imported_rows']}条 "
                f"| 品种={','.join(res['symbols'])} (新增元数据={res['new_commodities']})"
            )
            return
        if args.comm_cmd == "list":
            repo.ensure_commodity_baseline()
            meta_df = repo.load_commodities()
            state_map = repo.get_commodity_sync_state_map()
            for r in meta_df.iter_rows(named=True):
                st_info = state_map.get(r["symbol"], {})
                bc = st_info.get("bar_count") or 0
                span = (
                    f"{st_info.get('min_date')}~{st_info.get('max_date')}"
                    if bc > 0
                    else "未同步"
                )
                print(f"  {r['symbol']:<22} {r['name']:<16} [{r['category']}] {bc}条 ({span})")
            return
        if args.comm_cmd == "radar":
            ov = csvc.get_overview(category=args.category, signal_tag=args.signal)
            print(
                f"化工/大宗景气度雷达 (品种={ov['summary']['synced_commodities']}, "
                f"价差配方={ov['summary']['spread_count']}, 映射={ov['summary']['mapping_count']})"
            )
            for it in ov["items"]:
                if it["bar_count"] == 0:
                    continue
                sigs = ",".join(it["signals"]) if it["signals"] else "-"
                print(
                    f"  {it['symbol']:<24} {it['name']:<14} 现价={it['latest_price']} {it['unit']} "
                    f"5D={it['pct_5d']}% 20D={it['pct_20d']}% 3Y分位={it['pctile_3y']}% 标签={sigs}"
                )
            return

    if args.command == "lab":
        lab_dir = resolve_lab_dir(settings, root)
        default_pkg_dir = Path(__file__).resolve().parent / "strategies"
        custom_pkg_dir = root / "src" / "quant4me" / "strategies"
        main_strat_dir = (
            custom_pkg_dir
            if root != Path(__file__).resolve().parent.parent.parent
            else default_pkg_dir
        )
        store = LabStrategyStore(lab_dir=lab_dir, main_strategies_dir=main_strat_dir)
        if args.lab_cmd == "list":
            items = store.list_all()
            if not items:
                print("实验策略目录为空 (lab_strategies/)")
                return
            for it in items:
                tag = "[已吸收]" if it["is_promoted"] else "[实验区]"
                print(f"  {it['strategy_id']:<24} {tag} {it['display_name']} ({it['updated_at']})")
            return
        if args.lab_cmd == "promote":
            dest = store.promote(args.strategy_id)
            refresh_strategies(
                lab_dir=lab_dir,
                include_lab=bool(settings.lab.enable_in_main),
                extra_builtin_dir=main_strat_dir,
            )
            ensure_builtin_presets(repo)
            print(f"已将策略 '{args.strategy_id}' 吸收进主模块 -> {dest}")
            return
        if args.lab_cmd == "generate":
            llm_cfg = resolve_llm_config_path(settings, root)
            res = asyncio.run(
                generate_strategy_from_prompt(
                    prompt=args.prompt,
                    provider_id=args.provider,
                    config_path=llm_cfg,
                )
            )
            if res.analysis.unsupported_items:
                print("策略包含暂不支持的数据条件:")
                for u in res.analysis.unsupported_items:
                    print(f"  - {u.label} (建议数据源: {u.suggested_source})")
                return
            assert res.dsl is not None
            print(f"生成策略: {res.dsl.display_name} (回溯需求 {res.dsl.required_lookback_days()} 日)")
            for line in res.dsl.explanation:
                print(f"  * {line}")
            if args.save:
                saved = store.save(res.dsl, strategy_id=args.save)
                print(f"已保存至实验区: {saved['json_path']} & {saved['py_path']}")
            return

    if args.command == "serve":
        env_reload = os.environ.get("QUANT4ME_RELOAD", "").strip().lower() in {
            "1",
            "true",
            "yes",
            "on",
        }
        _serve_dual_stack(
            args.host,
            args.port,
            reload=bool(args.reload or env_reload),
            project_root=root,
        )


def _resolve_reload_options(project_root: Path | None = None) -> tuple[list[str], list[str]]:
    """解析开发热重载监听目录与文件通配符 / Resolve hot-reload watch directories and filename patterns."""
    root = project_root or get_project_root()
    candidates = [root / "src" / "quant4me", root / "configs"]
    reload_dirs = [str(p) for p in candidates if p.exists()]
    reload_includes = ["*.py", "*.yaml", "*.html"]
    return reload_dirs, reload_includes


def _serve_dual_stack(
    host: str,
    port: int,
    reload: bool = False,
    project_root: Path | None = None,
) -> None:
    """启动支持 IPv4/IPv6 双栈监听的 Uvicorn Web 服务 / Start Uvicorn web server with dual-stack IPv4/IPv6 socket binding."""
    reload_dirs, reload_includes = _resolve_reload_options(project_root)

    if host not in ("dual", "::", "0.0.0.0", ""):
        uvicorn.run(
            "quant4me.api.app:app",
            host=host,
            port=port,
            reload=reload,
            reload_dirs=reload_dirs if reload else None,
            reload_includes=reload_includes if reload else None,
        )
        return

    sockets: list[socket.socket] = []
    s4 = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    s4.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    s4.bind(("0.0.0.0", port))
    s4.setblocking(False)
    sockets.append(s4)

    try:
        s6 = socket.socket(socket.AF_INET6, socket.SOCK_STREAM)
        s6.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        s6.setsockopt(socket.IPPROTO_IPV6, socket.IPV6_V6ONLY, 1)
        s6.bind(("::", port))
        s6.setblocking(False)
        sockets.append(s6)
    except OSError:
        pass

    config = uvicorn.Config(
        "quant4me.api.app:app",
        host="0.0.0.0",
        port=port,
        reload=reload,
        reload_dirs=reload_dirs if reload else None,
        reload_includes=reload_includes if reload else None,
    )
    server = uvicorn.Server(config)
    if reload:
        ChangeReload(config, target=server.run, sockets=sockets).run()
    else:
        server.run(sockets=sockets)


if __name__ == "__main__":
    main()
