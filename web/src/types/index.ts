export interface UniverseConfig {
  exclude_suspended: boolean;
  exclude_st: boolean;
  min_listed_days: number;
  boards: string[];
}

export interface VolumeSurgeRule {
  offset: number;
  min_ratio: number;
  max_ratio: number | null;
  enabled: boolean;
}

export interface StrategyMeta {
  strategy_id: string;
  display_name: string;
  description: string;
  default_params: Record<string, any>;
  param_schema: Record<string, any>;
}

export interface StrategyPreset {
  preset_name: string;
  strategy_id: string;
  name: string;
  description: string;
  universe: UniverseConfig;
  params: Record<string, any>;
  is_builtin?: boolean;
  updated_at?: string;
}

export interface SignalHit {
  symbol: string;
  code: string;
  name: string;
  board: string;
  is_st: boolean;
  trade_date: string;
  close: number;
  pct_chg: number;
  volume: number;
  amount: number;
  turnover: number;
  strategy_id: string;
  matched_rule: string;
  anchor_date: string;
  offset_days: number;
  anchor_volume: number;
  trigger_volume: number;
  volume_ratio: number;
}

export interface ScreenResponse {
  strategy_id: string;
  strategy_name: string;
  target_date: string;
  start_date?: string;
  end_date?: string;
  total_candidates: number;
  hit_count: number;
  elapsed_ms: number;
  hits: SignalHit[];
}

export interface HorizonStat {
  horizon: string;
  days: number;
  sample_count: number;
  win_rate: number;
  avg_return: number;
  median_return: number;
  avg_win: number;
  avg_loss: number;
  max_return: number;
  min_return: number;
}

export interface MonthlySignalCount {
  month: string;
  count: number;
}

export interface HistoricalSignalRecord {
  symbol: string;
  code: string;
  name: string;
  board: string;
  trade_date: string;
  anchor_date: string;
  offset_days: number;
  matched_rule: string;
  close: number;
  pct_chg: number;
  volume_ratio: number;
  anchor_volume?: number;
  trigger_volume?: number;
  fwd_ret_1: number | null;
  fwd_ret_3: number | null;
  fwd_ret_5: number | null;
  fwd_ret_10: number | null;
}

export interface StockSignalsKlineResponse extends KlineResponse {
  strategy_id: string;
  strategy_name: string;
  start_date: string;
  end_date: string;
  signal_count: number;
  signals: HistoricalSignalRecord[];
}

export interface EvaluateResponse {
  strategy_id: string;
  strategy_name: string;
  start_date: string;
  end_date: string;
  total_signals: number;
  elapsed_ms: number;
  horizon_stats: HorizonStat[];
  monthly_counts: MonthlySignalCount[];
  recent_signals: HistoricalSignalRecord[];
}

export interface StorageSummary {
  total_meta_stocks: number;
  synced_stocks: number;
  total_bars: number;
  min_date: string | null;
  max_date: string | null;
  board_counts: Record<string, number>;
  bars_file_mb: number;
}

export interface SyncStatus {
  running: boolean;
  mode: string;
  completed: number;
  total: number;
  current_symbol: string;
  message: string;
  errors: string[];
}

export interface KlineBar {
  trade_date: string;
  open: number;
  high: number;
  low: number;
  close: number;
  pct_chg: number;
  volume: number;
  amount: number;
  turnover: number;
  is_suspended: boolean;
  ma5: number | null;
  ma10: number | null;
  ma20: number | null;
  ma60: number | null;
}

export interface KlineResponse {
  stock: {
    symbol: string;
    code: string;
    name: string;
    board: string;
    board_label: string;
    is_st: boolean;
    list_date: string | null;
  };
  adjust: "none" | "qfq";
  bars: KlineBar[];
}

export interface StorageQuality {
  total_stocks: number;
  total_bars: number;
  seed_stocks: number;
  truncated_count: number;
  ohlc_anomalies: number;
  pct_chg_anomalies: number;
  source_breakdown: Record<string, number>;
  is_clean: boolean;
}

export const BOARD_LABELS: Record<string, string> = {
  sh_main: "沪市主板",
  sz_main: "深市主板",
  chinext: "创业板",
  star: "科创板",
  bse: "北交所",
  other: "其他",
};
