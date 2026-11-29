import React, { useEffect, useState } from "react";
import { Activity, BarChart3, Database, Filter } from "lucide-react";
import { api } from "./api/client";
import type {
  ScreenResponse,
  StorageSummary,
  StrategyMeta,
  StrategyPreset,
  UniverseConfig,
} from "./types";
import { ScreenerPage } from "./pages/ScreenerPage";
import { EvaluatorPage } from "./pages/EvaluatorPage";
import { DataHubPage } from "./pages/DataHubPage";
import { StockKlineModal, type SelectedSignalFocus } from "./components/StockKlineModal";

type TabKey = "screener" | "evaluator" | "data";

const DEFAULT_UNIVERSE: UniverseConfig = {
  exclude_suspended: true,
  exclude_st: false,
  min_listed_days: 0,
  boards: ["sh_main", "sz_main", "chinext", "star", "bse"],
};

export const App: React.FC = () => {
  const [tab, setTab] = useState<TabKey>("screener");
  const [strategies, setStrategies] = useState<StrategyMeta[]>([]);
  const [presets, setPresets] = useState<StrategyPreset[]>([]);
  const [selectedPresetName, setSelectedPresetName] = useState("volume_surge");
  const [selectedStrategyId, setSelectedStrategyId] = useState("volume_surge");
  const [params, setParams] = useState<Record<string, any>>({});
  const [universe, setUniverse] = useState<UniverseConfig>(DEFAULT_UNIVERSE);
  const [yamlText, setYamlText] = useState("");
  const [mode, setMode] = useState<"form" | "yaml">("form");

  const [tradeDates, setTradeDates] = useState<string[]>([]);
  const [targetDate, setTargetDate] = useState("");
  const [summary, setSummary] = useState<StorageSummary | null>(null);
  const [screenResult, setScreenResult] = useState<ScreenResponse | null>(null);
  const [runningScreen, setRunningScreen] = useState(false);
  const [savingPreset, setSavingPreset] = useState(false);
  const [toast, setToast] = useState<string | null>(null);
  const [activeSignal, setActiveSignal] = useState<SelectedSignalFocus | null>(null);

  const showToast = (msg: string) => {
    setToast(msg);
    setTimeout(() => setToast(null), 3200);
  };

  const refreshMarketMeta = async () => {
    try {
      const [sum, td] = await Promise.all([api.getStorageSummary(), api.getTradeDates()]);
      setSummary(sum);
      setTradeDates(td.dates);
      if (!targetDate && td.latest) {
        setTargetDate(td.latest);
      }
    } catch {
      // ignore initial empty state
    }
  };

  useEffect(() => {
    Promise.all([api.getStrategies(), api.getStorageSummary(), api.getTradeDates()])
      .then(([stData, sum, td]) => {
        setStrategies(stData.strategies);
        setPresets(stData.presets);
        setSummary(sum);
        setTradeDates(td.dates);
        const latest = td.latest || "";
        setTargetDate(latest);

        const defaultPreset =
          stData.presets.find((p) => p.preset_name === "volume_surge") || stData.presets[0];
        if (defaultPreset) {
          setSelectedPresetName(defaultPreset.preset_name);
          setSelectedStrategyId(defaultPreset.strategy_id);
          setParams(defaultPreset.params);
          setUniverse(defaultPreset.universe);
          setYamlText(defaultPreset.yaml_text);

          if (latest) {
            api
              .runScreen({
                strategy_id: defaultPreset.strategy_id,
                params: defaultPreset.params,
                universe: defaultPreset.universe,
                target_date: latest,
              })
              .then(setScreenResult)
              .catch(() => {});
          }
        }
      })
      .catch((err) => showToast(`初始化失败: ${err.message}`));
  }, []);

  const handleSelectPreset = (name: string) => {
    const p = presets.find((x) => x.preset_name === name);
    if (!p) return;
    setSelectedPresetName(p.preset_name);
    setSelectedStrategyId(p.strategy_id);
    setParams(p.params);
    setUniverse(p.universe);
    setYamlText(p.yaml_text);
  };

  const handleSelectStrategy = (id: string) => {
    const s = strategies.find((x) => x.strategy_id === id);
    if (!s) return;
    setSelectedStrategyId(id);
    setParams(s.default_params);
  };

  const handleRunScreen = async () => {
    setRunningScreen(true);
    try {
      const res = await api.runScreen({
        strategy_id: selectedStrategyId,
        params,
        universe,
        target_date: targetDate || null,
        yaml_override: mode === "yaml" ? yamlText : null,
      });
      setScreenResult(res);
    } catch (err) {
      showToast(`选股失败: ${err instanceof Error ? err.message : String(err)}`);
    } finally {
      setRunningScreen(false);
    }
  };

  const handleSavePreset = async () => {
    setSavingPreset(true);
    try {
      const saved = await api.savePreset(
        selectedPresetName,
        mode === "yaml"
          ? { yaml_text: yamlText }
          : { strategy_id: selectedStrategyId, universe, params }
      );
      setPresets((prev) =>
        prev.map((p) => (p.preset_name === saved.preset_name ? saved : p))
      );
      setParams(saved.params);
      setUniverse(saved.universe);
      setYamlText(saved.yaml_text);
      showToast(`已保存预设 ${saved.preset_name}.yaml`);
    } catch (err) {
      showToast(`保存失败: ${err instanceof Error ? err.message : String(err)}`);
    } finally {
      setSavingPreset(false);
    }
  };

  const currentStrategyName =
    strategies.find((s) => s.strategy_id === selectedStrategyId)?.display_name || selectedStrategyId;

  return (
    <div className="min-h-screen bg-slate-950 text-slate-100">
      <header className="sticky top-0 z-30 border-b border-slate-800 bg-slate-950/90 backdrop-blur">
        <div className="mx-auto flex max-w-[1440px] flex-wrap items-center justify-between gap-4 px-5 py-3">
          <div className="flex items-center gap-3">
            <div className="flex h-8 w-8 items-center justify-center rounded-lg bg-sky-600 text-white">
              <Activity className="h-5 w-5" />
            </div>
            <div>
              <div className="text-sm font-bold tracking-wide text-white">quant4me</div>
              <div className="text-[11px] text-slate-400">A股盘后选股与策略监控框架</div>
            </div>
          </div>

          <nav className="flex items-center gap-1 rounded-xl border border-slate-800 bg-slate-900 p-1 text-xs">
            <button
              type="button"
              onClick={() => setTab("screener")}
              className={`inline-flex items-center gap-1.5 rounded-lg px-3.5 py-1.5 font-medium transition ${
                tab === "screener" ? "bg-sky-600 text-white" : "text-slate-400 hover:text-white"
              }`}
            >
              <Filter className="h-3.5 w-3.5" /> 选股工作台
            </button>
            <button
              type="button"
              onClick={() => setTab("evaluator")}
              className={`inline-flex items-center gap-1.5 rounded-lg px-3.5 py-1.5 font-medium transition ${
                tab === "evaluator" ? "bg-sky-600 text-white" : "text-slate-400 hover:text-white"
              }`}
            >
              <BarChart3 className="h-3.5 w-3.5" /> 历史信号统计
            </button>
            <button
              type="button"
              onClick={() => setTab("data")}
              className={`inline-flex items-center gap-1.5 rounded-lg px-3.5 py-1.5 font-medium transition ${
                tab === "data" ? "bg-sky-600 text-white" : "text-slate-400 hover:text-white"
              }`}
            >
              <Database className="h-3.5 w-3.5" /> 数据管理中心
            </button>
          </nav>

          <div className="hidden items-center gap-3 text-xs text-slate-400 md:flex">
            <span>
              本地库: <b className="text-slate-200">{summary?.synced_stocks ?? 0}</b> 只标的
            </span>
            <span>
              最新交易日: <b className="font-mono text-sky-400">{summary?.max_date || "-"}</b>
            </span>
          </div>
        </div>
      </header>

      {toast && (
        <div className="fixed bottom-5 right-5 z-50 rounded-lg border border-sky-700 bg-slate-900 px-4 py-2.5 text-xs font-medium text-sky-200 shadow-xl">
          {toast}
        </div>
      )}

      <main className="mx-auto max-w-[1440px] px-5 py-5">
        {tab === "screener" && (
          <ScreenerPage
            strategies={strategies}
            presets={presets}
            selectedStrategyId={selectedStrategyId}
            selectedPresetName={selectedPresetName}
            params={params}
            universe={universe}
            yamlText={yamlText}
            mode={mode}
            tradeDates={tradeDates}
            targetDate={targetDate}
            screenResult={screenResult}
            running={runningScreen}
            saving={savingPreset}
            onSelectPreset={handleSelectPreset}
            onSelectStrategy={handleSelectStrategy}
            onChangeParams={setParams}
            onChangeUniverse={setUniverse}
            onChangeYaml={setYamlText}
            onChangeMode={setMode}
            onChangeTargetDate={setTargetDate}
            onRun={handleRunScreen}
            onSavePreset={handleSavePreset}
            onInspectSignal={setActiveSignal}
            onJumpDataHub={() => setTab("data")}
          />
        )}

        {tab === "evaluator" && (
          <EvaluatorPage
            strategyId={selectedStrategyId}
            strategyName={currentStrategyName}
            params={params}
            universe={universe}
            onInspectSignal={setActiveSignal}
          />
        )}

        {tab === "data" && (
          <DataHubPage summary={summary} onDataUpdated={refreshMarketMeta} />
        )}
      </main>

      <StockKlineModal signal={activeSignal} onClose={() => setActiveSignal(null)} />
    </div>
  );
};
export default App;
