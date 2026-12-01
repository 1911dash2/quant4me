import React, { useMemo, useState } from "react";
import { Download, Search, CandlestickChart, ArrowUpDown } from "lucide-react";
import { api } from "../api/client";
import {
  BOARD_LABELS,
  type ScreenResponse,
  type SignalHit,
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
  params: Record<string, any>;
  universe: UniverseConfig;
  symbolsText: string;
  screenScope: "single" | "range";
  tradeDates: string[];
  targetDate: string;
  screenStartDate: string;
  screenEndDate: string;
  screenResult: ScreenResponse | null;
  running: boolean;
  saving: boolean;
  onSelectPreset: (name: string) => void;
  onSelectStrategy: (id: string) => void;
  onChangeParams: (next: Record<string, any>) => void;
  onChangeUniverse: (next: UniverseConfig) => void;
  onChangeSymbolsText: (text: string) => void;
  onChangeScreenScope: (scope: "single" | "range") => void;
  onChangeTargetDate: (d: string) => void;
  onChangeScreenStartDate: (d: string) => void;
  onChangeScreenEndDate: (d: string) => void;
  onQuickKline: () => void;
  onRun: () => void;
  onSavePreset: () => void;
  onSaveAsPreset: (displayName: string) => void;
  onDeletePreset: () => void;
  onInspectSignal: (sig: SelectedSignalFocus) => void;
  onJumpDataHub: () => void;
}

