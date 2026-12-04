import React, { useEffect, useState } from "react";
import { Database, Sparkles, DownloadCloud, PauseCircle, RefreshCw, ShieldCheck } from "lucide-react";
import { api } from "../api/client";
import { BOARD_LABELS, type StorageQuality, type StorageSummary, type SyncStatus } from "../types";

interface Props {
  summary: StorageSummary | null;
  onDataUpdated: () => void;
}

export const DataHubPage: React.FC<Props> = ({ summary, onDataUpdated }) => {
  const [status, setStatus] = useState<SyncStatus | null>(null);
  const [quality, setQuality] = useState<StorageQuality | null>(null);
  const [symbolsInput, setSymbolsInput] = useState("000001,600519,300750,688981,002594,920799");
  const [sampleSize, setSampleSize] = useState(30);
  const [windowPreset, setWindowPreset] = useState("1");
  const [startDate, setStartDate] = useState("");
  const [endDate, setEndDate] = useState("");
  const [busySeed, setBusySeed] = useState(false);
  const [busyClean, setBusyClean] = useState(false);
  const [errMsg, setErrMsg] = useState<string | null>(null);

  const fetchQuality = () => {
    api.getStorageQuality().then(setQuality).catch(() => {});
  };

  const fetchStatus = async () => {
    try {
      const st = await api.getSyncStatus();
      setStatus(st);
      if (!st.running) {
        onDataUpdated();
        fetchQuality();
      }
    } catch {
      // ignore transient poll error
    }
  };

  useEffect(() => {
    api.getSyncStatus().then(setStatus).catch(() => {});
    fetchQuality();
  }, []);

  useEffect(() => {
    if (!status?.running) return;
    const timer = setInterval(fetchStatus, 1200);
    return () => clearInterval(timer);
  }, [status?.running]);

  const parsedYears = windowPreset === "custom" ? 1 : Number(windowPreset) || 1;

  const handleLoadSeed = async () => {
    setBusySeed(true);
    setErrMsg(null);
    try {
      const st = await api.loadSeed(Math.max(1, Math.round(parsedYears)));
      setStatus(st);
      onDataUpdated();
    } catch (err) {
      setErrMsg(err instanceof Error ? err.message : String(err));
    } finally {
      setBusySeed(false);
    }
  };

  const handleStart = async (mode: "symbols" | "sample" | "backfill" | "progressive" | "repair") => {
    setErrMsg(null);
    try {
      const symbols =
        mode === "symbols"
          ? symbolsInput
              .split(/[\s,，]+/)
              .map((s) => s.trim())
              .filter(Boolean)
          : [];
      const isCustom = windowPreset === "custom";
      const st = await api.startSync({
        mode,
        symbols,
        sample_size: sampleSize,
        years: mode === "repair" && windowPreset === "1" ? 3 : parsedYears,
        start_date: isCustom ? startDate || null : null,
        end_date: isCustom ? endDate || null : null,
      });
      setStatus(st);
    } catch (err) {
      setErrMsg(err instanceof Error ? err.message : String(err));
    }
  };

  const handleStop = async () => {
    try {
      const st = await api.stopSync();
      setStatus(st);
    } catch (err) {
      setErrMsg(err instanceof Error ? err.message : String(err));
    }
  };

  const pct =
    status && status.total > 0 ? Math.min(100, Math.round((status.completed / status.total) * 100)) : 0;

  return (
    <div className="space-y-5">
      {/* Storage KPIs */}
      <div className="grid grid-cols-2 gap-4 lg:grid-cols-4">
        <div className="rounded-xl border border-slate-800 bg-slate-900/90 p-4">
          <div className="text-xs text-slate-400">已同步日线标的</div>
          <div className="mt-1 text-2xl font-bold text-white">
            {summary?.synced_stocks ?? 0}
            <span className="ml-1.5 text-xs font-normal text-slate-400">
              / {summary?.total_meta_stocks ?? 0} 元数据
            </span>
          </div>
        </div>
        <div className="rounded-xl border border-slate-800 bg-slate-900/90 p-4">
          <div className="text-xs text-slate-400">本地总日线记录</div>
          <div className="mt-1 text-2xl font-bold text-sky-400">
            {(summary?.total_bars ?? 0).toLocaleString()}
          </div>
        </div>
        <div className="rounded-xl border border-slate-800 bg-slate-900/90 p-4">
          <div className="text-xs text-slate-400">数据日期跨度</div>
          <div className="mt-1 font-mono text-sm font-semibold text-slate-100">
            {summary?.min_date || "-"} ~ {summary?.max_date || "-"}
          </div>
        </div>
        <div className="rounded-xl border border-slate-800 bg-slate-900/90 p-4">
          <div className="text-xs text-slate-400">Parquet 仓库体积</div>
          <div className="mt-1 text-2xl font-bold text-emerald-400">
            {summary?.bars_file_mb ?? 0} MB
          </div>
        </div>
      </div>

      {/* Board Breakdown */}
      {summary && Object.keys(summary.board_counts).length > 0 && (
        <div className="flex flex-wrap items-center gap-3 rounded-xl border border-slate-800 bg-slate-900/90 px-4 py-3 text-xs">
          <span className="font-semibold text-slate-300">股票清单板块分布：</span>
          {Object.entries(summary.board_counts).map(([k, v]) => (
            <span key={k} className="rounded bg-slate-800 px-2.5 py-1 text-slate-200">
              {BOARD_LABELS[k] || k}: <b>{v}</b>
            </span>
          ))}
        </div>
      )}

      {/* Data Quality Audit Card */}
      {quality && (
        <div className="space-y-2.5 rounded-xl border border-slate-800 bg-slate-900/90 px-4 py-3 text-xs">
          <div className="flex flex-wrap items-center justify-between gap-3">
            <div className="flex flex-wrap items-center gap-2.5">
              <ShieldCheck className={`h-4 w-4 ${quality.is_clean ? "text-emerald-400" : "text-amber-400"}`} />
              <span className={`rounded px-2 py-0.5 font-semibold ${quality.is_clean ? "bg-emerald-500/20 text-emerald-300" : "bg-amber-500/20 text-amber-300"}`}>
                {quality.is_clean ? "六维体检通过" : "存在质量待修复项"}
              </span>
              <span className="text-slate-300">
                演示: <b>{quality.seed_stocks}</b> 只 · 残缺(≤5条): <b>{quality.truncated_count}</b> 只 · OHLC异常: <b>{quality.ohlc_anomalies}</b> · 涨跌幅偏差: <b>{quality.pct_chg_anomalies}</b>
              </span>
            </div>
            <div className="flex flex-wrap items-center gap-2">
              {(quality.repair_needed_count ?? 0) > 0 && (
                <button
                  type="button"
                  disabled={busyClean || status?.running}
                  onClick={() => handleStart("repair")}
                  className="rounded-lg bg-sky-600 px-3 py-1.5 font-semibold text-white hover:bg-sky-500 disabled:opacity-50"
                >
                  一键定向重拉修复 ({quality.repair_needed_count}只)
                </button>
              )}
              <button
                type="button"
                disabled={busyClean || status?.running}
                onClick={async () => {
                  setBusyClean(true);
                  try {
                    const res = await api.cleanStorage();
                    setQuality(res.quality);
                    onDataUpdated();
                  } finally {
                    setBusyClean(false);
                  }
                }}
                className="rounded-lg bg-amber-600 px-3 py-1.5 font-semibold text-white hover:bg-amber-500 disabled:opacity-50"
              >
                {busyClean ? "校准清理中..." : "清理演示/原地校准复权"}
              </button>
            </div>
          </div>

          <div className="flex flex-wrap items-center gap-x-5 gap-y-1 border-t border-slate-800/80 pt-2 text-[11px] text-slate-400">
            <span>
              复权跳变: <b className={(quality.false_adj_jump_stocks ?? 0) > 0 ? "text-amber-300" : "text-slate-200"}>{quality.false_adj_jump_stocks ?? 0}</b> 只
            </span>
            <span>
              除权漏复权: <b className={(quality.unadjusted_exdiv_stocks ?? 0) > 0 ? "text-amber-300" : "text-slate-200"}>{quality.unadjusted_exdiv_stocks ?? 0}</b> 只
            </span>
            <span>
              零换手率: <b className={(quality.zero_turnover_stocks ?? 0) > 0 ? "text-amber-300" : "text-slate-200"}>{quality.zero_turnover_stocks ?? 0}</b> 只
            </span>
            <span>
              最新日 ({quality.latest_trade_date || "-"}) 覆盖率:{" "}
              <b className={quality.cross_section_incomplete ? "text-amber-300" : "text-emerald-300"}>
                {quality.latest_coverage_pct ?? 100}%
              </b>
              {" "}({quality.latest_date_stocks ?? 0}/{quality.total_stocks})
            </span>
            {Object.keys(quality.source_breakdown || {}).length > 0 && (
              <span className="ml-auto font-mono text-slate-500">
                源分布: {Object.entries(quality.source_breakdown).map(([k, v]) => `${k}=${v}`).join(" · ")}
              </span>
            )}
          </div>
        </div>
      )}

      {/* Sync Progress Banner */}
      {status && (
        <div className="rounded-xl border border-slate-800 bg-slate-900/90 p-4">
          <div className="flex flex-wrap items-center justify-between gap-2 text-xs">
            <div className="flex items-center gap-2 font-medium text-white">
              <RefreshCw className={`h-4 w-4 text-sky-400 ${status.running ? "animate-spin" : ""}`} />
              <span>{status.message}</span>
              {status.current_symbol && (
                <span className="font-mono text-slate-400">({status.current_symbol})</span>
              )}
            </div>
            <div className="flex items-center gap-3">
              {status.total > 0 && (
                <span className="font-mono text-slate-300">
                  {status.completed} / {status.total} ({pct}%)
                </span>
              )}
              {status.running && (
                <button
                  type="button"
                  onClick={handleStop}
                  className="inline-flex items-center gap-1 rounded bg-amber-600 px-2.5 py-1 text-xs font-medium text-white hover:bg-amber-500"
                >
                  <PauseCircle className="h-3.5 w-3.5" /> 暂停任务
                </button>
              )}
            </div>
          </div>
          {status.total > 0 && (
            <div className="mt-2.5 h-2 w-full overflow-hidden rounded-full bg-slate-800">
              <div
                className="h-full bg-sky-500 transition-all duration-300"
                style={{ width: `${pct}%` }}
              />
            </div>
          )}
          {status.errors.length > 0 && (
            <div className="mt-2 max-h-24 overflow-y-auto rounded bg-slate-950 p-2 font-mono text-[11px] text-amber-300">
              {status.errors.slice(0, 10).map((e, i) => (
                <div key={i}>{e}</div>
              ))}
            </div>
          )}
        </div>
      )}

      {errMsg && (
        <div className="rounded-lg border border-red-800 bg-red-950/60 px-4 py-2 text-xs text-red-300">
          {errMsg}
        </div>
      )}

      {/* Window Selector & Manual Smart Backfill */}
      <div className="flex flex-wrap items-center justify-between gap-3 rounded-xl border border-slate-800 bg-slate-900/90 px-4 py-3 text-xs">
        <div>
          <div className="text-sm font-bold text-white">补数时间窗口 &amp; 已有标的自动补齐</div>
          <div className="mt-0.5 text-[11px] text-slate-400">
            默认补齐执行日最近 1 年；先核对每只股票本地 min_date / max_date，向前补齐历史并按 max_date 仅拉取缺失增量。
          </div>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          <select
            value={windowPreset}
            onChange={(e) => setWindowPreset(e.target.value)}
            className="rounded-lg border border-slate-700 bg-slate-950 px-2.5 py-1.5 text-xs text-white"
          >
            <option value="1">最近 1 年（默认）</option>
            <option value="0.5">最近半年</option>
            <option value="2">最近 2 年</option>
            <option value="3">最近 3 年</option>
            <option value="5">最近 5 年</option>
            <option value="custom">自定义日期区间</option>
          </select>
          {windowPreset === "custom" && (
            <div className="flex items-center gap-1.5">
              <input
                type="date"
                value={startDate}
                onChange={(e) => setStartDate(e.target.value)}
                className="rounded-lg border border-slate-700 bg-slate-950 px-2 py-1 text-xs text-white"
              />
              <span className="text-slate-500">至</span>
              <input
                type="date"
                value={endDate}
                onChange={(e) => setEndDate(e.target.value)}
                className="rounded-lg border border-slate-700 bg-slate-950 px-2 py-1 text-xs text-white"
              />
            </div>
          )}
          <button
            type="button"
            disabled={status?.running}
            onClick={() => handleStart("backfill")}
            className="rounded-lg bg-sky-600 px-3 py-1.5 text-xs font-semibold text-white hover:bg-sky-500 disabled:opacity-50"
          >
            一键自动补齐已有股票缺口
          </button>
        </div>
      </div>

      {/* 3 Progressive Data Actions */}
      <div className="grid grid-cols-1 gap-4 lg:grid-cols-3">
        <div className="flex flex-col justify-between rounded-xl border border-slate-800 bg-slate-900/90 p-5">
          <div>
            <div className="flex items-center gap-2 text-sm font-bold text-white">
              <Sparkles className="h-4 w-4 text-amber-400" /> 1. 初始化内置演示行情
            </div>
            <p className="mt-2 text-xs leading-relaxed text-slate-400">
              零等待本地生成 36 只覆盖主板、创业板、科创板、北交所、*ST 与次新股的 3 年日线，内置标准「T+1 2倍 / T+2 3倍」及停牌验证用例。
            </p>
          </div>
          <button
            type="button"
            disabled={busySeed || status?.running}
            onClick={handleLoadSeed}
            className="mt-4 w-full rounded-lg bg-amber-600 px-3 py-2 text-xs font-semibold text-white hover:bg-amber-500 disabled:opacity-50"
          >
            {busySeed ? "生成中..." : "一键加载 3 年演示数据"}
          </button>
        </div>

        <div className="flex flex-col justify-between rounded-xl border border-slate-800 bg-slate-900/90 p-5">
          <div className="space-y-3">
            <div className="flex items-center gap-2 text-sm font-bold text-white">
              <DownloadCloud className="h-4 w-4 text-sky-400" /> 2. 指定代码 / 小批量真实行情
            </div>
            <p className="text-xs text-slate-400">
              按上方选定窗口并发拉取真实 A 股日线与复权因子，已覆盖区间自动跳过。
            </p>
            <div>
              <label className="mb-1 block text-[11px] text-slate-400">指定股票代码（逗号分隔）</label>
              <input
                type="text"
                value={symbolsInput}
                onChange={(e) => setSymbolsInput(e.target.value)}
                className="w-full rounded-lg border border-slate-700 bg-slate-950 px-2.5 py-1.5 font-mono text-xs text-white"
              />
            </div>
            <div className="flex items-center gap-2 text-xs">
              <span className="text-slate-400">或抽样数量:</span>
              <input
                type="number"
                min={5}
                max={300}
                value={sampleSize}
                onChange={(e) => setSampleSize(Number(e.target.value) || 30)}
                className="w-20 rounded border border-slate-700 bg-slate-950 px-2 py-1 text-white"
              />
            </div>
          </div>
          <div className="mt-4 flex gap-2">
            <button
              type="button"
              disabled={status?.running}
              onClick={() => handleStart("symbols")}
              className="flex-1 rounded-lg bg-sky-600 px-3 py-2 text-xs font-semibold text-white hover:bg-sky-500 disabled:opacity-50"
            >
              拉取指定代码
            </button>
            <button
              type="button"
              disabled={status?.running}
              onClick={() => handleStart("sample")}
              className="flex-1 rounded-lg border border-slate-700 bg-slate-800 px-3 py-2 text-xs font-semibold text-slate-200 hover:bg-slate-700 disabled:opacity-50"
            >
              抽样拉取 {sampleSize} 只
            </button>
          </div>
        </div>

        <div className="flex flex-col justify-between rounded-xl border border-slate-800 bg-slate-900/90 p-5">
          <div>
            <div className="flex items-center gap-2 text-sm font-bold text-white">
              <Database className="h-4 w-4 text-emerald-400" /> 3. 全A股渐进式补数 (断点续传)
            </div>
            <p className="mt-2 text-xs leading-relaxed text-slate-400">
              后台分批同步全市场 5000+ 只股票（按上方时间窗口自动补齐 min_date/max_date 缺口）。随时可点“暂停”，下次从断点继续。
            </p>
          </div>
          <button
            type="button"
            disabled={status?.running}
            onClick={() => handleStart("progressive")}
            className="mt-4 w-full rounded-lg bg-emerald-600 px-3 py-2 text-xs font-semibold text-white hover:bg-emerald-500 disabled:opacity-50"
          >
            开始 / 继续全市场渐进补数
          </button>
        </div>
      </div>
    </div>
  );
};
