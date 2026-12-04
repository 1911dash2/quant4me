export type KlinePeriod = "day" | "week" | "month" | "quarter" | "year";

export const PERIOD_LABELS: Record<KlinePeriod, string> = {
  day: "日K",
  week: "周K",
  month: "月K",
  quarter: "季K",
  year: "年K",
};

export interface UniverseConfig {
  exclude_suspended: boolean;
  exclude_st: boolean;
  min_listed_days: number;
  boards: string[];
  period?: KlinePeriod;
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
  score?: number;
}

export interface ScreenResponse {
  strategy_id: string;
  strategy_name: string;
  target_date: string;
  start_date?: string;
  end_date?: string;
  period?: KlinePeriod;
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
  score?: number;
}

export interface StockSignalsKlineResponse extends KlineResponse {
  strategy_id: string;
  strategy_name: string;
  period?: KlinePeriod;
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
  period?: KlinePeriod;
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
  boll_mid?: number | null;
  boll_upper?: number | null;
  boll_lower?: number | null;
  macd_dif?: number | null;
  macd_dea?: number | null;
  macd_hist?: number | null;
  rsi_6?: number | null;
  rsi_14?: number | null;
  kdj_k?: number | null;
  kdj_d?: number | null;
  kdj_j?: number | null;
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
  false_adj_jump_stocks?: number;
  false_adj_jump_rows?: number;
  unadjusted_exdiv_stocks?: number;
  zero_turnover_stocks?: number;
  zero_turnover_rows?: number;
  latest_trade_date?: string | null;
  latest_date_stocks?: number;
  missing_latest_stocks?: number;
  latest_coverage_pct?: number;
  cross_section_incomplete?: boolean;
  repair_needed_count?: number;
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

export interface CommoditySummary {
  total_meta_commodities: number;
  synced_commodities: number;
  total_bars: number;
  min_date: string | null;
  max_date: string | null;
  bars_file_mb: number;
  spread_count: number;
  mapping_count: number;
}

export interface CommodityRadarItem {
  symbol: string;
  code: string;
  name: string;
  category: string;
  asset_type: "spot" | "future" | "index" | "spread";
  unit: string;
  latest_date: string | null;
  latest_price: number | null;
  ref_futures_price: number | null;
  basis: number | null;
  basis_rate: number | null;
  pct_1d: number | null;
  pct_5d: number | null;
  pct_20d: number | null;
  pct_60d: number | null;
  pctile_1y: number | null;
  pctile_3y: number | null;
  streak_days: number;
  high_60d: number | null;
  low_60d: number | null;
  bar_count: number;
  signals: string[];
  linked_stock_count: number;
  source: string;
  description: string;
}

export interface CommoditiesOverviewResponse {
  summary: CommoditySummary;
  categories: string[];
  available_signals: string[];
  items: CommodityRadarItem[];
}

export interface CommoditySeriesBar {
  trade_date: string;
  price: number;
  ref_futures_price: number | null;
  basis: number | null;
  basis_rate: number | null;
  pct_chg: number;
  source: string;
}

export interface CommodityStockLink {
  commodity_symbol: string;
  stock_symbol: string;
  stock_name: string;
  role: "product" | "raw_material";
  direction: "positive" | "cost";
  weight: number;
  note: string;
}

export interface CommoditySeriesResponse {
  commodity: {
    symbol: string;
    code: string;
    name: string;
    category: string;
    asset_type: string;
    unit: string;
    description: string;
  };
  percentiles: {
    p20: number | null;
    p50: number | null;
    p80: number | null;
  };
  bars: CommoditySeriesBar[];
  linked_stocks: CommodityStockLink[];
}

export interface StockLinkedCommodity {
  commodity_symbol: string;
  name: string;
  category: string;
  unit: string;
  role: "product" | "raw_material";
  direction: "positive" | "cost";
  weight: number;
  note: string;
  latest_date: string | null;
  latest_price: number | null;
  pct_5d: number | null;
  pct_20d: number | null;
  pctile_1y: number | null;
  pctile_3y: number | null;
  signals: string[];
  series: { trade_date: string; price: number; pct_chg: number }[];
}

export interface StockCommoditiesResponse {
  stock_symbol: string;
  commodities: StockLinkedCommodity[];
}

export interface CommoditySyncStatus {
  running: boolean;
  mode: string;
  completed: number;
  total: number;
  current_symbol: string;
  message: string;
  errors: string[];
}

export interface SpreadRecipe {
  symbol: string;
  name: string;
  category: string;
  unit: string;
  legs: { symbol: string; coef: number }[];
  constant_offset: number;
  max_stale_days: number;
  description: string;
}

export interface LLMProviderInfo {
  id: string;
  name: string;
  protocol: string;
  model: string;
  requires_key: boolean;
  configured: boolean;
  api_key_env: string;
  description: string;
}

export interface LabConfig {
  enable_in_main: boolean;
  lab_dir: string;
}

export interface UnsupportedRequirement {
  field: string;
  label: string;
  matched_text: string;
  suggested_source: string;
}

export interface SyncTaskItem {
  domain: string;
  title: string;
  symbols: string[];
  start_date: string;
  end_date: string;
  estimated_seconds: number;
}

export interface DataCheckReport {
  ready: boolean;
  status: "ready" | "sync_required" | "unsupported";
  summary_message: string;
  required_domains: string[];
  required_lookback_days: number;
  missing_sync_tasks: SyncTaskItem[];
  unsupported_items: UnsupportedRequirement[];
  cleaned_prompt: string;
  auto_sync_recommended: boolean;
}

export interface LabSyncStatus {
  running: boolean;
  stage: string;
  completed: number;
  total: number;
  current_symbol: string;
  message: string;
  errors: string[];
}

export interface BacktestConfig {
  initial_capital: number;
  max_positions: number;
  hold_days: number;
  take_profit_pct: number | null;
  stop_loss_pct: number | null;
  commission_rate: number;
  stamp_duty_rate: number;
  slippage_rate: number;
  benchmark_symbol: string;
}

export interface BacktestCurvePoint {
  trade_date: string;
  strategy_nav: number;
  benchmark_nav: number | null;
  drawdown_pct: number;
  position_count: number;
}

export interface BacktestTradeRecord {
  symbol: string;
  code: string;
  name: string;
  signal_date: string;
  entry_date: string;
  entry_price: number;
  exit_date: string;
  exit_price: number;
  hold_days: number;
  return_pct: number;
  net_pnl: number;
  exit_reason: string;
}

export interface BacktestMetrics {
  total_return_pct: number;
  annual_return_pct: number;
  benchmark_return_pct: number | null;
  excess_return_pct: number | null;
  max_drawdown_pct: number;
  sharpe_ratio: number;
  win_rate_pct: number;
  profit_loss_ratio: number;
  trade_count: number;
  avg_hold_days: number;
  skipped_limit_or_suspend: number;
}

export interface BacktestResponse {
  strategy_id: string;
  strategy_name: string;
  start_date: string;
  end_date: string;
  benchmark_symbol: string;
  elapsed_ms: number;
  config: BacktestConfig;
  metrics: BacktestMetrics;
  equity_curve: BacktestCurvePoint[];
  trades: BacktestTradeRecord[];
}

export interface LabGenerateResponse {
  provider_id: string;
  provider_name: string;
  prompt: string;
  analysis: {
    required_domains: string[];
    estimated_lookback_days: number;
    unsupported_items: UnsupportedRequirement[];
    cleaned_prompt: string;
  };
  dsl: Record<string, any> | null;
  py_preview: string | null;
  data_check: DataCheckReport;
}

export interface LabBacktestBundle {
  kline_strategy_id: string;
  signal_eval: EvaluateResponse;
  portfolio: BacktestResponse;
  dsl: Record<string, any>;
}

export interface LabSavedStrategy {
  strategy_id: string;
  display_name: string;
  description: string;
  required_domains?: string[];
  updated_at: string;
  is_promoted: boolean;
  has_py?: boolean;
  dsl?: Record<string, any>;
  py_code?: string;
}
