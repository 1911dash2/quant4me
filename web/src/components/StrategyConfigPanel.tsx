import React, { useState } from "react";
import { Play, Save, Plus, Trash2, CopyPlus } from "lucide-react";
import {
  BOARD_LABELS,
  PERIOD_LABELS,
  type KlinePeriod,
  type StrategyMeta,
  type StrategyPreset,
  type UniverseConfig,
  type VolumeSurgeRule,
} from "../types";

interface Props {
  strategies: StrategyMeta[];
  presets: StrategyPreset[];
  selectedStrategyId: string;
  selectedPresetName: string;
  params: Record<string, any>;
  universe: UniverseConfig;
  symbolsText?: string;
  panelMode?: "screener" | "evaluator";
  screenScope?: "single" | "range";
  tradeDates?: string[];
  targetDate?: string;
  screenStartDate?: string;
  screenEndDate?: string;
  evalStartDate?: string;
  evalEndDate?: string;
  running: boolean;
  saving: boolean;
  onSelectPreset: (presetName: string) => void;
  onSelectStrategy: (strategyId: string) => void;
  onChangeParams: (next: Record<string, any>) => void;
  onChangeUniverse: (next: UniverseConfig) => void;
  onChangeSymbolsText?: (text: string) => void;
  onChangeScreenScope?: (scope: "single" | "range") => void;
  onChangeTargetDate?: (d: string) => void;
  onChangeScreenStartDate?: (d: string) => void;
  onChangeScreenEndDate?: (d: string) => void;
  onChangeEvalStartDate?: (d: string) => void;
  onChangeEvalEndDate?: (d: string) => void;
  onQuickKline?: () => void;
  onRun: () => void;
  onSavePreset: () => void;
  onSaveAsPreset?: (displayName: string) => void;
  onDeletePreset?: () => void;
}

const ALL_BOARD_KEYS = ["sh_main", "sz_main", "chinext", "star", "bse"];
const ALL_PERIOD_KEYS: KlinePeriod[] = ["day", "week", "month", "quarter", "year"];