export const ScreenerPage: React.FC<Props> = ({
  strategies,
  presets,
  selectedStrategyId,
  selectedPresetName,
  params,
  universe,
  symbolsText,
  screenScope,
  tradeDates,
  targetDate,
  screenStartDate,
  screenEndDate,
  screenResult,
  running,
  saving,
  onSelectPreset,
  onSelectStrategy,
  onChangeParams,
  onChangeUniverse,
  onChangeSymbolsText,
  onChangeScreenScope,
  onChangeTargetDate,
  onChangeScreenStartDate,
  onChangeScreenEndDate,
  onQuickKline,
  onRun,
  onSavePreset,
  onSaveAsPreset,
  onDeletePreset,
  onInspectSignal,
  onJumpDataHub,
}) => {
  const [search, setSearch] = useState("");
  const [sortField, setSortField] = useState<"volume_ratio" | "pct_chg" | "close">("volume_ratio");
  const [sortDesc, setSortDesc] = useState(true);

  const filteredHits = useMemo(() => {
    const raw = screenResult?.hits || [];
    const q = search.trim().toLowerCase();
    const list = q
      ? raw.filter(
          (h) =>
            h.code.toLowerCase().includes(q) ||
            h.name.toLowerCase().includes(q) ||
            h.matched_rule.toLowerCase().includes(q)
        )
      : [...raw];
    list.sort((a, b) => {
      const av = a[sortField];
      const bv = b[sortField];
      return sortDesc ? bv - av : av - bv;
    });
    return list;
  }, [screenResult, search, sortField, sortDesc]);

  const toggleSort = (f: "volume_ratio" | "pct_chg" | "close") => {
    if (sortField === f) {
      setSortDesc(!sortDesc);
    } else {
      setSortField(f);
      setSortDesc(true);
    }
  };

  const handleSelectHit = (h: SignalHit) => {
    onInspectSignal({
      symbol: h.symbol,
      name: h.name,
      anchorDate: h.anchor_date,
      triggerDate: h.trade_date,
      offsetDays: h.offset_days,
      volumeRatio: h.volume_ratio,
      matchedRule: h.matched_rule,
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
          panelMode="screener"
          screenScope={screenScope}
          tradeDates={tradeDates}
          targetDate={targetDate}
          screenStartDate={screenStartDate}
          screenEndDate={screenEndDate}
          running={running}
          saving={saving}
          onSelectPreset={onSelectPreset}
          onSelectStrategy={onSelectStrategy}
          onChangeParams={onChangeParams}
          onChangeUniverse={onChangeUniverse}
          onChangeSymbolsText={onChangeSymbolsText}
          onChangeScreenScope={onChangeScreenScope}
          onChangeTargetDate={onChangeTargetDate}
          onChangeScreenStartDate={onChangeScreenStartDate}
          onChangeScreenEndDate={onChangeScreenEndDate}
          onQuickKline={onQuickKline}
          onRun={onRun}
          onSavePreset={onSavePreset}
          onSaveAsPreset={onSaveAsPreset}
          onDeletePreset={onDeletePreset}
        />
      </div>

      <div className="flex flex-col gap-4 lg:col-span-8 xl:col-span-9">
        {/* KPI & Export Toolbar */}
        <div className="flex flex-wrap items-center justify-between gap-3 rounded-xl border border-slate-800 bg-slate-900/90 px-4 py-3">
          <div className="flex flex-wrap items-center gap-5 text-sm">
            <div>
              <span className="text-xs text-slate-400">扫描区间：</span>
              <span className="font-mono font-semibold text-white">
                {screenResult?.start_date && screenResult?.end_date && screenResult.start_date !== screenResult.end_date
                  ? `${screenResult.start_date} ~ ${screenResult.end_date}`
                  : screenResult?.target_date || targetDate || "-"}
              </span>
            </div>
            <div>
              <span className="text-xs text-slate-400">候选标的：</span>
              <span className="font-semibold text-slate-200">
                {screenResult?.total_candidates ?? 0}
              </span>
            </div>
            <div>
              <span className="text-xs text-slate-400">命中数量：</span>
              <span className="font-bold text-red-400">{screenResult?.hit_count ?? 0}</span>
            </div>
            {screenResult && (
              <span className="text-xs text-slate-500">耗时 {screenResult.elapsed_ms} ms</span>
            )}
          </div>

          <div className="flex flex-wrap items-center gap-2">
            <div className="relative">
              <Search className="absolute left-2.5 top-2 h-3.5 w-3.5 text-slate-500" />
              <input
                type="text"
                placeholder="筛选代码/名称/规则"
                value={search}
                onChange={(e) => setSearch(e.target.value)}
                className="w-44 rounded-lg border border-slate-700 bg-slate-950 py-1.5 pl-8 pr-2.5 text-xs text-white focus:border-sky-500 focus:outline-none"
              />
            </div>
            <button
              type="button"
              disabled={!filteredHits.length}
              onClick={() => api.exportHits("tdx", filteredHits)}
              className="inline-flex items-center gap-1 rounded-lg border border-slate-700 bg-slate-800 px-2.5 py-1.5 text-xs text-slate-200 hover:bg-slate-700 disabled:opacity-40"
            >
              <Download className="h-3.5 w-3.5" /> 通达信(.txt)
            </button>
            <button
              type="button"
              disabled={!filteredHits.length}
              onClick={() => api.exportHits("csv", filteredHits)}
              className="inline-flex items-center gap-1 rounded-lg border border-slate-700 bg-slate-800 px-2.5 py-1.5 text-xs text-slate-200 hover:bg-slate-700 disabled:opacity-40"
            >
              <Download className="h-3.5 w-3.5" /> CSV明细
            </button>
          </div>
        </div>

        {/* Result Table */}
        <div className="overflow-hidden rounded-xl border border-slate-800 bg-slate-900/90">
          {tradeDates.length === 0 ? (
            <div className="flex flex-col items-center justify-center gap-3 py-20 text-center">
              <p className="text-sm text-slate-400">本地仓库暂无行情数据，请先初始化演示数据或同步真实股票。</p>
              <button
                type="button"
                onClick={onJumpDataHub}
                className="rounded-lg bg-sky-600 px-4 py-2 text-xs font-semibold text-white hover:bg-sky-500"
              >
                前往数据管理中心
              </button>
            </div>
          ) : (
            <div className="overflow-x-auto">
              <table className="w-full text-left text-xs">
                <thead className="border-b border-slate-800 bg-slate-950/70 text-slate-400">
                  <tr>
                    <th className="px-4 py-3">触发日期</th>
                    <th className="px-3 py-3">代码 / 名称</th>
                    <th className="px-3 py-3">板块</th>
                    <th
                      className="cursor-pointer px-3 py-3 hover:text-white"
                      onClick={() => toggleSort("close")}
                    >
                      <span className="inline-flex items-center gap-1">
                        收盘价 <ArrowUpDown className="h-3 w-3" />
                      </span>
                    </th>
                    <th
                      className="cursor-pointer px-3 py-3 hover:text-white"
                      onClick={() => toggleSort("pct_chg")}
                    >
                      <span className="inline-flex items-center gap-1">
                        涨跌幅 <ArrowUpDown className="h-3 w-3" />
                      </span>
                    </th>
                    <th className="px-3 py-3">触发分支</th>
                    <th
                      className="cursor-pointer px-3 py-3 hover:text-white"
                      onClick={() => toggleSort("volume_ratio")}
                    >
                      <span className="inline-flex items-center gap-1">
                        放量倍数 <ArrowUpDown className="h-3 w-3" />
                      </span>
                    </th>
                    <th className="px-3 py-3">基准日 T → 触发日量能(手)</th>
                    <th className="px-3 py-3 text-right">看盘</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-slate-800/70">
                  {filteredHits.length === 0 ? (
                    <tr>
                      <td colSpan={9} className="py-16 text-center text-slate-500">
                        {running ? "正在向量化扫描全市场..." : "当前参数与日期下暂无命中标的，可调整倍数或切换日期重试。"}
                      </td>
                    </tr>
                  ) : (
                    filteredHits.map((h) => {
                      const isUp = h.pct_chg > 0;
                      const isDown = h.pct_chg < 0;
                      return (
                        <tr
                          key={`${h.symbol}-${h.trade_date}`}
                          onClick={() => handleSelectHit(h)}
                          className="cursor-pointer transition hover:bg-slate-800/60"
                        >
                          <td className="px-4 py-3 font-mono text-slate-300">{h.trade_date}</td>
                          <td className="px-3 py-3">
                            <div className="flex items-center gap-2">
                              <span className="font-semibold text-white">{h.name}</span>
                              {h.is_st && (
                                <span className="rounded bg-amber-500/20 px-1.5 py-0.5 text-[10px] text-amber-300">
                                  ST
                                </span>
                              )}
                            </div>
                            <div className="font-mono text-[11px] text-slate-400">{h.symbol}</div>
                          </td>
                          <td className="px-3 py-3">
                            <span className="rounded bg-slate-800 px-2 py-0.5 text-[11px] text-slate-300">
                              {BOARD_LABELS[h.board] || h.board}
                            </span>
                          </td>
                          <td className="px-3 py-3 font-mono font-medium text-slate-100">
                            {h.close.toFixed(2)}
                          </td>
                          <td
                            className={`px-3 py-3 font-mono font-semibold ${
                              isUp ? "text-red-400" : isDown ? "text-emerald-400" : "text-slate-300"
                            }`}
                          >
                            {h.pct_chg > 0 ? "+" : ""}
                            {h.pct_chg.toFixed(2)}%
                          </td>
                          <td className="px-3 py-3">
                            <span className="rounded-md bg-red-500/15 px-2 py-0.5 font-medium text-red-300">
                              {h.matched_rule}
                            </span>
                          </td>
                          <td className="px-3 py-3 font-mono font-bold text-amber-300">
                            {h.volume_ratio > 0 ? `${h.volume_ratio.toFixed(2)}x` : "-"}
                          </td>
                          <td className="px-3 py-3 text-slate-300">
                            <div className="font-mono text-[11px]">
                              {h.volume_ratio > 0
                                ? `T=${h.anchor_date} (${Math.round(h.anchor_volume).toLocaleString()})`
                                : h.trade_date}
                            </div>
                            <div className="font-mono text-[11px] text-slate-400">
                              {h.volume_ratio > 0
                                ? `触发=${Math.round(h.trigger_volume).toLocaleString()}`
                                : "非量能共振信号"}
                            </div>
                          </td>
                          <td className="px-3 py-3 text-right">
                            <button
                              type="button"
                              onClick={(e) => {
                                e.stopPropagation();
                                handleSelectHit(h);
                              }}
                              className="inline-flex items-center gap-1 rounded bg-slate-800 px-2 py-1 text-[11px] text-sky-400 hover:bg-sky-600 hover:text-white"
                            >
                              <CandlestickChart className="h-3.5 w-3.5" /> K线
                            </button>
                          </td>
                        </tr>
                      );
                    })
                  )}
                </tbody>
              </table>
            </div>
          )}
        </div>
      </div>
    </div>
  );
};
