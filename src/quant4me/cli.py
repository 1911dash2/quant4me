from __future__ import annotations

import argparse
import asyncio
import socket
from pathlib import Path

import uvicorn

from quant4me.config import (
    get_project_root,
    load_settings,
    resolve_data_dir,
    resolve_snapshot_url,
)
from quant4me.core.models import UniverseConfig
from quant4me.evaluator.signal_evaluator import SignalEvaluator
from quant4me.pipelines.exporter import export_csv, export_tdx_txt
from quant4me.pipelines.screen_service import ScreeningService
from quant4me.pipelines.snapshot_service import export_snapshot_archive
from quant4me.pipelines.sync_service import DataSyncService
from quant4me.providers.validator import audit_repository_quality
from quant4me.storage.repository import MarketRepository
from quant4me.strategies.registry import load_preset


def _build_services():
    root = get_project_root()
    settings = load_settings(root)
    repo = MarketRepository(resolve_data_dir(settings, root))
    return settings, repo


def main() -> None:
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
    p_screen.add_argument("--export-tdx", type=str, default=None)
    p_screen.add_argument("--export-csv", type=str, default=None)

    p_eval = sub.add_parser("evaluate", help="统计策略历史信号胜率与N日收益")
    p_eval.add_argument("--preset", type=str, default="volume_surge")
    p_eval.add_argument("--start-date", type=str, default=None)
    p_eval.add_argument("--end-date", type=str, default=None)
    p_eval.add_argument("--symbols", type=str, default="", help="逗号分隔代码，留空扫全池")

    p_check = sub.add_parser("check-data", help="审计本地行情数据质量并可选清理演示/残缺数据")
    p_check.add_argument("--clean", action="store_true", help="清理模拟演示(seed)与截断残缺股票")

    p_snap = sub.add_parser("snapshot", help="打包导出或导入历史基线行情快照 (.tar.gz)")
    snap_sub = p_snap.add_subparsers(dest="snap_cmd", required=True)
    p_snap_exp = snap_sub.add_parser("export", help="将本地清洗后的真实股票清单与日线打包导出")
    p_snap_exp.add_argument("--output", type=str, default=None, help="自定义导出压缩包路径")
    p_snap_imp = snap_sub.add_parser("import", help="从本地文件或 Release URL 导入历史基线快照")
    p_snap_imp.add_argument("--file", type=str, default=None, help="本地 .tar.gz 快照路径")
    p_snap_imp.add_argument("--url", type=str, default=None, help="远程快照包 URL")

    p_serve = sub.add_parser("serve", help="启动 Web 看板服务")
    p_serve.add_argument("--host", type=str, default="dual")
    p_serve.add_argument("--port", type=int, default=8000)

    args = parser.parse_args()
    settings, repo = _build_services()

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
        if args.clean:
            cleaned = repo.clean_invalid_and_seed_data(
                purge_seed=True, purge_truncated_max_bars=5
            )
            print(f"已清理数据: {cleaned}")
        report = audit_repository_quality(repo)
        print(
            f"数据质量审计: clean={report['is_clean']} | 总标的={report['total_stocks']} "
            f"| 总K线={report['total_bars']} | 模拟演示={report['seed_stocks']} "
            f"| 残缺截断={report['truncated_count']} | OHLC异常={report['ohlc_anomalies']} "
            f"| 涨跌幅偏差={report['pct_chg_anomalies']}"
        )
        print(f"来源分布: {report['source_breakdown']}")
        return

    if args.command == "snapshot":
        if args.snap_cmd == "export":
            out_path = Path(args.output) if args.output else None
            info = export_snapshot_archive(repo, output_path=out_path)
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

    if args.command == "serve":
        _serve_dual_stack(args.host, args.port)


def _serve_dual_stack(host: str, port: int) -> None:
    if host not in ("dual", "::", "0.0.0.0", ""):
        uvicorn.run("quant4me.api.app:app", host=host, port=port, reload=False)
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

    config = uvicorn.Config("quant4me.api.app:app", host="0.0.0.0", port=port, reload=False)
    uvicorn.Server(config).run(sockets=sockets)


if __name__ == "__main__":
    main()
