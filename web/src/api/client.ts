import type {
  EvaluateResponse,
  KlineResponse,
  ScreenResponse,
  SignalHit,
  StockSignalsKlineResponse,
  StorageQuality,
  StorageSummary,
  StrategyMeta,
  StrategyPreset,
  SyncStatus,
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
    limit?: number;
    startDate?: string;
    endDate?: string;
    centerDate?: string;
  }) => {
    const q = new URLSearchParams({
      adjust: params.adjust,
      limit: String(params.limit ?? 160),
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
    mode: "symbols" | "sample" | "backfill" | "progressive";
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
};