export const StrategyConfigPanel: React.FC<Props> = ({
  strategies,
  presets,
  selectedStrategyId,
  selectedPresetName,
  params,
  universe,
  symbolsText = "",
  panelMode = "screener",
  screenScope = "single",
  tradeDates = [],
  targetDate = "",
  screenStartDate = "",
  screenEndDate = "",
  evalStartDate = "",
  evalEndDate = "",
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
  onChangeEvalStartDate,
  onChangeEvalEndDate,
  onQuickKline,
  onRun,
  onSavePreset,
  onSaveAsPreset,
  onDeletePreset,
}) => {
  const [showAnchorOpts, setShowAnchorOpts] = useState(Boolean(params.anchor_enabled));
  const currentMeta = strategies.find((s) => s.strategy_id === selectedStrategyId);
  const currentPreset = presets.find((p) => p.preset_name === selectedPresetName);
  const isBuiltinPreset = !currentPreset || currentPreset.is_builtin !== false;

  const toggleBoard = (b: string) => {
    const exists = universe.boards.includes(b);
    const nextBoards = exists
      ? universe.boards.filter((x) => x !== b)
      : [...universe.boards, b];
    onChangeUniverse({ ...universe, boards: nextBoards });
  };

  const renderVolumeSurgeForm = () => {
    const rules: VolumeSurgeRule[] = Array.isArray(params.rules) ? params.rules : [];

    const updateRule = (idx: number, patch: Partial<VolumeSurgeRule>) => {
      const next = rules.map((r, i) => (i === idx ? { ...r, ...patch } : r));
      onChangeParams({ ...params, rules: next });
    };

    const addRule = () => {
      const maxOffset = rules.reduce((m, r) => Math.max(m, r.offset), 0);
      onChangeParams({
        ...params,
        rules: [...rules, { offset: Math.min(20, maxOffset + 1), min_ratio: 2.0, max_ratio: null, enabled: true }],
      });
    };

    const removeRule = (idx: number) => {
      onChangeParams({ ...params, rules: rules.filter((_, i) => i !== idx) });
    };

    return (
      <div className="space-y-4">
        <div className="grid grid-cols-2 gap-2.5">
          <div>
            <label className="mb-1 block text-xs text-slate-400">量能对比口径</label>
            <select
              value={params.metric || "volume"}
              onChange={(e) => onChangeParams({ ...params, metric: e.target.value })}
              className="w-full rounded-lg border border-slate-700 bg-slate-950 px-2.5 py-1.5 text-xs text-slate-100"
            >
              <option value="volume">原始成交手数 (默认)</option>
              <option value="amount">成交额 (元)</option>
              <option value="turnover">换手率 (%)</option>
            </select>
          </div>
          <div>
            <label className="mb-1 block text-xs text-slate-400">多规则逻辑</label>
            <select
              value={params.combine_mode || "or"}
              onChange={(e) => onChangeParams({ ...params, combine_mode: e.target.value })}
              className="w-full rounded-lg border border-slate-700 bg-slate-950 px-2.5 py-1.5 text-xs text-slate-100"
            >
              <option value="or">OR (满足任一)</option>
              <option value="and">AND (全部满足)</option>
            </select>
          </div>
        </div>

        <div>
          <div className="mb-1.5 flex items-center justify-between">
            <span className="text-xs font-medium text-slate-300">观察窗口倍量规则 (T+k)</span>
            <button
              type="button"
              onClick={addRule}
              className="inline-flex items-center gap-1 rounded bg-slate-800 px-2 py-0.5 text-xs text-sky-400 hover:bg-slate-700"
            >
              <Plus className="h-3 w-3" /> 添加窗口
            </button>
          </div>
          <div className="space-y-2">
            {rules.map((r, idx) => (
              <div
                key={idx}
                className="flex items-center gap-2 rounded-lg border border-slate-800 bg-slate-950/80 p-2"
              >
                <input
                  type="checkbox"
                  checked={r.enabled}
                  onChange={(e) => updateRule(idx, { enabled: e.target.checked })}
                  className="h-3.5 w-3.5 accent-sky-500"
                />
                <span className="text-xs text-slate-400">T+</span>
                <input
                  type="number"
                  min={1}
                  max={20}
                  value={r.offset}
                  onChange={(e) => updateRule(idx, { offset: Number(e.target.value) || 1 })}
                  className="w-12 rounded border border-slate-700 bg-slate-900 px-1.5 py-1 text-center text-xs text-white"
                />
                <span className="text-xs text-slate-400">放量 ≥</span>
                <input
                  type="number"
                  step={0.1}
                  min={0.1}
                  value={r.min_ratio}
                  onChange={(e) => updateRule(idx, { min_ratio: Number(e.target.value) || 1.0 })}
                  className="w-16 rounded border border-slate-700 bg-slate-900 px-1.5 py-1 text-center text-xs text-white"
                />
                <span className="text-xs text-slate-400">倍</span>
                {rules.length > 1 && (
                  <button
                    type="button"
                    onClick={() => removeRule(idx)}
                    className="ml-auto text-slate-500 hover:text-red-400"
                  >
                    <Trash2 className="h-3.5 w-3.5" />
                  </button>
                )}
              </div>
            ))}
          </div>
        </div>

        <div className="rounded-lg border border-slate-800 bg-slate-950/50 p-2.5">
          <label className="flex cursor-pointer items-center justify-between text-xs font-medium text-slate-300">
            <span>基准日 T 形态约束 (可选)</span>
            <input
              type="checkbox"
              checked={Boolean(params.anchor_enabled)}
              onChange={(e) => {
                setShowAnchorOpts(e.target.checked);
                onChangeParams({ ...params, anchor_enabled: e.target.checked });
              }}
              className="h-3.5 w-3.5 accent-sky-500"
            />
          </label>
          {(showAnchorOpts || params.anchor_enabled) && (
            <div className="mt-2.5 grid grid-cols-2 gap-2 text-xs">
              <div>
                <label className="mb-1 block text-slate-400">T日最大量比(vs5日均量)</label>
                <input
                  type="number"
                  step={0.1}
                  placeholder="如 0.7 (缩量)"
                  value={params.anchor_max_vol_to_ma5 ?? ""}
                  onChange={(e) =>
                    onChangeParams({
                      ...params,
                      anchor_max_vol_to_ma5: e.target.value === "" ? null : Number(e.target.value),
                    })
                  }
                  className="w-full rounded border border-slate-700 bg-slate-900 px-2 py-1 text-white"
                />
              </div>
              <div>
                <label className="mb-1 block text-slate-400">T日最小涨幅(%)</label>
                <input
                  type="number"
                  step={0.5}
                  placeholder="不限"
                  value={params.anchor_min_pct_chg ?? ""}
                  onChange={(e) =>
                    onChangeParams({
                      ...params,
                      anchor_min_pct_chg: e.target.value === "" ? null : Number(e.target.value),
                    })
                  }
                  className="w-full rounded border border-slate-700 bg-slate-900 px-2 py-1 text-white"
                />
              </div>
            </div>
          )}
        </div>

        <div>
          <label className="mb-1 block text-xs text-slate-400">触发日最小涨跌幅 (%) — 可选</label>
          <input
            type="number"
            step={0.5}
            placeholder="留空表示不限制涨跌（只看放量）"
            value={params.trigger_min_pct_chg ?? ""}
            onChange={(e) =>
              onChangeParams({
                ...params,
                trigger_min_pct_chg: e.target.value === "" ? null : Number(e.target.value),
              })
            }
            className="w-full rounded-lg border border-slate-700 bg-slate-950 px-2.5 py-1.5 text-xs text-white"
          />
        </div>
      </div>
    );
  };

  const renderGenericSchemaForm = () => {
    const props = currentMeta?.param_schema?.properties || {};
    return (
      <div className="space-y-3">
        {Object.entries(props).map(([key, schema]: [string, any]) => {
          const val = params[key];
          const label = schema.description || key;
          if (schema.type === "boolean") {
            return (
              <label key={key} className="flex items-center justify-between text-xs text-slate-300">
                <span>{label}</span>
                <input
                  type="checkbox"
                  checked={Boolean(val)}
                  onChange={(e) => onChangeParams({ ...params, [key]: e.target.checked })}
                  className="h-3.5 w-3.5 accent-sky-500"
                />
              </label>
            );
          }
          if (Array.isArray(schema.enum)) {
            return (
              <div key={key}>
                <label className="mb-1 block text-xs text-slate-400">{label}</label>
                <select
                  value={val ?? schema.default ?? ""}
                  onChange={(e) => onChangeParams({ ...params, [key]: e.target.value })}
                  className="w-full rounded-lg border border-slate-700 bg-slate-950 px-2.5 py-1.5 text-xs text-white"
                >
                  {schema.enum.map((opt: string) => (
                    <option key={opt} value={opt}>
                      {opt}
                    </option>
                  ))}
                </select>
              </div>
            );
          }
          return (
            <div key={key}>
              <label className="mb-1 block text-xs text-slate-400">{label}</label>
              <input
                type="number"
                step="0.05"
                value={val ?? ""}
                onChange={(e) =>
                  onChangeParams({
                    ...params,
                    [key]: e.target.value === "" ? null : Number(e.target.value),
                  })
                }
                className="w-full rounded-lg border border-slate-700 bg-slate-950 px-2.5 py-1.5 text-xs text-white"
              />
            </div>
          );
        })}
      </div>
    );
  };

  return (
    <aside className="flex flex-col gap-4 rounded-xl border border-slate-800 bg-slate-900/90 p-4">
      <div className="space-y-2">
        <label className="block text-xs font-semibold uppercase tracking-wider text-slate-400">
          策略与预设模板
        </label>
        <select
          value={selectedPresetName}
          onChange={(e) => onSelectPreset(e.target.value)}
          className="w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 text-sm font-medium text-white"
        >
          {presets.map((p) => (
            <option key={p.preset_name} value={p.preset_name}>
              {p.name}
            </option>
          ))}
        </select>

        <div className="flex gap-1.5">
          <button
            type="button"
            disabled={saving}
            onClick={onSavePreset}
            title="保存参数到当前预设"
            className="inline-flex flex-1 items-center justify-center gap-1 rounded-lg border border-slate-700 bg-slate-800 px-2.5 py-1.5 text-xs font-medium text-slate-200 hover:bg-slate-700 disabled:opacity-50"
          >
            <Save className="h-3.5 w-3.5" /> 保存
          </button>
          {onSaveAsPreset && (
            <button
              type="button"
              disabled={saving}
              onClick={() => {
                const name = window.prompt("请输入新预设名称（如：双创倍量）", "")?.trim();
                if (name) onSaveAsPreset(name);
              }}
              title="另存为新预设"
              className="inline-flex flex-1 items-center justify-center gap-1 rounded-lg border border-slate-700 bg-slate-800 px-2.5 py-1.5 text-xs font-medium text-slate-200 hover:bg-slate-700 disabled:opacity-50"
            >
              <CopyPlus className="h-3.5 w-3.5" /> 另存
            </button>
          )}
          {onDeletePreset && !isBuiltinPreset && (
            <button
              type="button"
              disabled={saving}
              onClick={onDeletePreset}
              title="删除自定义预设"
              className="inline-flex items-center justify-center gap-1 rounded-lg border border-red-900/60 bg-red-950/40 px-2.5 py-1.5 text-xs font-medium text-red-300 hover:bg-red-900/50 disabled:opacity-50"
            >
              <Trash2 className="h-3.5 w-3.5" /> 删除
            </button>
          )}
        </div>

        <div className="flex items-center gap-2 text-xs text-slate-400">
          <span>底层引擎:</span>
          <select
            value={selectedStrategyId}
            onChange={(e) => onSelectStrategy(e.target.value)}
            className="flex-1 rounded border border-slate-800 bg-slate-950 px-2 py-1 text-xs text-slate-300"
          >
            {strategies.map((s) => (
              <option key={s.strategy_id} value={s.strategy_id}>
                {s.display_name}
              </option>
            ))}
          </select>
        </div>
        {currentMeta && (
          <p className="text-xs leading-relaxed text-slate-400">{currentMeta.description}</p>
        )}
      </div>

      {selectedStrategyId === "volume_surge" ? renderVolumeSurgeForm() : renderGenericSchemaForm()}

      {/* Universe Filter */}
      <div className="space-y-2.5 border-t border-slate-800 pt-3">
        <div className="space-y-1.5 pb-1">
          <div className="text-xs font-semibold text-slate-300">K线周期 (选股/回测/看盘同步)</div>
          <div className="flex rounded-lg border border-slate-800 bg-slate-950 p-1 text-xs">
            {ALL_PERIOD_KEYS.map((p) => {
              const cur = (universe.period || "day") === p;
              return (
                <button
                  key={p}
                  type="button"
                  onClick={() => onChangeUniverse({ ...universe, period: p })}
                  className={`flex-1 rounded-md py-1 font-medium transition ${
                    cur ? "bg-sky-600 text-white" : "text-slate-400 hover:text-white"
                  }`}
                >
                  {PERIOD_LABELS[p]}
                </button>
              );
            })}
          </div>
        </div>
        <div className="text-xs font-semibold text-slate-300">股票池范围 (默认全A仅除停牌)</div>
        <div className="flex flex-wrap gap-1.5">
          {ALL_BOARD_KEYS.map((b) => {
            const active = universe.boards.includes(b);
            return (
              <button
                key={b}
                type="button"
                onClick={() => toggleBoard(b)}
                className={`rounded-md border px-2 py-1 text-xs transition ${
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
        <div className="flex flex-wrap gap-x-4 gap-y-2 text-xs text-slate-300">
          <label className="flex items-center gap-1.5">
            <input
              type="checkbox"
              checked={universe.exclude_suspended}
              onChange={(e) =>
                onChangeUniverse({ ...universe, exclude_suspended: e.target.checked })
              }
              className="accent-sky-500"
            />
            剔除停牌
          </label>
          <label className="flex items-center gap-1.5">
            <input
              type="checkbox"
              checked={universe.exclude_st}
              onChange={(e) =>
                onChangeUniverse({ ...universe, exclude_st: e.target.checked })
              }
              className="accent-sky-500"
            />
            剔除 ST
          </label>
        </div>
        <div className="flex items-center gap-2 text-xs">
          <span className="text-slate-400">最少上市天数:</span>
          <input
            type="number"
            min={0}
            value={universe.min_listed_days}
            onChange={(e) =>
              onChangeUniverse({ ...universe, min_listed_days: Number(e.target.value) || 0 })
            }
            className="w-20 rounded border border-slate-700 bg-slate-950 px-2 py-1 text-white"
          />
          <span className="text-slate-500">(0=含新股)</span>
        </div>

        {onChangeSymbolsText && (
          <div className="pt-1">
            <label className="mb-1 block text-xs text-slate-400">
              限定标的代码（逗号分隔，留空扫全池）
            </label>
            <div className="flex gap-1.5">
              <input
                type="text"
                placeholder="如 600519,000001"
                value={symbolsText}
                onChange={(e) => onChangeSymbolsText(e.target.value)}
                className="flex-1 rounded border border-slate-700 bg-slate-950 px-2 py-1 font-mono text-xs text-white"
              />
              {onQuickKline && (
                <button
                  type="button"
                  onClick={onQuickKline}
                  className="rounded border border-slate-700 bg-slate-800 px-2.5 py-1 text-xs font-medium text-sky-400 hover:bg-slate-700"
                >
                  看K线
                </button>
              )}
            </div>
          </div>
        )}
      </div>

      {/* Mode-specific Date & Run Action */}
      {panelMode === "screener" ? (
        <div className="space-y-2.5 border-t border-slate-800 pt-3">
          {onChangeScreenScope && (
            <div className="flex rounded-lg border border-slate-800 bg-slate-950 p-1 text-xs">
              <button
                type="button"
                onClick={() => onChangeScreenScope("single")}
                className={`flex-1 rounded-md py-1 font-medium transition ${
                  screenScope === "single" ? "bg-sky-600 text-white" : "text-slate-400 hover:text-white"
                }`}
              >
                单日截面
              </button>
              <button
                type="button"
                onClick={() => onChangeScreenScope("range")}
                className={`flex-1 rounded-md py-1 font-medium transition ${
                  screenScope === "range" ? "bg-sky-600 text-white" : "text-slate-400 hover:text-white"
                }`}
              >
                区间异动扫描
              </button>
            </div>
          )}

          {screenScope === "single" ? (
            <div>
              <label className="mb-1 block text-xs text-slate-400">选股基准收盘日</label>
              <select
                value={targetDate}
                onChange={(e) => onChangeTargetDate?.(e.target.value)}
                className="w-full rounded-lg border border-slate-700 bg-slate-950 px-2.5 py-1.5 text-xs text-white"
              >
                {tradeDates.length === 0 && <option value="">暂无本地交易日数据</option>}
                {tradeDates.map((d) => (
                  <option key={d} value={d}>
                    {d}
                  </option>
                ))}
              </select>
            </div>
          ) : (
            <div className="grid grid-cols-2 gap-2">
              <div>
                <label className="mb-1 block text-xs text-slate-400">扫描起始日</label>
                <input
                  type="date"
                  value={screenStartDate}
                  onChange={(e) => onChangeScreenStartDate?.(e.target.value)}
                  className="w-full rounded-lg border border-slate-700 bg-slate-950 px-2 py-1.5 text-xs text-white"
                />
              </div>
              <div>
                <label className="mb-1 block text-xs text-slate-400">扫描截止日</label>
                <input
                  type="date"
                  value={screenEndDate}
                  onChange={(e) => onChangeScreenEndDate?.(e.target.value)}
                  className="w-full rounded-lg border border-slate-700 bg-slate-950 px-2 py-1.5 text-xs text-white"
                />
              </div>
            </div>
          )}

          <button
            type="button"
            disabled={running}
            onClick={onRun}
            className="flex w-full items-center justify-center gap-1.5 rounded-lg bg-sky-600 px-3 py-2 text-sm font-semibold text-white transition hover:bg-sky-500 disabled:opacity-50"
          >
            <Play className="h-4 w-4" /> {running ? "扫描中..." : "立即执行选股"}
          </button>
        </div>
      ) : (
        <div className="space-y-2.5 border-t border-slate-800 pt-3">
          <div className="flex flex-wrap gap-1.5">
            {[
              { label: "近半年", days: 182 },
              { label: "近1年", days: 365 },
              { label: "近3年", days: 1095 },
              { label: "全历史", days: 0 },
            ].map((q) => (
              <button
                key={q.label}
                type="button"
                onClick={() => {
                  if (!q.days) {
                    onChangeEvalStartDate?.("");
                    onChangeEvalEndDate?.("");
                  } else {
                    const endStr = tradeDates[0] || new Date().toISOString().slice(0, 10);
                    const d = new Date(endStr);
                    d.setDate(d.getDate() - q.days);
                    onChangeEvalStartDate?.(d.toISOString().slice(0, 10));
                    onChangeEvalEndDate?.(endStr);
                  }
                }}
                className="rounded border border-slate-700 bg-slate-800 px-2 py-1 text-[11px] text-slate-300 hover:bg-slate-700"
              >
                {q.label}
              </button>
            ))}
          </div>
          <div className="grid grid-cols-2 gap-2">
            <div>
              <label className="mb-1 block text-xs text-slate-400">回测起始日</label>
              <input
                type="date"
                value={evalStartDate}
                onChange={(e) => onChangeEvalStartDate?.(e.target.value)}
                className="w-full rounded-lg border border-slate-700 bg-slate-950 px-2 py-1.5 text-xs text-white"
              />
            </div>
            <div>
              <label className="mb-1 block text-xs text-slate-400">回测截止日</label>
              <input
                type="date"
                value={evalEndDate}
                onChange={(e) => onChangeEvalEndDate?.(e.target.value)}
                className="w-full rounded-lg border border-slate-700 bg-slate-950 px-2 py-1.5 text-xs text-white"
              />
            </div>
          </div>

          <button
            type="button"
            disabled={running}
            onClick={onRun}
            className="flex w-full items-center justify-center gap-1.5 rounded-lg bg-sky-600 px-3 py-2 text-sm font-semibold text-white transition hover:bg-sky-500 disabled:opacity-50"
          >
            <Play className="h-4 w-4" /> {running ? "计算中..." : "立即运行回测"}
          </button>
        </div>
      )}
    </aside>
  );
};
