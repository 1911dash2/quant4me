import React, { useEffect, useRef, useState } from "react";
import * as echarts from "echarts";
import { BarChart3, CandlestickChart } from "lucide-react";
import { api } from "../api/client";
import {
  BOARD_LABELS,
  type EvaluateResponse,
  type HistoricalSignalRecord,
  type StrategyMeta,
  type StrategyPreset,
  type UniverseConfig,
} from "../types";
import { StrategyConfigPanel } from "../components/StrategyConfigPanel";
import type { SelectedSignalFocus } from "../components/StockKlineModal";

interface Props {
  strategies: StrategyMeta[];
  presets: StrategyPreset[];
  selectedStrategyId: string;
  selectedPresetName: string;
  strategyName: string;
  params: Record<string, any>;
  universe: UniverseConfig;
  symbolsText: string;
  tradeDates: string[];
  saving: boolean;
  onSelectPreset: (name: string) => void;
  onSelectStrategy: (id: string) => void;
  onChangeParams: (next: Record<string, any>) => void;
  onChangeUniverse: (next: UniverseConfig) => void;
  onChangeSymbolsText: (text: string) => void;
  onQuickKline: () => void;
  onSavePreset: () => void;
  onSaveAsPreset: (displayName: string) => void;
  onDeletePreset: () => void;
  onInspectSignal: (sig: SelectedSignalFocus) => void;
}

