import React, { useEffect, useState } from "react";
import { Activity, AlertTriangle, BarChart3, Database, Filter, FlaskConical, Sparkles } from "lucide-react";
import { api } from "./api/client";
import type {
  ScreenResponse,
  StorageQuality,
  StorageSummary,
  StrategyMeta,
  StrategyPreset,
  UniverseConfig,
} from "./types";
import { ScreenerPage } from "./pages/ScreenerPage";
import { EvaluatorPage } from "./pages/EvaluatorPage";
import { CommoditiesPage } from "./pages/CommoditiesPage";
import { DataHubPage } from "./pages/DataHubPage";
import { StrategyLabPage } from "./pages/StrategyLabPage";
import { StockKlineModal, type SelectedSignalFocus } from "./components/StockKlineModal";

type TabKey = "screener" | "evaluator" | "lab" | "commodities" | "data";

const DEFAULT_UNIVERSE: UniverseConfig = {
  exclude_suspended: true,
  exclude_st: false,
  min_listed_days: 0,
  boards: ["sh_main", "sz_main", "chinext", "star", "bse"],
  period: "day",
};

export const App: React.FC = () => {
  const [tab, setTab] = useState<TabKey>("screener");
  const [strategies, setStrategies] = useState<StrategyMeta[]>([]);
  const [presets, setPresets] = useState<StrategyPreset[]>([]);
  const [selectedPresetName, setSelectedPresetName] = useState("volume_surge");
  const [selectedStrategyId, setSelectedStrategyId] = useState("volume_surge");
  const [params, setParams] = useState<Record<string, any>>({});
  const [universe, setUniverse] = useState<UniverseConfig>(DEFAULT_UNIVERSE);
  const [symbolsText, setSymbolsText] = useState("");
  const [screenScope, setScreenScope] = useState<"single" | "range">("single");

  const [tradeDates, setTradeDates] = useState<string[]>([]);
  const [targetDate, setTargetDate] = useState("");
  const [screenStartDate, setScreenStartDate] = useState("");
  const [screenEndDate, setScreenEndDate] = useState("");
  const [summary, setSummary] = useState<StorageSummary | null>(null);
  const [quality, setQuality] = useState<StorageQuality | null>(null);
  const [startingRepair, setStartingRepair] = useState(false);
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
      const [sum, td, q] = await Promise.all([
        api.getStorageSummary(),
        api.getTradeDates(),
        api.getStorageQuality(),
      ]);
      setSummary(sum);
      setTradeDates(td.dates);
      setQuality(q);
      if (!targetDate && td.latest) {
        setTargetDate(td.latest);
      }
    } catch {
      // ignore initial empty state
    }
  };

  const refreshStrategyCatalog = async () => {
    try {
      const stData = await api.getStrategies();
      setStrategies(stData.strategies);
      setPresets(stData.presets);
    } catch {
      // ignore
    }
  };

  useEffect(() => {
    Promise.all([
      api.getStrategies(),
      api.getStorageSummary(),
      api.getTradeDates(),
      api.getStorageQuality().catch(() => null),
    ])
      .then(([stData, sum, td, q]) => {
        setStrategies(stData.strategies);
        setPresets(stData.presets);
        setSummary(sum);
        setTradeDates(td.dates);
        if (q) setQuality(q);
        const latest = td.latest || "";
        setTargetDate(latest);

        const defaultPreset =
          stData.presets.find((p) => p.preset_name === "volume_surge") || stData.presets[0];
        if (defaultPreset) {
          setSelectedPresetName(defaultPreset.preset_name);
          setSelectedStrategyId(defaultPreset.strategy_id);
          setParams(defaultPreset.params);
          setUniverse(defaultPreset.universe);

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
      const syms = symbolsText
        .split(/[\s,，]+/)
        .map((s) => s.trim())
        .filter(Boolean);
      const isRange = screenScope === "range";
      const res = await api.runScreen({
        strategy_id: selectedStrategyId,
        params,
        universe,
        period: universe.period || "day",
        target_date: isRange ? null : targetDate || null,
        start_date: isRange ? screenStartDate || null : null,
        end_date: isRange ? screenEndDate || null : null,
        symbols: syms,
      });
      setScreenResult(res);
    } catch (err) {
      showToast(`选股失败: ${err instanceof Error ? err.message : String(err)}`);
    } finally {
      setRunningScreen(false);
    }
  };

  const handleQuickKline = () => {
    const firstSym = symbolsText
      .split(/[\s,，]+/)
      .map((s) => s.trim())
      .find(Boolean);
    if (!firstSym) {
      showToast("请先输入标的代码（如 600519）");
      return;
    }
    setActiveSignal({
      symbol: firstSym,
      name: firstSym,
      anchorDate: "",
      triggerDate: "",
      offsetDays: 0,
      volumeRatio: 0,
      matchedRule: "区间全量异动",
    });
  };

  const handleSavePreset = async () => {
    setSavingPreset(true);
    try {
      const saved = await api.savePreset(selectedPresetName, {
        strategy_id: selectedStrategyId,
        universe,
        params,
      });
      setPresets((prev) => {
        const exists = prev.some((p) => p.preset_name === saved.preset_name);
        return exists
          ? prev.map((p) => (p.preset_name === saved.preset_name ? saved : p))
          : [...prev, saved];
      });
      setParams(saved.params);
      setUniverse(saved.universe);
      showToast(`已保存预设「${saved.name}」`);
    } catch (err) {
      showToast(`保存失败: ${err instanceof Error ? err.message : String(err)}`);
    } finally {
      setSavingPreset(false);
    }
  };

  const handleSaveAsPreset = async (displayName: string) => {
    const slug = `custom_${Date.now().toString(36)}`;
    setSavingPreset(true);
    try {
      const saved = await api.savePreset(slug, {
        strategy_id: selectedStrategyId,
        name: displayName,
        universe,
        params,
      });
      setPresets((prev) => [...prev, saved]);
      setSelectedPresetName(saved.preset_name);
      setParams(saved.params);
      setUniverse(saved.universe);
      showToast(`已另存预设「${saved.name}」`);
    } catch (err) {
      showToast(`另存失败: ${err instanceof Error ? err.message : String(err)}`);
    } finally {
      setSavingPreset(false);
    }
  };

  const handleDeletePreset = async () => {
    const cur = presets.find((p) => p.preset_name === selectedPresetName);
    if (!cur || cur.is_builtin !== false) return;
    setSavingPreset(true);
    try {
      const res = await api.deletePreset(selectedPresetName);
      setPresets(res.presets);
      if (res.presets.length > 0) {
        const first = res.presets[0];
        setSelectedPresetName(first.preset_name);
        setSelectedStrategyId(first.strategy_id);
        setParams(first.params);
        setUniverse(first.universe);
      }
      showToast(`已删除预设「${cur.name}」`);
    } catch (err) {
      showToast(`删除失败: ${err instanceof Error ? err.message : String(err)}`);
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
              <div className="text-sm font-bold tracking-wide text-white">Quant4Mine</div>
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
              onClick={() => setTab("lab")}
              className={`inline-flex items-center gap-1.5 rounded-lg px-3.5 py-1.5 font-medium transition ${
                tab === "lab" ? "bg-sky-600 text-white" : "text-slate-400 hover:text-white"
              }`}
            >
              <Sparkles className="h-3.5 w-3.5" /> 策略工坊
            </button>
            <button
              type="button"
              onClick={() => setTab("commodities")}
              className={`inline-flex items-center gap-1.5 rounded-lg px-3.5 py-1.5 font-medium transition ${
                tab === "commodities" ? "bg-sky-600 text-white" : "text-slate-400 hover:text-white"
              }`}
            >
              <FlaskConical className="h-3.5 w-3.5" /> 大宗/化工看板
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
        {tab !== "data" &&
          quality &&
          !quality.is_clean &&
          quality.seed_stocks === 0 &&
          (quality.repair_needed_count ?? 0) > 0 && (
            <div className="mb-4 flex flex-wrap items-center justify-between gap-3 rounded-xl border border-amber-700/60 bg-amber-950/35 px-4 py-2.5 text-xs text-amber-200">
              <div className="flex flex-wrap items-center gap-2">
                <AlertTriangle className="h-4 w-4 shrink-0 text-amber-400" />
                <span>
                  检测到本地行情存在质量待修复项（复权跳变 <b>{quality.false_adj_jump_stocks ?? 0}</b> 只 ·
                  零换手率 <b>{quality.zero_turnover_stocks ?? 0}</b> 只 ·
                  最新日缺口 <b>{quality.missing_latest_stocks ?? 0}</b> 只），可能影响前复权指标与换手率筛选。
                </span>
              </div>
              <div className="flex items-center gap-2">
                <button
                  type="button"
                  disabled={startingRepair}
                  onClick={async () => {
                    setStartingRepair(true);
                    try {
                      await api.repairStorage(3);
                      showToast("已启动后台异常股票定向重拉修复，可前往数据中心查看进度");
                      setTab("data");
                    } catch (err) {
                      showToast(`启动修复失败: ${err instanceof Error ? err.message : String(err)}`);
                    } finally {
                      setStartingRepair(false);
                    }
                  }}
                  className="rounded-lg bg-amber-600 px-3 py-1 font-semibold text-white hover:bg-amber-500 disabled:opacity-50"
                >
                  {startingRepair ? "启动中..." : `一键后台修复 (${quality.repair_needed_count}只)`}
                </button>
                <button
                  type="button"
                  onClick={() => setTab("data")}
                  className="rounded-lg border border-amber-700/80 px-2.5 py-1 text-amber-200 hover:bg-amber-900/40"
                >
                  查看体检详情
                </button>
              </div>
            </div>
          )}

        {tab === "screener" && (
          <ScreenerPage
            strategies={strategies}
            presets={presets}
            selectedStrategyId={selectedStrategyId}
            selectedPresetName={selectedPresetName}
            params={params}
            universe={universe}
            symbolsText={symbolsText}
            screenScope={screenScope}
            tradeDates={tradeDates}
            targetDate={targetDate}
            screenStartDate={screenStartDate}
            screenEndDate={screenEndDate}
            screenResult={screenResult}
            running={runningScreen}
            saving={savingPreset}
            onSelectPreset={handleSelectPreset}
            onSelectStrategy={handleSelectStrategy}
            onChangeParams={setParams}
            onChangeUniverse={setUniverse}
            onChangeSymbolsText={setSymbolsText}
            onChangeScreenScope={(scope) => {
              setScreenScope(scope);
              if (scope === "range" && !screenEndDate && targetDate) {
                setScreenEndDate(targetDate);
                if (!screenStartDate) {
                  const d = new Date(targetDate);
                  d.setDate(d.getDate() - 30);
                  setScreenStartDate(d.toISOString().slice(0, 10));
                }
              }
            }}
            onChangeTargetDate={setTargetDate}
            onChangeScreenStartDate={setScreenStartDate}
            onChangeScreenEndDate={setScreenEndDate}
            onQuickKline={handleQuickKline}
            onRun={handleRunScreen}
            onSavePreset={handleSavePreset}
            onSaveAsPreset={handleSaveAsPreset}
            onDeletePreset={handleDeletePreset}
            onInspectSignal={setActiveSignal}
            onJumpDataHub={() => setTab("data")}
          />
        )}

        {tab === "evaluator" && (
          <EvaluatorPage
            strategies={strategies}
            presets={presets}
            selectedStrategyId={selectedStrategyId}
            selectedPresetName={selectedPresetName}
            strategyName={currentStrategyName}
            params={params}
            universe={universe}
            symbolsText={symbolsText}
            tradeDates={tradeDates}
            saving={savingPreset}
            onSelectPreset={handleSelectPreset}
            onSelectStrategy={handleSelectStrategy}
            onChangeParams={setParams}
            onChangeUniverse={setUniverse}
            onChangeSymbolsText={setSymbolsText}
            onQuickKline={handleQuickKline}
            onSavePreset={handleSavePreset}
            onSaveAsPreset={handleSaveAsPreset}
            onDeletePreset={handleDeletePreset}
            onInspectSignal={setActiveSignal}
          />
        )}

        {tab === "lab" && (
          <StrategyLabPage
            tradeDates={tradeDates}
            onInspectSignal={setActiveSignal}
            onCatalogUpdated={refreshStrategyCatalog}
            onNotify={showToast}
          />
        )}

        {tab === "commodities" && (
          <CommoditiesPage onInspectStock={setActiveSignal} onNotify={showToast} />
        )}

        {tab === "data" && (
          <DataHubPage summary={summary} onDataUpdated={refreshMarketMeta} />
        )}
      </main>

      <StockKlineModal
        signal={activeSignal}
        strategyId={selectedStrategyId}
        params={params}
        universe={universe}
        onClose={() => setActiveSignal(null)}
      />
    </div>
  );
};
export default App;
