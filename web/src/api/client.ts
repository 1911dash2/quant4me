import type {
  CommoditiesOverviewResponse,
  CommoditySeriesResponse,
  CommoditySyncStatus,
  DataCheckReport,
  EvaluateResponse,
  KlinePeriod,
  KlineResponse,
  LLMProviderInfo,
  LabBacktestBundle,
  LabConfig,
  LabGenerateResponse,
  LabSavedStrategy,
  LabSyncStatus,
  ScreenResponse,
  SignalHit,
  StockCommoditiesResponse,
  StockSignalsKlineResponse,
  StorageQuality,
  StorageSummary,
  StrategyMeta,
  StrategyPreset,
  SyncStatus,
  SyncTaskItem,
  UniverseConfig,
} from "../types";

async function request<T>(url: string, init?: RequestInit): Promise<T> {
  const res = await fetch(url, {
    headers: { "Content-Type": "application/json", ...(init?.headers || {}) },
    ...init,
  });
  if (!res.ok) {
    const text = await res.text();
    let msg = text;
    try {
      const parsed = JSON.parse(text);
      msg = parsed.detail || text;
    } catch {
      // keep raw
    }
    throw new Error(msg || `HTTP ${res.status}`);
  }
  return res.json() as Promise<T>;
}

export const api = {
  getStorageSummary: () => request<StorageSummary>("/api/storage/summary"),
  getStorageQuality: () => request<StorageQuality>("/api/storage/quality"),
  cleanStorage: () =>
    request<{ cleaned: Record<string, number>; quality: StorageQuality }>("/api/storage/clean", {
      method: "POST",
    }),
  getTradeDates: () => request<{ dates: string[]; latest: string | null }>("/api/trade-dates"),
  getStrategies: () =>
    request<{ strategies: StrategyMeta[]; presets: StrategyPreset[] }>("/api/strategies"),
  savePreset: (
    presetName: string,
    body: {
      strategy_id?: string;
      name?: string;
      description?: string;
      universe?: UniverseConfig;
      params?: Record<string, any>;
    }
  ) =>
    request<StrategyPreset>(`/api/presets/${encodeURIComponent(presetName)}`, {
      method: "PUT",
      body: JSON.stringify(body),
    }),
  deletePreset: (presetName: string) =>
    request<{ deleted: string; presets: StrategyPreset[] }>(
      `/api/presets/${encodeURIComponent(presetName)}`,
      { method: "DELETE" }
    ),
  runScreen: (body: {
    strategy_id: string;
    params: Record<string, any>;
    universe: UniverseConfig;
    period?: KlinePeriod;
    target_date?: string | null;
    start_date?: string | null;
    end_date?: string | null;
    symbols?: string[];
    limit?: number;
  }) =>
    request<ScreenResponse>("/api/screen", {
      method: "POST",
      body: JSON.stringify(body),
    }),
  runEvaluate: (body: {
    strategy_id: string;
    params: Record<string, any>;
    universe: UniverseConfig;
    period?: KlinePeriod;
    start_date?: string | null;
    end_date?: string | null;
    symbols?: string[];
    limit?: number;
  }) =>
    request<EvaluateResponse>("/api/evaluate", {
      method: "POST",
      body: JSON.stringify(body),
    }),
  getStockKline: (params: {
    symbol: string;
    adjust: "none" | "qfq";
    period?: KlinePeriod;
    limit?: number;
    startDate?: string;
    endDate?: string;
    centerDate?: string;
  }) => {
    const q = new URLSearchParams({
      adjust: params.adjust,
      period: params.period ?? "day",
      limit: String(params.limit ?? 2500),
    });
    if (params.startDate) q.set("start_date", params.startDate);
    if (params.endDate) q.set("end_date", params.endDate);
    if (params.centerDate) q.set("center_date", params.centerDate);
    return request<KlineResponse>(
      `/api/stocks/${encodeURIComponent(params.symbol)}/kline?${q.toString()}`
    );
  },
  getStockSignalsKline: (
    symbol: string,
    body: {
      strategy_id: string;
      params: Record<string, any>;
      universe: UniverseConfig;
      adjust: "none" | "qfq";
      period?: KlinePeriod;
      start_date?: string | null;
      end_date?: string | null;
      center_date?: string | null;
      limit?: number;
    }
  ) =>
    request<StockSignalsKlineResponse>(
      `/api/stocks/${encodeURIComponent(symbol)}/signals-kline`,
      {
        method: "POST",
        body: JSON.stringify(body),
      }
    ),
  loadSeed: (years = 3) =>
    request<SyncStatus>(`/api/sync/seed?years=${years}`, { method: "POST" }),
  startSync: (body: {
    mode: "symbols" | "sample" | "backfill" | "progressive" | "repair";
    symbols?: string[];
    sample_size?: number;
    years?: number;
    start_date?: string | null;
    end_date?: string | null;
  }) =>
    request<SyncStatus>("/api/sync/start", {
      method: "POST",
      body: JSON.stringify(body),
    }),
  repairStorage: (years = 3) =>
    request<SyncStatus>(`/api/sync/repair?years=${years}`, { method: "POST" }),
  startBackfill: (body: {
    years?: number;
    start_date?: string | null;
    end_date?: string | null;
  }) =>
    request<SyncStatus>("/api/sync/backfill", {
      method: "POST",
      body: JSON.stringify(body),
    }),
  stopSync: () => request<SyncStatus>("/api/sync/stop", { method: "POST" }),
  getSyncStatus: () => request<SyncStatus>("/api/sync/status"),
  exportHits: async (fmt: "csv" | "tdx", hits: SignalHit[]) => {
    const res = await fetch(`/api/export/${fmt}`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ hits }),
    });
    if (!res.ok) throw new Error(`导出失败: HTTP ${res.status}`);
    const blob = await res.blob();
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = fmt === "csv" ? "quant4me_hits.csv" : "quant4me_tdx.txt";
    a.click();
    URL.revokeObjectURL(url);
  },
  getCommoditiesOverview: (params?: {
    category?: string;
    signal?: string;
    search?: string;
  }) => {
    const q = new URLSearchParams();
    if (params?.category && params.category !== "全部") q.set("category", params.category);
    if (params?.signal && params.signal !== "全部") q.set("signal", params.signal);
    if (params?.search) q.set("search", params.search);
    const qs = q.toString();
    return request<CommoditiesOverviewResponse>(
      `/api/commodities/overview${qs ? `?${qs}` : ""}`
    );
  },
  getCommoditySeries: (symbol: string, limit = 2500, period: KlinePeriod = "day") =>
    request<CommoditySeriesResponse>(
      `/api/commodities/${encodeURIComponent(symbol)}/series?limit=${limit}&period=${encodeURIComponent(period)}`
    ),
  getStockCommodities: (symbol: string, limit = 60) =>
    request<StockCommoditiesResponse>(
      `/api/stocks/${encodeURIComponent(symbol)}/commodities?limit=${limit}`
    ),
  startCommoditySync: (body: {
    mode: "seed" | "all" | "symbols";
    symbols?: string[];
    years?: number;
  }) =>
    request<CommoditySyncStatus>("/api/commodities/sync", {
      method: "POST",
      body: JSON.stringify(body),
    }),
  getCommoditySyncStatus: () => request<CommoditySyncStatus>("/api/commodities/sync/status"),
  importCommodityCsv: (body: {
    filename: string;
    content_text: string;
    symbol?: string | null;
  }) =>
    request<{
      imported_rows: number;
      symbols: string[];
      new_commodities: number;
      filename: string;
    }>("/api/commodities/import-csv", {
      method: "POST",
      body: JSON.stringify(body),
    }),
  getLabProviders: () =>
    request<{ providers: LLMProviderInfo[]; config: LabConfig }>("/api/lab/providers"),
  updateLabConfig: (enableInMain: boolean) =>
    request<LabConfig>("/api/lab/config", {
      method: "PUT",
      body: JSON.stringify({ enable_in_main: enableInMain }),
    }),
  generateLabStrategy: (body: {
    prompt: string;
    provider_id: string;
    ignore_unsupported?: boolean;
    universe?: UniverseConfig;
    symbols?: string[];
    start_date?: string | null;
    end_date?: string | null;
    benchmark_symbol?: string;
  }) =>
    request<LabGenerateResponse>("/api/lab/generate", {
      method: "POST",
      body: JSON.stringify(body),
    }),
  checkLabData: (body: {
    dsl?: Record<string, any> | null;
    universe?: UniverseConfig;
    symbols?: string[];
    start_date?: string | null;
    end_date?: string | null;
    benchmark_symbol?: string;
  }) =>
    request<DataCheckReport>("/api/lab/check-data", {
      method: "POST",
      body: JSON.stringify(body),
    }),
  startLabSync: (tasks: SyncTaskItem[]) =>
    request<LabSyncStatus>("/api/lab/sync/start", {
      method: "POST",
      body: JSON.stringify({ tasks }),
    }),
  stopLabSync: () => request<LabSyncStatus>("/api/lab/sync/stop", { method: "POST" }),
  getLabSyncStatus: () => request<LabSyncStatus>("/api/lab/sync/status"),
  runLabBacktest: (body: {
    dsl: Record<string, any>;
    param_overrides?: Record<string, any>;
    universe?: UniverseConfig;
    symbols?: string[];
    start_date?: string | null;
    end_date?: string | null;
    backtest_config?: Record<string, any>;
  }) =>
    request<LabBacktestBundle>("/api/lab/backtest", {
      method: "POST",
      body: JSON.stringify(body),
    }),
  getLabStrategies: () =>
    request<{ strategies: LabSavedStrategy[] }>("/api/lab/strategies"),
  getLabStrategy: (strategyId: string) =>
    request<LabSavedStrategy>(`/api/lab/strategies/${encodeURIComponent(strategyId)}`),
  saveLabStrategy: (
    strategyId: string,
    body: {
      dsl: Record<string, any>;
      display_name?: string;
      description?: string;
      param_overrides?: Record<string, any>;
    }
  ) =>
    request<LabSavedStrategy>(`/api/lab/strategies/${encodeURIComponent(strategyId)}`, {
      method: "PUT",
      body: JSON.stringify(body),
    }),
  deleteLabStrategy: (strategyId: string) =>
    request<{ deleted: string; strategies: LabSavedStrategy[] }>(
      `/api/lab/strategies/${encodeURIComponent(strategyId)}`,
      { method: "DELETE" }
    ),
  promoteLabStrategy: (strategyId: string) =>
    request<{ promoted: string; dest_path: string; strategies: LabSavedStrategy[] }>(
      `/api/lab/strategies/${encodeURIComponent(strategyId)}/promote`,
      { method: "POST" }
    ),
};