export const EvaluatorPage: React.FC<Props> = ({
  strategies,
  presets,
  selectedStrategyId,
  selectedPresetName,
  strategyName,
  params,
  universe,
  symbolsText,
  tradeDates,
  saving,
  onSelectPreset,
  onSelectStrategy,
  onChangeParams,
  onChangeUniverse,
  onChangeSymbolsText,
  onQuickKline,
  onSavePreset,
  onSaveAsPreset,
  onDeletePreset,
  onInspectSignal,
}) => {
  const [startDate, setStartDate] = useState("");
  const [endDate, setEndDate] = useState("");
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [result, setResult] = useState<EvaluateResponse | null>(null);

  const horizonChartRef = useRef<HTMLDivElement | null>(null);
  const monthlyChartRef = useRef<HTMLDivElement | null>(null);

  const runEval = async () => {
    setLoading(true);
    setError(null);
    try {
      const syms = symbolsText
        .split(/[\s,，]+/)
        .map((s) => s.trim())
        .filter(Boolean);
      const res = await api.runEvaluate({
        strategy_id: selectedStrategyId,
        params,
        universe,
        period: universe.period || "day",
        start_date: startDate || null,
        end_date: endDate || null,
        symbols: syms,
      });
      setResult(res);
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    runEval();
  }, [selectedStrategyId, selectedPresetName]);

  useEffect(() => {
    if (!result || !horizonChartRef.current) return;
    const chart = echarts.init(horizonChartRef.current);
    chart.setOption({
      backgroundColor: "transparent",
      tooltip: { trigger: "axis" },
      legend: { data: ["平均收益(%)", "胜率(%)"], textStyle: { color: "#94a3b8", fontSize: 11 } },
      grid: { left: 45, right: 45, top: 36, bottom: 28 },
      xAxis: {
        type: "category",
        data: result.horizon_stats.map((h) => h.horizon),
        axisLabel: { color: "#cbd5e1" },
      },
      yAxis: [
        {
          type: "value",
          name: "收益(%)",
          nameTextStyle: { color: "#94a3b8" },
          splitLine: { lineStyle: { color: "#1e293b" } },
          axisLabel: { color: "#94a3b8" },
        },
        {
          type: "value",
          name: "胜率(%)",
          min: 0,
          max: 100,
          nameTextStyle: { color: "#94a3b8" },
          splitLine: { show: false },
          axisLabel: { color: "#94a3b8" },
        },
      ],
      series: [
        {
          name: "平均收益(%)",
          type: "bar",
          data: result.horizon_stats.map((h) => ({
            value: h.avg_return,
            itemStyle: { color: h.avg_return >= 0 ? "#ef4444" : "#22c55e" },
          })),
          barMaxWidth: 36,
        },
        {
          name: "胜率(%)",
          type: "line",
          yAxisIndex: 1,
          data: result.horizon_stats.map((h) => h.win_rate),
          itemStyle: { color: "#38bdf8" },
          lineStyle: { width: 2.5 },
        },
      ],
    });
    const onResize = () => chart.resize();
    window.addEventListener("resize", onResize);
    return () => {
      window.removeEventListener("resize", onResize);
      chart.dispose();
    };
  }, [result]);

  useEffect(() => {
    if (!result || !monthlyChartRef.current) return;
    const chart = echarts.init(monthlyChartRef.current);
    chart.setOption({
      backgroundColor: "transparent",
      tooltip: { trigger: "axis" },
      grid: { left: 40, right: 20, top: 24, bottom: 30 },
      xAxis: {
        type: "category",
        data: result.monthly_counts.map((m) => m.month),
        axisLabel: { color: "#94a3b8", fontSize: 10 },
      },
      yAxis: {
        type: "value",
        splitLine: { lineStyle: { color: "#1e293b" } },
        axisLabel: { color: "#94a3b8" },
      },
      series: [
        {
          name: "月度触发信号数",
          type: "bar",
          data: result.monthly_counts.map((m) => m.count),
          itemStyle: { color: "#f59e0b" },
          barMaxWidth: 22,
        },
      ],
    });
    const onResize = () => chart.resize();
    window.addEventListener("resize", onResize);
    return () => {
      window.removeEventListener("resize", onResize);
      chart.dispose();
    };
  }, [result]);

  const fmtRet = (v: number | null) => {
    if (v === null || v === undefined) return <span className="text-slate-600">-</span>;
    return (
      <span className={`font-mono font-semibold ${v >= 0 ? "text-red-400" : "text-emerald-400"}`}>
        {v > 0 ? "+" : ""}
        {v.toFixed(2)}%
      </span>
    );
  };

  const inspectHist = (r: HistoricalSignalRecord) => {
    onInspectSignal({
      symbol: r.symbol,
      name: r.name,
      anchorDate: r.anchor_date,
      triggerDate: r.trade_date,
      offsetDays: r.offset_days,
      volumeRatio: r.volume_ratio,
      matchedRule: r.matched_rule,
      centerDate: r.trade_date,
    });
  };

  return (
    <div className="grid grid-cols-1 gap-5 lg:grid-cols-12">
      <div className="lg:col-span-4 xl:col-span-3">
        <StrategyConfigPanel
          strategies={strategies}
          presets={presets}
          selectedStrategyId={selectedStrategyId}
          selectedPresetName={selectedPresetName}
          params={params}
          universe={universe}
          symbolsText={symbolsText}
          tradeDates={tradeDates}
          panelMode="evaluator"
          evalStartDate={startDate}
          evalEndDate={endDate}
          running={loading}
          saving={saving}
          onSelectPreset={onSelectPreset}
          onSelectStrategy={onSelectStrategy}
          onChangeParams={onChangeParams}
          onChangeUniverse={onChangeUniverse}
          onChangeSymbolsText={onChangeSymbolsText}
          onQuickKline={onQuickKline}
          onChangeEvalStartDate={setStartDate}
          onChangeEvalEndDate={setEndDate}
          onRun={runEval}
          onSavePreset={onSavePreset}
          onSaveAsPreset={onSaveAsPreset}
          onDeletePreset={onDeletePreset}
        />
      </div>

      <div className="space-y-5 lg:col-span-8 xl:col-span-9">
        <div className="rounded-xl border border-slate-800 bg-slate-900/90 p-4">
          <h2 className="flex items-center gap-2 text-base font-bold text-white">
            <BarChart3 className="h-5 w-5 text-sky-400" /> 历史信号统计评估 — {strategyName}
          </h2>
          <p className="mt-0.5 text-xs text-slate-400">
            直接调整左侧参数与股票池范围并点击“立即运行回测”，向量化回溯本地全历史区间，统计信号触发后 T+1 / T+3 / T+5 / T+10 收益分布。
          </p>
        </div>

        {error && (
          <div className="rounded-lg border border-red-800 bg-red-950/50 px-4 py-2 text-xs text-red-300">
            {error}
          </div>
        )}

      {result && (
        <>
          <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-4">
            {result.horizon_stats.map((h) => (
              <div
                key={h.horizon}
                className="rounded-xl border border-slate-800 bg-slate-900/90 p-4"
              >
                <div className="flex items-center justify-between">
                  <span className="text-sm font-bold text-white">持有 {h.horizon}</span>
                  <span className="text-xs text-slate-400">样本 {h.sample_count}</span>
                </div>
                <div className="mt-3 flex items-baseline justify-between">
                  <div>
                    <div className="text-[11px] text-slate-400">胜率</div>
                    <div className="text-xl font-bold text-sky-400">{h.win_rate.toFixed(1)}%</div>
                  </div>
                  <div className="text-right">
                    <div className="text-[11px] text-slate-400">平均收益</div>
                    <div
                      className={`text-xl font-bold ${
                        h.avg_return >= 0 ? "text-red-400" : "text-emerald-400"
                      }`}
                    >
                      {h.avg_return > 0 ? "+" : ""}
                      {h.avg_return.toFixed(2)}%
                    </div>
                  </div>
                </div>
                <div className="mt-3 flex justify-between border-t border-slate-800 pt-2 text-[11px] text-slate-400">
                  <span>中位数: {h.median_return.toFixed(2)}%</span>
                  <span>
                    盈/亏均值: +{h.avg_win.toFixed(1)}% / {h.avg_loss.toFixed(1)}%
                  </span>
                </div>
              </div>
            ))}
          </div>

          <div className="grid grid-cols-1 gap-4 lg:grid-cols-2">
            <div className="rounded-xl border border-slate-800 bg-slate-900/90 p-4">
              <h3 className="mb-2 text-xs font-semibold text-slate-300">各持有周期收益与胜率</h3>
              <div ref={horizonChartRef} className="h-64 w-full" />
            </div>
            <div className="rounded-xl border border-slate-800 bg-slate-900/90 p-4">
              <h3 className="mb-2 text-xs font-semibold text-slate-300">
                月度信号频次分布（总信号 {result.total_signals} 次 · {result.elapsed_ms} ms）
              </h3>
              <div ref={monthlyChartRef} className="h-64 w-full" />
            </div>
          </div>

          <div className="overflow-hidden rounded-xl border border-slate-800 bg-slate-900/90">
            <div className="border-b border-slate-800 px-4 py-3 text-xs font-semibold text-slate-300">
              最近历史信号明细（点击任意行即可回看当时 K 线与 [T / T+k] 触发点）
            </div>
            <div className="overflow-x-auto">
              <table className="w-full text-left text-xs">
                <thead className="border-b border-slate-800 bg-slate-950/70 text-slate-400">
                  <tr>
                    <th className="px-4 py-2.5">触发日期</th>
                    <th className="px-3 py-2.5">代码 / 名称</th>
                    <th className="px-3 py-2.5">板块</th>
                    <th className="px-3 py-2.5">触发分支</th>
                    <th className="px-3 py-2.5">当日涨幅</th>
                    <th className="px-3 py-2.5">T+1</th>
                    <th className="px-3 py-2.5">T+3</th>
                    <th className="px-3 py-2.5">T+5</th>
                    <th className="px-3 py-2.5">T+10</th>
                    <th className="px-3 py-2.5 text-right">复盘</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-slate-800/70">
                  {result.recent_signals.map((r, i) => (
                    <tr
                      key={`${r.symbol}-${r.trade_date}-${i}`}
                      onClick={() => inspectHist(r)}
                      className="cursor-pointer hover:bg-slate-800/60"
                    >
                      <td className="px-4 py-2.5 font-mono text-slate-200">{r.trade_date}</td>
                      <td className="px-3 py-2.5">
                        <span className="font-semibold text-white">{r.name}</span>{" "}
                        <span className="font-mono text-slate-400">{r.code}</span>
                      </td>
                      <td className="px-3 py-2.5 text-slate-400">
                        {BOARD_LABELS[r.board] || r.board}
                      </td>
                      <td className="px-3 py-2.5">
                        <span className="rounded bg-red-500/15 px-2 py-0.5 text-red-300">
                          {r.matched_rule}
                        </span>
                      </td>
                      <td className="px-3 py-2.5">{fmtRet(r.pct_chg)}</td>
                      <td className="px-3 py-2.5">{fmtRet(r.fwd_ret_1)}</td>
                      <td className="px-3 py-2.5">{fmtRet(r.fwd_ret_3)}</td>
                      <td className="px-3 py-2.5">{fmtRet(r.fwd_ret_5)}</td>
                      <td className="px-3 py-2.5">{fmtRet(r.fwd_ret_10)}</td>
                      <td className="px-3 py-2.5 text-right">
                        <button
                          type="button"
                          onClick={(e) => {
                            e.stopPropagation();
                            inspectHist(r);
                          }}
                          className="inline-flex items-center gap-1 rounded bg-slate-800 px-2 py-1 text-[11px] text-sky-400 hover:bg-sky-600 hover:text-white"
                        >
                          <CandlestickChart className="h-3.5 w-3.5" /> K线
                        </button>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </div>
        </>
      )}
      </div>
    </div>
  );
};
