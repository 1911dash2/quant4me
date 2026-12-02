import React, { useEffect, useRef, useState } from "react";
import * as echarts from "echarts";
import {
  AlertTriangle,
  ArrowUpRight,
  CheckCircle2,
  Code2,
  Play,
  RefreshCw,
  Save,
  Sparkles,
  Trash2,
} from "lucide-react";
import { api } from "../api/client";
import {
  BOARD_LABELS,
  type BacktestCurvePoint,
  type DataCheckReport,
  type LLMProviderInfo,
  type LabBacktestBundle,
  type LabSavedStrategy,
  type LabSyncStatus,
  type SyncTaskItem,
  type UniverseConfig,
} from "../types";
import type { SelectedSignalFocus } from "../components/StockKlineModal";

interface Props {
  tradeDates: string[];
  onInspectSignal: (sig: SelectedSignalFocus) => void;
  onCatalogUpdated: () => Promise<void> | void;
  onNotify: (msg: string) => void;
}

const ALL_BOARDS = ["sh_main", "sz_main", "chinext", "star", "bse"];

const EXAMPLE_PROMPTS = [
  "市盈率小于30，放量2倍，站上20日均线，剔除ST",
  "MACD金叉，创20日新高，换手率大于3%，排除北交所",
  "市盈率小于25，主力资金净流入，放量2倍",
];

interface EditableParamItem {
  key: string;
  title: string;
  value: number;
}

function extractEditableParams(dsl: Record<string, any> | null): EditableParamItem[] {
  if (!dsl || !dsl.root) return [];
  const items: EditableParamItem[] = [];
  const walk = (node: any) => {
    if (!node) return;
    if (Array.isArray(node.conditions)) {
      node.conditions.forEach(walk);
      return;
    }
    [node.left, node.right].forEach((op) => {
      if (op && op.kind === "constant" && op.param_key) {
        items.push({
          key: String(op.param_key),
          title: String(op.param_title || node.label || op.param_key),
          value: Number(op.value ?? 0),
        });
      }
    });
  };
  walk(dsl.root);
  return items;
}

export const StrategyLabPage: React.FC<Props> = ({
  tradeDates,
  onInspectSignal,
  onCatalogUpdated,
  onNotify,
}) => {
  const [providers, setProviders] = useState<LLMProviderInfo[]>([]);
  const [selectedProvider, setSelectedProvider] = useState("rule_local");
  const [enableInMain, setEnableInMain] = useState(false);
  const [savedList, setSavedList] = useState<LabSavedStrategy[]>([]);

  const [prompt, setPrompt] = useState("");
  const [generating, setGenerating] = useState(false);
  const [dsl, setDsl] = useState<Record<string, any> | null>(null);
  const [pyPreview, setPyPreview] = useState<string>("");
  const [showCode, setShowCode] = useState(false);
  const [paramOverrides, setParamOverrides] = useState<Record<string, number>>({});
  const [dataCheck, setDataCheck] = useState<DataCheckReport | null>(null);
  const [syncStatus, setSyncStatus] = useState<LabSyncStatus | null>(null);
  const [syncRunning, setSyncRunning] = useState(false);

  const [saveId, setSaveId] = useState("");
  const [saveName, setSaveName] = useState("");
  const [saving, setSaving] = useState(false);

  const [symbolsText, setSymbolsText] = useState("");
  const [boards, setBoards] = useState<string[]>([...ALL_BOARDS]);
  const [excludeSt, setExcludeSt] = useState(false);
  const [startDate, setStartDate] = useState("");
  const [endDate, setEndDate] = useState("");
  const [benchmark, setBenchmark] = useState("000300.SH");

  const [holdDays, setHoldDays] = useState(5);
  const [takeProfit, setTakeProfit] = useState(15);
  const [stopLoss, setStopLoss] = useState(8);
  const [maxPos, setMaxPos] = useState(10);
  const [commission, setCommission] = useState(0.0003);
  const [stampDuty, setStampDuty] = useState(0.0005);
  const [slippage, setSlippage] = useState(0.001);

  const [runningBt, setRunningBt] = useState(false);
  const [btResult, setBtResult] = useState<LabBacktestBundle | null>(null);
  const [subTab, setSubTab] = useState<"portfolio" | "signals">("portfolio");

  const chartRef = useRef<HTMLDivElement | null>(null);
  const chartInst = useRef<echarts.ECharts | null>(null);
  const syncTimerRef = useRef<number | null>(null);

  const buildUniverse = (): UniverseConfig => ({
    exclude_suspended: true,
    exclude_st: excludeSt,
    min_listed_days: 0,
    boards,
    period: "day",
  });

  const parseSymbols = () =>
    symbolsText
      .split(/[,，\s]+/)
      .map((s) => s.trim())
      .filter(Boolean);

  const loadLabMeta = async () => {
    try {
      const [provRes, listRes] = await Promise.all([
        api.getLabProviders(),
        api.getLabStrategies(),
      ]);
      setProviders(provRes.providers);
      setEnableInMain(provRes.config.enable_in_main);
      const ready = provRes.providers.find((p) => p.configured);
      if (ready && !provRes.providers.some((p) => p.id === selectedProvider && p.configured)) {
        setSelectedProvider(ready.id);
      }
      setSavedList(listRes.strategies);
    } catch (err) {
      onNotify(`策略工坊加载失败: ${err instanceof Error ? err.message : String(err)}`);
    }
  };

  useEffect(() => {
    loadLabMeta();
    return () => {
      if (syncTimerRef.current) window.clearInterval(syncTimerRef.current);
      chartInst.current?.dispose();
    };
  }, []);

  useEffect(() => {
    if (!endDate && tradeDates.length > 0) {
      const latest = tradeDates[0];
      setEndDate(latest);
      const d = new Date(latest);
      d.setDate(d.getDate() - 180);
      setStartDate(d.toISOString().slice(0, 10));
    }
  }, [tradeDates]);

  useEffect(() => {
    const curve: BacktestCurvePoint[] = btResult?.portfolio.equity_curve || [];
    if (subTab !== "portfolio" || !chartRef.current || curve.length < 2) return;
    if (!chartInst.current) {
      chartInst.current = echarts.init(chartRef.current);
    }
    chartInst.current.setOption({
      backgroundColor: "transparent",
      tooltip: { trigger: "axis" },
      legend: {
        data: ["策略净值", "基准净值", "动态回撤(%)"],
        textStyle: { color: "#cbd5e1", fontSize: 11 },
        top: 0,
      },
      axisPointer: { link: [{ xAxisIndex: "all" }] },
      grid: [
        { left: 48, right: 20, top: 32, height: "54%" },
        { left: 48, right: 20, top: "73%", height: "18%" },
      ],
      xAxis: [
        {
          type: "category",
          data: curve.map((p) => p.trade_date),
          axisLabel: { show: false },
          axisLine: { lineStyle: { color: "#334155" } },
        },
        {
          type: "category",
          gridIndex: 1,
          data: curve.map((p) => p.trade_date),
          axisLabel: { color: "#94a3b8", fontSize: 10 },
          axisLine: { lineStyle: { color: "#334155" } },
        },
      ],
      yAxis: [
        {
          type: "value",
          scale: true,
          axisLabel: { color: "#94a3b8", fontSize: 10 },
          splitLine: { lineStyle: { color: "#1e293b" } },
        },
        {
          type: "value",
          gridIndex: 1,
          max: 0,
          axisLabel: { color: "#22c55e", fontSize: 10, formatter: "{value}%" },
          splitLine: { lineStyle: { color: "#1e293b" } },
        },
      ],
      series: [
        {
          name: "策略净值",
          type: "line",
          showSymbol: false,
          lineStyle: { color: "#ef4444", width: 2 },
          itemStyle: { color: "#ef4444" },
          data: curve.map((p) => p.strategy_nav),
        },
        {
          name: "基准净值",
          type: "line",
          showSymbol: false,
          lineStyle: { color: "#38bdf8", width: 1.5, type: "dashed" },
          itemStyle: { color: "#38bdf8" },
          data: curve.map((p) => p.benchmark_nav),
        },
        {
          name: "动态回撤(%)",
          type: "line",
          xAxisIndex: 1,
          yAxisIndex: 1,
          showSymbol: false,
          lineStyle: { color: "#22c55e", width: 1 },
          areaStyle: { color: "rgba(34, 197, 94, 0.25)" },
          itemStyle: { color: "#22c55e" },
          data: curve.map((p) => p.drawdown_pct),
        },
      ],
    });
  }, [btResult, subTab]);

  const applyDslState = (nextDsl: Record<string, any> | null, nextPy: string) => {
    setDsl(nextDsl);
    setPyPreview(nextPy);
    const items = extractEditableParams(nextDsl);
    const initOverrides: Record<string, number> = {};
    items.forEach((it) => {
      initOverrides[it.key] = it.value;
    });
    setParamOverrides(initOverrides);
    if (nextDsl) {
      const sid = String(nextDsl.strategy_id || "");
      if (sid && sid !== "lab_draft") {
        setSaveId(sid);
      } else if (!saveId) {
        setSaveId(`lab_${Date.now().toString(36).slice(-5)}`);
      }
      setSaveName(String(nextDsl.display_name || ""));
    }
  };

  const triggerAutoSync = async (tasks: SyncTaskItem[], targetDsl: Record<string, any> | null) => {
    if (!tasks.length) return;
    if (syncTimerRef.current) window.clearInterval(syncTimerRef.current);
    setSyncRunning(true);
    try {
      const st = await api.startLabSync(tasks);
      setSyncStatus(st);
      syncTimerRef.current = window.setInterval(async () => {
        try {
          const cur = await api.getLabSyncStatus();
          setSyncStatus(cur);
          if (!cur.running) {
            if (syncTimerRef.current) window.clearInterval(syncTimerRef.current);
            syncTimerRef.current = null;
            setSyncRunning(false);
            const recheck = await api.checkLabData({
              dsl: targetDsl,
              universe: buildUniverse(),
              symbols: parseSymbols(),
              start_date: startDate || null,
              end_date: endDate || null,
              benchmark_symbol: benchmark,
            });
            setDataCheck(recheck);
            if (recheck.ready) onNotify("缺失数据已同步完成，可以直接运行回测");
          }
        } catch {
          if (syncTimerRef.current) window.clearInterval(syncTimerRef.current);
          syncTimerRef.current = null;
          setSyncRunning(false);
        }
      }, 700);
    } catch (err) {
      setSyncRunning(false);
      onNotify(`自动同步失败: ${err instanceof Error ? err.message : String(err)}`);
    }
  };

  const handleGenerate = async (overridePrompt?: string, ignoreUnsupported = false) => {
    const text = (overridePrompt !== undefined ? overridePrompt : prompt).trim();
    if (!text) {
      onNotify("请输入自然语言选股策略描述");
      return;
    }
    if (overridePrompt !== undefined) setPrompt(text);
    setGenerating(true);
    try {
      const res = await api.generateLabStrategy({
        prompt: text,
        provider_id: selectedProvider,
        ignore_unsupported: ignoreUnsupported,
        universe: buildUniverse(),
        symbols: parseSymbols(),
        start_date: startDate || null,
        end_date: endDate || null,
        benchmark_symbol: benchmark,
      });
      applyDslState(res.dsl, res.py_preview || "");
      setDataCheck(res.data_check);
      if (
        res.data_check.status === "sync_required" &&
        res.data_check.missing_sync_tasks.length > 0
      ) {
        await triggerAutoSync(res.data_check.missing_sync_tasks, res.dsl);
      }
    } catch (err) {
      onNotify(`策略生成失败: ${err instanceof Error ? err.message : String(err)}`);
    } finally {
      setGenerating(false);
    }
  };

  const handleRunBacktest = async () => {
    if (!dsl) return;
    setRunningBt(true);
    try {
      const res = await api.runLabBacktest({
        dsl,
        param_overrides: paramOverrides,
        universe: buildUniverse(),
        symbols: parseSymbols(),
        start_date: startDate || null,
        end_date: endDate || null,
        backtest_config: {
          hold_days: holdDays,
          take_profit_pct: takeProfit > 0 ? takeProfit : null,
          stop_loss_pct: stopLoss > 0 ? stopLoss : null,
          max_positions: maxPos,
          commission_rate: commission,
          stamp_duty_rate: stampDuty,
          slippage_rate: slippage,
          benchmark_symbol: benchmark,
        },
      });
      setBtResult(res);
      onNotify(
        `回测完成：信号 ${res.signal_eval.total_signals} 次，成交 ${res.portfolio.metrics.trade_count} 笔`
      );
    } catch (err) {
      onNotify(`回测失败: ${err instanceof Error ? err.message : String(err)}`);
    } finally {
      setRunningBt(false);
    }
  };

  const handleSave = async () => {
    if (!dsl || !saveId.trim()) {
      onNotify("请先生成策略并填写策略 ID");
      return;
    }
    setSaving(true);
    try {
      const saved = await api.saveLabStrategy(saveId.trim(), {
        dsl,
        display_name: saveName.trim() || undefined,
        param_overrides: paramOverrides,
      });
      applyDslState(saved.dsl || dsl, saved.py_code || pyPreview);
      await loadLabMeta();
      await onCatalogUpdated();
      onNotify(`已保存至 lab_strategies/${saveId.trim()}.py`);
    } catch (err) {
      onNotify(`保存失败: ${err instanceof Error ? err.message : String(err)}`);
    } finally {
      setSaving(false);
    }
  };

  const handleLoadSaved = async (sid: string) => {
    try {
      const item = await api.getLabStrategy(sid);
      applyDslState(item.dsl || null, item.py_code || "");
      setPrompt(item.description || "");
      const check = await api.checkLabData({
        dsl: item.dsl || null,
        universe: buildUniverse(),
        symbols: parseSymbols(),
        start_date: startDate || null,
        end_date: endDate || null,
        benchmark_symbol: benchmark,
      });
      setDataCheck(check);
      if (check.status === "sync_required" && check.missing_sync_tasks.length > 0) {
        await triggerAutoSync(check.missing_sync_tasks, item.dsl || null);
      }
      onNotify(`已加载实验策略「${item.display_name}」`);
    } catch (err) {
      onNotify(`加载失败: ${err instanceof Error ? err.message : String(err)}`);
    }
  };

  const handlePromote = async (sid: string) => {
    try {
      const res = await api.promoteLabStrategy(sid);
      setSavedList(res.strategies);
      await onCatalogUpdated();
      onNotify(`已将「${sid}」吸收进主模块 strategies/，选股与回测页立即可用`);
    } catch (err) {
      onNotify(`吸收失败: ${err instanceof Error ? err.message : String(err)}`);
    }
  };

  const handleDelete = async (sid: string) => {
    try {
      const res = await api.deleteLabStrategy(sid);
      setSavedList(res.strategies);
      await onCatalogUpdated();
      onNotify(`已删除实验策略「${sid}」`);
    } catch (err) {
      onNotify(`删除失败: ${err instanceof Error ? err.message : String(err)}`);
    }
  };

  const handleToggleMain = async (checked: boolean) => {
    try {
      const cfg = await api.updateLabConfig(checked);
      setEnableInMain(cfg.enable_in_main);
      await onCatalogUpdated();
      onNotify(checked ? "主模块已启用实验策略" : "主模块已关闭实验策略挂载");
    } catch (err) {
      onNotify(`配置更新失败: ${err instanceof Error ? err.message : String(err)}`);
    }
  };

  const editableParams = extractEditableParams(dsl);
  const backtestBlocked = !dsl || syncRunning || dataCheck?.status === "unsupported";
  const syncPct =
    syncStatus && syncStatus.total > 0
      ? Math.min(100, Math.round((syncStatus.completed / syncStatus.total) * 100))
      : 0;

  return (
    <div className="grid grid-cols-1 gap-5 lg:grid-cols-12">
      {/* Left Sidebar: Saved Lab Strategies */}
      <aside className="space-y-4 rounded-xl border border-slate-800 bg-slate-900 p-4 lg:col-span-3">
        <div className="flex items-center justify-between">
          <div>
            <h2 className="text-sm font-bold text-white">第三方实验策略库</h2>
            <p className="text-[11px] text-slate-400">独立保存于 lab_strategies/</p>
          </div>
          <button
            type="button"
            onClick={loadLabMeta}
            className="rounded-lg border border-slate-700 px-2 py-1 text-xs text-slate-300 hover:bg-slate-800"
          >
            <RefreshCw className="h-3.5 w-3.5" />
          </button>
        </div>

        <label className="flex cursor-pointer items-center gap-2 rounded-lg border border-slate-800 bg-slate-950 px-3 py-2 text-xs text-slate-200">
          <input
            type="checkbox"
            checked={enableInMain}
            onChange={(e) => handleToggleMain(e.target.checked)}
          />
          主模块直接启用实验策略
        </label>

        <div className="max-h-[580px] space-y-2.5 overflow-y-auto">
          {savedList.length === 0 && (
            <div className="py-6 text-center text-xs text-slate-500">暂无已保存的实验策略</div>
          )}
          {savedList.map((it) => (
            <div
              key={it.strategy_id}
              className="space-y-2 rounded-lg border border-slate-800 bg-slate-950 p-3"
            >
              <div className="flex items-center justify-between gap-2">
                <span className="text-xs font-semibold text-white">{it.display_name}</span>
                <span
                  className={`rounded px-1.5 py-0.5 text-[10px] ${
                    it.is_promoted
                      ? "bg-emerald-500/20 text-emerald-300"
                      : "bg-slate-800 text-slate-400"
                  }`}
                >
                  {it.is_promoted ? "已吸收" : "实验区"}
                </span>
              </div>
              <div className="font-mono text-[10px] text-slate-500">
                {it.strategy_id} · {it.updated_at}
              </div>
              <div className="flex gap-1.5">
                <button
                  type="button"
                  onClick={() => handleLoadSaved(it.strategy_id)}
                  className="flex-1 rounded bg-slate-800 py-1 text-[11px] text-slate-200 hover:bg-slate-700"
                >
                  加载
                </button>
                <button
                  type="button"
                  onClick={() => handlePromote(it.strategy_id)}
                  className="inline-flex flex-1 items-center justify-center gap-1 rounded bg-sky-600 py-1 text-[11px] font-medium text-white hover:bg-sky-500"
                >
                  <ArrowUpRight className="h-3 w-3" /> 吸收进主模块
                </button>
                <button
                  type="button"
                  onClick={() => handleDelete(it.strategy_id)}
                  className="rounded bg-slate-800 px-2 py-1 text-[11px] text-rose-400 hover:bg-slate-700"
                >
                  <Trash2 className="h-3 w-3" />
                </button>
              </div>
            </div>
          ))}
        </div>
      </aside>

      {/* Right Main Area */}
      <div className="space-y-5 lg:col-span-9">
        {/* Top Card: NL Prompt + Data Check + Editable DSL */}
        <div className="space-y-3 rounded-xl border border-slate-800 bg-slate-900 p-4">
          <div className="flex flex-wrap items-center justify-between gap-3">
            <div>
              <h2 className="flex items-center gap-1.5 text-sm font-bold text-white">
                <Sparkles className="h-4 w-4 text-sky-400" /> AI 自然语言策略工坊
              </h2>
              <p className="text-[11px] text-slate-400">
                自然语言解析 -> 本地数据充足性检测（缺可同步数据自动补齐）-> 确定性向量化回测
              </p>
            </div>
            <select
              value={selectedProvider}
              onChange={(e) => setSelectedProvider(e.target.value)}
              className="rounded-lg border border-slate-700 bg-slate-950 px-3 py-1.5 text-xs text-slate-100"
            >
              {providers.map((p) => (
                <option key={p.id} value={p.id}>
                  {p.name} [{p.configured ? "已就绪" : `未配 ${p.api_key_env || "Key"}`}]
                </option>
              ))}
            </select>
          </div>

          <div className="flex flex-wrap gap-2">
            {EXAMPLE_PROMPTS.map((ex) => (
              <button
                key={ex}
                type="button"
                onClick={() => setPrompt(ex)}
                className="rounded-md border border-slate-700 bg-slate-950 px-2.5 py-1 text-[11px] text-slate-300 hover:border-sky-500"
              >
                {ex}
              </button>
            ))}
          </div>

          <div className="flex gap-3">
            <textarea
              rows={2}
              value={prompt}
              onChange={(e) => setPrompt(e.target.value)}
              placeholder="输入中文选股策略，如：市盈率小于30，总市值小于200亿，5日均线上穿10日均线且放量2倍，剔除ST"
              className="flex-1 rounded-lg border border-slate-700 bg-slate-950 p-2.5 text-xs text-slate-100 outline-none focus:border-sky-500"
            />
            <button
              type="button"
              disabled={generating}
              onClick={() => handleGenerate(undefined, false)}
              className="rounded-lg bg-sky-600 px-5 text-xs font-semibold text-white hover:bg-sky-500 disabled:opacity-50"
            >
              {generating ? "生成中..." : "生成策略"}
            </button>
          </div>

          {/* Data Check Card */}
          {dataCheck && (
            <div
              className={`rounded-lg border p-3 text-xs ${
                dataCheck.status === "ready"
                  ? "border-emerald-700/60 bg-emerald-950/30"
                  : dataCheck.status === "unsupported"
                  ? "border-rose-700/60 bg-rose-950/30"
                  : "border-amber-700/60 bg-amber-950/30"
              }`}
            >
              {dataCheck.status === "ready" && (
                <div className="flex items-center gap-2 text-emerald-300">
                  <CheckCircle2 className="h-4 w-4" />
                  <span>{dataCheck.summary_message}</span>
                </div>
              )}

              {dataCheck.status === "unsupported" && (
                <div className="space-y-2">
                  <div className="flex items-center gap-2 font-semibold text-rose-300">
                    <AlertTriangle className="h-4 w-4" />
                    <span>检测到当前本地暂不支持的数据条件</span>
                  </div>
                  {dataCheck.unsupported_items.map((u) => (
                    <div
                      key={u.field}
                      className="rounded bg-slate-950/70 px-2.5 py-1.5 text-[11px] text-slate-300"
                    >
                      <div className="font-semibold text-rose-200">{u.label}</div>
                      <div className="text-slate-400">
                        触发句: 「{u.matched_text}」 · 建议数据源: {u.suggested_source}
                      </div>
                    </div>
                  ))}
                  {dataCheck.cleaned_prompt ? (
                    <button
                      type="button"
                      onClick={() => handleGenerate(dataCheck.cleaned_prompt, true)}
                      className="rounded bg-amber-600 px-3 py-1 text-xs font-medium text-white hover:bg-amber-500"
                    >
                      去掉不支持条件后重新生成
                    </button>
                  ) : (
                    <div className="text-[11px] text-amber-300">
                      去掉不支持条件后无剩余规则，请补充量价或估值条件。
                    </div>
                  )}
                </div>
              )}

              {dataCheck.status === "sync_required" && (
                <div className="space-y-2">
                  <div className="flex items-center justify-between">
                    <span className="font-semibold text-amber-300">
                      需要补充可同步数据（已按当前回测池自动触发同步）
                    </span>
                    {syncRunning ? (
                      <button
                        type="button"
                        onClick={() => api.stopLabSync()}
                        className="rounded border border-rose-700 px-2.5 py-1 text-[11px] text-rose-300"
                      >
                        取消同步
                      </button>
                    ) : (
                      <button
                        type="button"
                        onClick={() => triggerAutoSync(dataCheck.missing_sync_tasks, dsl)}
                        className="rounded bg-amber-600 px-2.5 py-1 text-[11px] text-white"
                      >
                        重新同步
                      </button>
                    )}
                  </div>
                  {dataCheck.missing_sync_tasks.map((t) => (
                    <div key={t.domain} className="text-[11px] text-amber-200">
                      • {t.title} ({t.start_date} ~ {t.end_date})
                    </div>
                  ))}
                  <div className="text-[11px] text-slate-300">
                    {syncStatus?.message || "等待同步..."} ({syncPct}%)
                  </div>
                  <div className="h-2 w-full overflow-hidden rounded-full bg-slate-800">
                    <div
                      className="h-full bg-sky-500 transition-all"
                      style={{ width: `${syncPct}%` }}
                    />
                  </div>
                </div>
              )}
            </div>
          )}

          {/* DSL Card */}
          {dsl && (
            <div className="space-y-3 border-t border-slate-800 pt-3">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div className="flex items-center gap-2">
                  <span className="text-sm font-bold text-white">{dsl.display_name}</span>
                  <span className="rounded bg-slate-800 px-2 py-0.5 text-[11px] text-slate-300">
                    回溯 {dataCheck?.required_lookback_days ?? 20} 日
                  </span>
                </div>
                <button
                  type="button"
                  onClick={() => setShowCode(!showCode)}
                  className="inline-flex items-center gap-1 rounded border border-slate-700 px-2.5 py-1 text-[11px] text-slate-300 hover:bg-slate-800"
                >
                  <Code2 className="h-3.5 w-3.5" /> {showCode ? "隐藏代码" : "查看独立 Python 代码"}
                </button>
              </div>

              {Array.isArray(dsl.explanation) && dsl.explanation.length > 0 && (
                <ul className="list-disc space-y-0.5 pl-5 text-xs text-slate-300">
                  {dsl.explanation.map((line: string, i: number) => (
                    <li key={i}>{line}</li>
                  ))}
                </ul>
              )}

              {editableParams.length > 0 && (
                <div className="grid grid-cols-1 gap-2.5 sm:grid-cols-3">
                  {editableParams.map((p) => (
                    <div
                      key={p.key}
                      className="rounded-lg border border-slate-800 bg-slate-950 px-3 py-2"
                    >
                      <label className="mb-1 block text-[11px] text-slate-400">{p.title}</label>
                      <input
                        type="number"
                        step="any"
                        value={paramOverrides[p.key] ?? p.value}
                        onChange={(e) =>
                          setParamOverrides((prev) => ({
                            ...prev,
                            [p.key]: Number(e.target.value),
                          }))
                        }
                        className="w-full rounded border border-slate-700 bg-slate-900 px-2 py-1 text-xs text-white"
                      />
                    </div>
                  ))}
                </div>
              )}

              {showCode && (
                <pre className="max-h-60 overflow-auto rounded-lg border border-slate-800 bg-slate-950 p-3 font-mono text-[11px] text-slate-300">
                  {pyPreview}
                </pre>
              )}

              <div className="flex flex-wrap items-center gap-2 rounded-lg border border-slate-800 bg-slate-950 p-2.5">
                <input
                  type="text"
                  value={saveId}
                  onChange={(e) => setSaveId(e.target.value)}
                  placeholder="策略 ID (如 low_pe_surge)"
                  className="min-w-[180px] flex-1 rounded border border-slate-700 bg-slate-900 px-2.5 py-1.5 text-xs text-white"
                />
                <input
                  type="text"
                  value={saveName}
                  onChange={(e) => setSaveName(e.target.value)}
                  placeholder="策略显示名称"
                  className="min-w-[180px] flex-1 rounded border border-slate-700 bg-slate-900 px-2.5 py-1.5 text-xs text-white"
                />
                <button
                  type="button"
                  disabled={saving}
                  onClick={handleSave}
                  className="inline-flex items-center gap-1 rounded bg-emerald-600 px-3.5 py-1.5 text-xs font-semibold text-white hover:bg-emerald-500 disabled:opacity-50"
                >
                  <Save className="h-3.5 w-3.5" /> 保存至实验模块
                </button>
              </div>
            </div>
          )}
        </div>

        {/* Bottom Card: Dual Backtest */}
        <div className="space-y-4 rounded-xl border border-slate-800 bg-slate-900 p-4">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <h3 className="text-sm font-bold text-white">策略回测验证（指定标的 / 股票池）</h3>
            <button
              type="button"
              disabled={backtestBlocked || runningBt}
              onClick={handleRunBacktest}
              className="inline-flex items-center gap-1.5 rounded-lg bg-amber-600 px-4 py-1.5 text-xs font-semibold text-white hover:bg-amber-500 disabled:opacity-45"
            >
              <Play className="h-3.5 w-3.5" /> {runningBt ? "回测中..." : "运行回测验证"}
            </button>
          </div>

          <div className="grid grid-cols-1 gap-3 sm:grid-cols-3">
            <div>
              <label className="mb-1 block text-[11px] text-slate-400">
                指定标的 (留空按板块)
              </label>
              <input
                type="text"
                value={symbolsText}
                onChange={(e) => setSymbolsText(e.target.value)}
                placeholder="如 000001,600519 或 999001.SH"
                className="w-full rounded border border-slate-700 bg-slate-950 px-2.5 py-1.5 text-xs text-white"
              />
            </div>
            <div>
              <label className="mb-1 block text-[11px] text-slate-400">回测区间</label>
              <div className="flex items-center gap-1.5">
                <input
                  type="date"
                  value={startDate}
                  onChange={(e) => setStartDate(e.target.value)}
                  className="w-full rounded border border-slate-700 bg-slate-950 px-2 py-1.5 text-xs text-white"
                />
                <span className="text-slate-500">~</span>
                <input
                  type="date"
                  value={endDate}
                  onChange={(e) => setEndDate(e.target.value)}
                  className="w-full rounded border border-slate-700 bg-slate-950 px-2 py-1.5 text-xs text-white"
                />
              </div>
            </div>
            <div>
              <label className="mb-1 block text-[11px] text-slate-400">基准 &amp; 筛选</label>
              <div className="flex items-center gap-2">
                <select
                  value={benchmark}
                  onChange={(e) => setBenchmark(e.target.value)}
                  className="flex-1 rounded border border-slate-700 bg-slate-950 px-2.5 py-1.5 text-xs text-white"
                >
                  <option value="000300.SH">沪深300 (000300.SH)</option>
                  <option value="000905.SH">中证500 (000905.SH)</option>
                </select>
                <label className="flex items-center gap-1 text-xs text-slate-300">
                  <input
                    type="checkbox"
                    checked={excludeSt}
                    onChange={(e) => setExcludeSt(e.target.checked)}
                  />
                  剔除ST
                </label>
              </div>
            </div>
          </div>

          <div className="flex flex-wrap items-center justify-between gap-2 text-[11px] text-slate-400">
            <div className="flex flex-wrap gap-1.5">
              {ALL_BOARDS.map((b) => {
                const active = boards.includes(b);
                return (
                  <button
                    key={b}
                    type="button"
                    onClick={() =>
                      setBoards((prev) =>
                        prev.includes(b) ? prev.filter((x) => x !== b) : [...prev, b]
                      )
                    }
                    className={`rounded border px-2 py-1 ${
                      active
                        ? "border-sky-500/60 bg-sky-500/15 text-sky-300"
                        : "border-slate-800 bg-slate-950 text-slate-500"
                    }`}
                  >
                    {BOARD_LABELS[b]}
                  </button>
                );
              })}
            </div>
            <div className="flex flex-wrap items-center gap-2">
              <span>
                持有
                <input
                  type="number"
                  value={holdDays}
                  onChange={(e) => setHoldDays(Number(e.target.value))}
                  className="ml-1 w-12 rounded border border-slate-700 bg-slate-950 px-1 py-0.5 text-center text-white"
                />
                天
              </span>
              <span>
                止盈
                <input
                  type="number"
                  value={takeProfit}
                  onChange={(e) => setTakeProfit(Number(e.target.value))}
                  className="ml-1 w-14 rounded border border-slate-700 bg-slate-950 px-1 py-0.5 text-center text-white"
                />
                %
              </span>
              <span>
                止损
                <input
                  type="number"
                  value={stopLoss}
                  onChange={(e) => setStopLoss(Number(e.target.value))}
                  className="ml-1 w-14 rounded border border-slate-700 bg-slate-950 px-1 py-0.5 text-center text-white"
                />
                %
              </span>
              <span>
                持仓上限
                <input
                  type="number"
                  value={maxPos}
                  onChange={(e) => setMaxPos(Number(e.target.value))}
                  className="ml-1 w-12 rounded border border-slate-700 bg-slate-950 px-1 py-0.5 text-center text-white"
                />
                只
              </span>
              <span>
                佣金
                <input
                  type="number"
                  step="0.0001"
                  value={commission}
                  onChange={(e) => setCommission(Number(e.target.value))}
                  className="ml-1 w-16 rounded border border-slate-700 bg-slate-950 px-1 py-0.5 text-center text-white"
                />
              </span>
              <span>
                印花税
                <input
                  type="number"
                  step="0.0001"
                  value={stampDuty}
                  onChange={(e) => setStampDuty(Number(e.target.value))}
                  className="ml-1 w-16 rounded border border-slate-700 bg-slate-950 px-1 py-0.5 text-center text-white"
                />
              </span>
              <span>
                滑点
                <input
                  type="number"
                  step="0.0005"
                  value={slippage}
                  onChange={(e) => setSlippage(Number(e.target.value))}
                  className="ml-1 w-16 rounded border border-slate-700 bg-slate-950 px-1 py-0.5 text-center text-white"
                />
              </span>
            </div>
          </div>

          <div className="inline-flex rounded-lg border border-slate-800 bg-slate-950 p-1 text-xs">
            <button
              type="button"
              onClick={() => setSubTab("portfolio")}
              className={`rounded-md px-3 py-1 font-medium ${
                subTab === "portfolio" ? "bg-sky-600 text-white" : "text-slate-400"
              }`}
            >
              组合回测 (净值曲线)
            </button>
            <button
              type="button"
              onClick={() => setSubTab("signals")}
              className={`rounded-md px-3 py-1 font-medium ${
                subTab === "signals" ? "bg-sky-600 text-white" : "text-slate-400"
              }`}
            >
              信号胜率统计 (T+N)
            </button>
          </div>

          {subTab === "portfolio" && btResult && (
            <div className="space-y-4">
              <div className="grid grid-cols-2 gap-3 sm:grid-cols-4">
                {[
                  {
                    label: "策略总收益",
                    val: `${btResult.portfolio.metrics.total_return_pct >= 0 ? "+" : ""}${
                      btResult.portfolio.metrics.total_return_pct
                    }%`,
                    cls:
                      btResult.portfolio.metrics.total_return_pct >= 0
                        ? "text-red-500"
                        : "text-green-500",
                  },
                  {
                    label: "年化收益",
                    val: `${btResult.portfolio.metrics.annual_return_pct >= 0 ? "+" : ""}${
                      btResult.portfolio.metrics.annual_return_pct
                    }%`,
                    cls:
                      btResult.portfolio.metrics.annual_return_pct >= 0
                        ? "text-red-500"
                        : "text-green-500",
                  },
                  {
                    label: `基准收益 (${btResult.portfolio.benchmark_symbol})`,
                    val:
                      btResult.portfolio.metrics.benchmark_return_pct == null
                        ? "-"
                        : `${
                            btResult.portfolio.metrics.benchmark_return_pct >= 0 ? "+" : ""
                          }${btResult.portfolio.metrics.benchmark_return_pct}%`,
                    cls:
                      (btResult.portfolio.metrics.benchmark_return_pct ?? 0) >= 0
                        ? "text-red-500"
                        : "text-green-500",
                  },
                  {
                    label: "相对超额收益",
                    val:
                      btResult.portfolio.metrics.excess_return_pct == null
                        ? "-"
                        : `${
                            btResult.portfolio.metrics.excess_return_pct >= 0 ? "+" : ""
                          }${btResult.portfolio.metrics.excess_return_pct}%`,
                    cls:
                      (btResult.portfolio.metrics.excess_return_pct ?? 0) >= 0
                        ? "text-red-500"
                        : "text-green-500",
                  },
                  {
                    label: "最大回撤",
                    val: `-${btResult.portfolio.metrics.max_drawdown_pct}%`,
                    cls: "text-green-500",
                  },
                  {
                    label: "夏普比率",
                    val: String(btResult.portfolio.metrics.sharpe_ratio),
                    cls: "text-white",
                  },
                  {
                    label: "交易胜率 / 盈亏比",
                    val: `${btResult.portfolio.metrics.win_rate_pct}% / ${btResult.portfolio.metrics.profit_loss_ratio}`,
                    cls: "text-white",
                  },
                  {
                    label: "成交笔数 / 跳过",
                    val: `${btResult.portfolio.metrics.trade_count} / ${btResult.portfolio.metrics.skipped_limit_or_suspend}`,
                    cls: "text-white",
                  },
                ].map((k) => (
                  <div
                    key={k.label}
                    className="rounded-lg border border-slate-800 bg-slate-950 p-3"
                  >
                    <div className="text-[11px] text-slate-400">{k.label}</div>
                    <div className={`mt-1 font-mono text-base font-bold ${k.cls}`}>{k.val}</div>
                  </div>
                ))}
              </div>

              <div className="rounded-lg border border-slate-800 bg-slate-950 p-3">
                <div ref={chartRef} className="h-[260px] w-full" />
              </div>

              <div className="overflow-x-auto rounded-lg border border-slate-800">
                <table className="w-full text-left text-xs">
                  <thead className="bg-slate-950 text-slate-400">
                    <tr>
                      <th className="px-3 py-2">股票</th>
                      <th className="px-3 py-2">信号日</th>
                      <th className="px-3 py-2">买入日</th>
                      <th className="px-3 py-2">买入价</th>
                      <th className="px-3 py-2">卖出日</th>
                      <th className="px-3 py-2">卖出价</th>
                      <th className="px-3 py-2">持有</th>
                      <th className="px-3 py-2">净收益率</th>
                      <th className="px-3 py-2">平仓原因</th>
                    </tr>
                  </thead>
                  <tbody>
                    {btResult.portfolio.trades.map((t, i) => (
                      <tr
                        key={`${t.symbol}-${t.entry_date}-${i}`}
                        onClick={() =>
                          onInspectSignal({
                            symbol: t.symbol,
                            name: t.name,
                            anchorDate: t.signal_date,
                            triggerDate: t.signal_date,
                            offsetDays: 0,
                            volumeRatio: 0,
                            matchedRule: dsl?.display_name || "实验策略",
                            centerDate: t.signal_date,
                            strategyIdOverride: btResult.kline_strategy_id,
                            paramsOverride: {},
                            universeOverride: buildUniverse(),
                          })
                        }
                        className="cursor-pointer border-t border-slate-800 hover:bg-slate-800/60"
                      >
                        <td className="px-3 py-2 font-medium text-white">
                          {t.name}{" "}
                          <span className="font-mono text-[11px] text-slate-400">{t.code}</span>
                        </td>
                        <td className="px-3 py-2 font-mono">{t.signal_date}</td>
                        <td className="px-3 py-2 font-mono">{t.entry_date}</td>
                        <td className="px-3 py-2 font-mono">{t.entry_price.toFixed(2)}</td>
                        <td className="px-3 py-2 font-mono">{t.exit_date}</td>
                        <td className="px-3 py-2 font-mono">{t.exit_price.toFixed(2)}</td>
                        <td className="px-3 py-2 font-mono">{t.hold_days}天</td>
                        <td
                          className={`px-3 py-2 font-mono font-bold ${
                            t.return_pct >= 0 ? "text-red-500" : "text-green-500"
                          }`}
                        >
                          {t.return_pct >= 0 ? "+" : ""}
                          {t.return_pct}%
                        </td>
                        <td className="px-3 py-2">
                          <span className="rounded bg-slate-800 px-2 py-0.5 text-[11px]">
                            {t.exit_reason}
                          </span>
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </div>
          )}

          {subTab === "signals" && btResult && (
            <div className="space-y-4">
              <div className="grid grid-cols-2 gap-3 sm:grid-cols-4">
                {btResult.signal_eval.horizon_stats.map((h) => (
                  <div
                    key={h.horizon}
                    className="rounded-lg border border-slate-800 bg-slate-950 p-3"
                  >
                    <div className="text-[11px] text-slate-400">
                      {h.horizon} (样本 {h.sample_count})
                    </div>
                    <div
                      className={`mt-1 font-mono text-base font-bold ${
                        h.avg_return >= 0 ? "text-red-500" : "text-green-500"
                      }`}
                    >
                      胜率 {h.win_rate}% · 均 {h.avg_return >= 0 ? "+" : ""}
                      {h.avg_return}%
                    </div>
                  </div>
                ))}
              </div>

              <div className="overflow-x-auto rounded-lg border border-slate-800">
                <table className="w-full text-left text-xs">
                  <thead className="bg-slate-950 text-slate-400">
                    <tr>
                      <th className="px-3 py-2">触发日</th>
                      <th className="px-3 py-2">股票</th>
                      <th className="px-3 py-2">收盘</th>
                      <th className="px-3 py-2">涨跌幅</th>
                      <th className="px-3 py-2">T+1</th>
                      <th className="px-3 py-2">T+3</th>
                      <th className="px-3 py-2">T+5</th>
                      <th className="px-3 py-2">T+10</th>
                    </tr>
                  </thead>
                  <tbody>
                    {btResult.signal_eval.recent_signals.map((s, i) => (
                      <tr
                        key={`${s.symbol}-${s.trade_date}-${i}`}
                        onClick={() =>
                          onInspectSignal({
                            symbol: s.symbol,
                            name: s.name,
                            anchorDate: s.anchor_date || s.trade_date,
                            triggerDate: s.trade_date,
                            offsetDays: s.offset_days,
                            volumeRatio: s.volume_ratio,
                            matchedRule: s.matched_rule,
                            centerDate: s.trade_date,
                            strategyIdOverride: btResult.kline_strategy_id,
                            paramsOverride: {},
                            universeOverride: buildUniverse(),
                          })
                        }
                        className="cursor-pointer border-t border-slate-800 hover:bg-slate-800/60"
                      >
                        <td className="px-3 py-2 font-mono">{s.trade_date}</td>
                        <td className="px-3 py-2 font-medium text-white">
                          {s.name}{" "}
                          <span className="font-mono text-[11px] text-slate-400">{s.code}</span>
                        </td>
                        <td className="px-3 py-2 font-mono">{s.close.toFixed(2)}</td>
                        <td
                          className={`px-3 py-2 font-mono font-bold ${
                            s.pct_chg >= 0 ? "text-red-500" : "text-green-500"
                          }`}
                        >
                          {s.pct_chg >= 0 ? "+" : ""}
                          {s.pct_chg}%
                        </td>
                        {[s.fwd_ret_1, s.fwd_ret_3, s.fwd_ret_5, s.fwd_ret_10].map((v, idx) => (
                          <td
                            key={idx}
                            className={`px-3 py-2 font-mono ${
                              v == null
                                ? "text-slate-500"
                                : v >= 0
                                ? "text-red-500"
                                : "text-green-500"
                            }`}
                          >
                            {v == null ? "-" : `${v >= 0 ? "+" : ""}${v}%`}
                          </td>
                        ))}
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </div>
          )}
        </div>
      </div>
    </div>
  );
};
