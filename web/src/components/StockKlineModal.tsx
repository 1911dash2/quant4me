import React, { useEffect, useRef, useState } from "react";
import * as echarts from "echarts";
import { X, Loader2 } from "lucide-react";
import { api } from "../api/client";
import {
  PERIOD_LABELS,
  type HistoricalSignalRecord,
  type KlinePeriod,
  type StockLinkedCommodity,
  type StockSignalsKlineResponse,
  type UniverseConfig,
} from "../types";

export interface SelectedSignalFocus {
  symbol: string;
  name?: string;
  anchorDate: string;
  triggerDate: string;
  offsetDays: number;
  volumeRatio: number;
  matchedRule: string;
  centerDate?: string;
  strategyIdOverride?: string;
  paramsOverride?: Record<string, any>;
  universeOverride?: UniverseConfig;
}

interface Props {
  signal: SelectedSignalFocus | null;
  strategyId: string;
  params: Record<string, any>;
  universe: UniverseConfig;
  onClose: () => void;
}

const PERIOD_KEYS: KlinePeriod[] = ["day", "week", "month", "quarter", "year"];

function defaultRangeForPeriod(p: KlinePeriod): string {
  if (p === "day") return "125";
  if (p === "week") return "750";
  return "all";
}

function computeZoomWindowPct(
  bars: { trade_date: string }[],
  mode: string,
  focusDate?: string
): [number, number] {
  const n = bars.length;
  if (n <= 1) return [0, 100];
  if (mode === "all" || mode === "custom") return [0, 100];
  if (mode === "focus" && focusDate) {
    let idx = bars.findIndex((b) => b.trade_date >= focusDate);
    if (idx < 0) idx = n - 1;
    const span = Math.min(n, 90);
    let s = Math.max(0, idx - Math.floor(span * 0.65));
    let e = Math.min(n, s + span);
    if (e - s < span) s = Math.max(0, e - span);
    return [Math.round((s / n) * 100), Math.round((e / n) * 100)];
  }
  const calDays = mode === "125" ? 185 : mode === "250" ? 366 : mode === "750" ? 1096 : 185;
  const d = new Date(bars[n - 1].trade_date);
  d.setDate(d.getDate() - calDays);
  const cutStr = d.toISOString().slice(0, 10);
  const s = bars.findIndex((b) => b.trade_date >= cutStr);
  if (s <= 0) return [0, 100];
  return [Math.min(92, Math.round((s / n) * 100)), 100];
}

export const StockKlineModal: React.FC<Props> = ({
  signal,
  strategyId,
  params,
  universe,
  onClose,
}) => {
  const chartRef = useRef<HTMLDivElement | null>(null);
  const instanceRef = useRef<echarts.ECharts | null>(null);
  const [adjust, setAdjust] = useState<"none" | "qfq">("qfq");
  const [period, setPeriod] = useState<KlinePeriod>(universe.period || "day");
  const [rangeMode, setRangeMode] = useState<string>("125");
  const [startDate, setStartDate] = useState("");
  const [endDate, setEndDate] = useState("");
  const [focused, setFocused] = useState<SelectedSignalFocus | null>(signal);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [klineData, setKlineData] = useState<StockSignalsKlineResponse | null>(null);
  const [linkedCommodities, setLinkedCommodities] = useState<StockLinkedCommodity[]>([]);
  const [overlayMode, setOverlayMode] = useState<"ma" | "boll" | "none">("ma");
  const [subIndicator, setSubIndicator] = useState<"macd" | "rsi" | "kdj" | "none">("macd");

  useEffect(() => {
    setFocused(signal);
    if (signal) {
      const nextPeriod = universe.period || "day";
      setPeriod(nextPeriod);
      setRangeMode(signal.centerDate ? "focus" : defaultRangeForPeriod(nextPeriod));
    }
  }, [signal]);

  const fetchSignalsKline = async (
    targetSig: SelectedSignalFocus,
    mode = rangeMode,
    adj = adjust,
    per = period
  ) => {
    setLoading(true);
    setError(null);
    try {
      const res = await api.getStockSignalsKline(targetSig.symbol, {
        strategy_id: targetSig.strategyIdOverride || strategyId,
        params: targetSig.paramsOverride || params,
        universe: targetSig.universeOverride || universe,
        adjust: adj,
        period: per,
        limit: 2500,
        start_date: mode === "custom" ? startDate || null : null,
        end_date: mode === "custom" ? endDate || null : null,
      });
      setKlineData(res);
      if (res.start_date && !startDate) setStartDate(res.start_date);
      if (res.end_date && !endDate) setEndDate(res.end_date);
      const sigs = res.signals || [];
      if (
        sigs.length > 0 &&
        (!targetSig.triggerDate || !sigs.some((s) => s.trade_date === targetSig.triggerDate))
      ) {
        const last = sigs[sigs.length - 1];
        setFocused({
          symbol: res.stock.symbol,
          name: res.stock.name,
          anchorDate: last.anchor_date,
          triggerDate: last.trade_date,
          offsetDays: last.offset_days,
          volumeRatio: last.volume_ratio,
          matchedRule: last.matched_rule,
        });
      }
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    if (!signal) {
      setLinkedCommodities([]);
      return;
    }
    const nextPeriod = universe.period || "day";
    const initialMode = signal.centerDate ? "focus" : defaultRangeForPeriod(nextPeriod);
    fetchSignalsKline(signal, initialMode, adjust, nextPeriod);
    api
      .getStockCommodities(signal.symbol, 60)
      .then((res) => setLinkedCommodities(res.commodities || []))
      .catch(() => setLinkedCommodities([]));
  }, [signal]);

  useEffect(() => {
    if (!chartRef.current || !klineData || !focused) return;
    if (!instanceRef.current) {
      instanceRef.current = echarts.init(chartRef.current);
    }
    const chart = instanceRef.current;
    const bars = klineData.bars;
    const dates = bars.map((b) => b.trade_date);
    const ohlc = bars.map((b) => [b.open, b.close, b.low, b.high]);
    const volumes = bars.map((b) => ({
      value: b.volume,
      itemStyle: {
        color: b.close >= b.open ? "#ef4444" : "#22c55e",
      },
    }));

    const allSignals = klineData.signals || [];
    const signalByDate = new Map<string, HistoricalSignalRecord>();
    allSignals.forEach((s) => signalByDate.set(s.trade_date, s));
    const anchorDates = new Set(allSignals.map((s) => s.anchor_date));
    const barByDate = new Map(bars.map((b) => [b.trade_date, b]));

    const priceMarkers: any[] = [];
    const volMarkers: any[] = [];

    allSignals.forEach((s) => {
      const tBar = barByDate.get(s.trade_date);
      const aBar = barByDate.get(s.anchor_date);
      const isFocused = s.trade_date === focused.triggerDate;
      if (aBar && s.volume_ratio > 0) {
        priceMarkers.push({
          name: isFocused ? "基准日T" : "历史基准日T",
          coord: [aBar.trade_date, aBar.high],
          value: isFocused ? "T 基准" : "T",
          symbolSize: isFocused ? 42 : 24,
          itemStyle: { color: "#f59e0b" },
          symbolOffset: [0, isFocused ? -14 : -10],
          label: { color: "#0f172a", fontWeight: "bold", fontSize: isFocused ? 11 : 9 },
        });
      }
      if (tBar) {
        priceMarkers.push({
          name: isFocused ? "触发日" : "历史异动",
          coord: [tBar.trade_date, tBar.high],
          value: s.volume_ratio > 0
            ? (isFocused ? `T+${s.offset_days}` : `${s.volume_ratio.toFixed(1)}x`)
            : "共振",
          symbolSize: isFocused ? 46 : 30,
          itemStyle: { color: isFocused ? "#ef4444" : "#f97316" },
          symbolOffset: [0, isFocused ? -14 : -10],
          label: { color: "#ffffff", fontWeight: "bold", fontSize: isFocused ? 11 : 9 },
        });
        if (s.volume_ratio > 0) {
          volMarkers.push({
            name: isFocused ? "触发放量" : "历史放量",
            coord: [tBar.trade_date, tBar.volume],
            value: `${s.volume_ratio.toFixed(1)}x`,
            symbolSize: isFocused ? 40 : 28,
            itemStyle: { color: isFocused ? "#ef4444" : "#f97316" },
            label: { color: "#ffffff", fontWeight: "bold", fontSize: isFocused ? 11 : 9 },
          });
        }
      }
    });

    let [startZoom, endZoom] = computeZoomWindowPct(
      bars,
      rangeMode,
      focused.centerDate || focused.triggerDate
    );
    const prevOpt: any = chart.getOption?.();
    if (prevOpt?.dataZoom?.[0]?.start != null && prevOpt?.dataZoom?.[0]?.end != null) {
      startZoom = prevOpt.dataZoom[0].start;
      endZoom = prevOpt.dataZoom[0].end;
    }
    const kLabel = PERIOD_LABELS[period] || "日K";
    const hasSub = subIndicator !== "none";

    const overlayLegend =
      overlayMode === "ma"
        ? ["MA5", "MA10", "MA20", "MA60"]
        : overlayMode === "boll"
          ? ["BOLL上轨", "BOLL中轨", "BOLL下轨"]
          : [];

    const overlaySeries: any[] =
      overlayMode === "ma"
        ? [
            {
              name: "MA5",
              type: "line",
              data: bars.map((b) => b.ma5),
              smooth: true,
              showSymbol: false,
              lineStyle: { width: 1.2, color: "#facc15" },
            },
            {
              name: "MA10",
              type: "line",
              data: bars.map((b) => b.ma10),
              smooth: true,
              showSymbol: false,
              lineStyle: { width: 1.2, color: "#38bdf8" },
            },
            {
              name: "MA20",
              type: "line",
              data: bars.map((b) => b.ma20),
              smooth: true,
              showSymbol: false,
              lineStyle: { width: 1.2, color: "#c084fc" },
            },
            {
              name: "MA60",
              type: "line",
              data: bars.map((b) => b.ma60),
              smooth: true,
              showSymbol: false,
              lineStyle: { width: 1.2, color: "#fb923c" },
            },
          ]
        : overlayMode === "boll"
          ? [
              {
                name: "BOLL上轨",
                type: "line",
                data: bars.map((b) => b.boll_upper ?? null),
                smooth: true,
                showSymbol: false,
                lineStyle: { width: 1.3, color: "#f59e0b" },
              },
              {
                name: "BOLL中轨",
                type: "line",
                data: bars.map((b) => b.boll_mid ?? null),
                smooth: true,
                showSymbol: false,
                lineStyle: { width: 1.2, color: "#38bdf8" },
              },
              {
                name: "BOLL下轨",
                type: "line",
                data: bars.map((b) => b.boll_lower ?? null),
                smooth: true,
                showSymbol: false,
                lineStyle: { width: 1.3, color: "#c084fc" },
              },
            ]
          : [];

    const subSeries: any[] = [];
    const subLegend: string[] = [];
    if (subIndicator === "macd") {
      subLegend.push("DIF", "DEA", "MACD");
      subSeries.push(
        {
          name: "MACD",
          type: "bar",
          xAxisIndex: 2,
          yAxisIndex: 2,
          data: bars.map((b) => ({
            value: b.macd_hist ?? null,
            itemStyle: {
              color: (b.macd_hist ?? 0) >= 0 ? "#ef4444" : "#22c55e",
            },
          })),
        },
        {
          name: "DIF",
          type: "line",
          xAxisIndex: 2,
          yAxisIndex: 2,
          data: bars.map((b) => b.macd_dif ?? null),
          smooth: true,
          showSymbol: false,
          lineStyle: { width: 1.2, color: "#facc15" },
        },
        {
          name: "DEA",
          type: "line",
          xAxisIndex: 2,
          yAxisIndex: 2,
          data: bars.map((b) => b.macd_dea ?? null),
          smooth: true,
          showSymbol: false,
          lineStyle: { width: 1.2, color: "#38bdf8" },
        }
      );
    } else if (subIndicator === "rsi") {
      subLegend.push("RSI6", "RSI14");
      subSeries.push(
        {
          name: "RSI6",
          type: "line",
          xAxisIndex: 2,
          yAxisIndex: 2,
          data: bars.map((b) => b.rsi_6 ?? null),
          smooth: true,
          showSymbol: false,
          lineStyle: { width: 1.3, color: "#facc15" },
        },
        {
          name: "RSI14",
          type: "line",
          xAxisIndex: 2,
          yAxisIndex: 2,
          data: bars.map((b) => b.rsi_14 ?? null),
          smooth: true,
          showSymbol: false,
          lineStyle: { width: 1.3, color: "#c084fc" },
        }
      );
    } else if (subIndicator === "kdj") {
      subLegend.push("K", "D", "J");
      subSeries.push(
        {
          name: "K",
          type: "line",
          xAxisIndex: 2,
          yAxisIndex: 2,
          data: bars.map((b) => b.kdj_k ?? null),
          smooth: true,
          showSymbol: false,
          lineStyle: { width: 1.2, color: "#facc15" },
        },
        {
          name: "D",
          type: "line",
          xAxisIndex: 2,
          yAxisIndex: 2,
          data: bars.map((b) => b.kdj_d ?? null),
          smooth: true,
          showSymbol: false,
          lineStyle: { width: 1.2, color: "#38bdf8" },
        },
        {
          name: "J",
          type: "line",
          xAxisIndex: 2,
          yAxisIndex: 2,
          data: bars.map((b) => b.kdj_j ?? null),
          smooth: true,
          showSymbol: false,
          lineStyle: { width: 1.2, color: "#f472b6" },
        }
      );
    }

    const grids = hasSub
      ? [
          { left: "6%", right: "4%", top: 36, height: "44%" },
          { left: "6%", right: "4%", top: "53%", height: "14%" },
          { left: "6%", right: "4%", top: "71%", height: "17%" },
        ]
      : [
          { left: "6%", right: "4%", top: 40, height: "54%" },
          { left: "6%", right: "4%", top: "68%", height: "20%" },
        ];

    const xAxes: any[] = [
      {
        type: "category",
        data: dates,
        boundaryGap: true,
        axisLine: { lineStyle: { color: "#334155" } },
        axisLabel: { show: false },
      },
      {
        type: "category",
        gridIndex: 1,
        data: dates,
        boundaryGap: true,
        axisLine: { lineStyle: { color: "#334155" } },
        axisLabel: { show: !hasSub, color: "#94a3b8", fontSize: 11 },
      },
    ];
    const yAxes: any[] = [
      {
        scale: true,
        splitArea: { show: false },
        splitLine: { lineStyle: { color: "#1e293b" } },
        axisLabel: { color: "#94a3b8", fontSize: 11 },
      },
      {
        scale: true,
        gridIndex: 1,
        splitNumber: 2,
        splitLine: { lineStyle: { color: "#1e293b" } },
        axisLabel: {
          color: "#94a3b8",
          fontSize: 10,
          formatter: (v: number) => (v >= 10000 ? `${(v / 10000).toFixed(0)}万` : String(v)),
        },
      },
    ];

    if (hasSub) {
      xAxes.push({
        type: "category",
        gridIndex: 2,
        data: dates,
        boundaryGap: true,
        axisLine: { lineStyle: { color: "#334155" } },
        axisLabel: { color: "#94a3b8", fontSize: 11 },
      });
      yAxes.push({
        scale: true,
        gridIndex: 2,
        splitNumber: 2,
        splitLine: { lineStyle: { color: "#1e293b" } },
        axisLabel: { color: "#94a3b8", fontSize: 10 },
      });
    }

    const zoomAxes = hasSub ? [0, 1, 2] : [0, 1];

    chart.setOption(
      {
        backgroundColor: "#0f172a",
        animation: false,
        tooltip: {
          trigger: "axis",
          axisPointer: { type: "cross" },
          backgroundColor: "rgba(15, 23, 42, 0.95)",
          borderColor: "#334155",
          textStyle: { color: "#e2e8f0", fontSize: 12 },
          formatter: (p: any[]) => {
            if (!p || !p.length) return "";
            const idx = p[0].dataIndex;
            const b = bars[idx];
            if (!b) return "";
            const color = b.pct_chg >= 0 ? "#ef4444" : "#22c55e";
            const hitS = signalByDate.get(b.trade_date);
            const sigBlock = hitS
              ? `<div style="margin-top:4px;padding-top:4px;border-top:1px solid #334155;color:#fcd34d;">
                  ★ ${hitS.matched_rule} (T=${hitS.anchor_date})<br/>
                  T+1: ${hitS.fwd_ret_1 ?? "-"}% · T+3: ${hitS.fwd_ret_3 ?? "-"}% · T+5: ${hitS.fwd_ret_5 ?? "-"}% · T+10: ${hitS.fwd_ret_10 ?? "-"}%
                 </div>`
              : anchorDates.has(b.trade_date)
                ? `<div style="margin-top:3px;color:#f59e0b;">● 策略异动基准日 T</div>`
                : "";
            const ovLine =
              overlayMode === "boll"
                ? `<div style="color:#94a3b8">BOLL: 上 ${b.boll_upper ?? "-"} · 中 ${b.boll_mid ?? "-"} · 下 ${b.boll_lower ?? "-"}</div>`
                : overlayMode === "ma"
                  ? `<div style="color:#94a3b8">MA5 ${b.ma5 ?? "-"} · MA10 ${b.ma10 ?? "-"} · MA20 ${b.ma20 ?? "-"}</div>`
                  : "";
            const subLine =
              subIndicator === "macd"
                ? `<div style="color:#cbd5e1">MACD: DIF ${b.macd_dif ?? "-"} · DEA ${b.macd_dea ?? "-"} · 柱 ${b.macd_hist ?? "-"}</div>`
                : subIndicator === "rsi"
                  ? `<div style="color:#cbd5e1">RSI6: ${b.rsi_6 ?? "-"} · RSI14: ${b.rsi_14 ?? "-"}</div>`
                  : subIndicator === "kdj"
                    ? `<div style="color:#cbd5e1">KDJ: K ${b.kdj_k ?? "-"} · D ${b.kdj_d ?? "-"} · J ${b.kdj_j ?? "-"}</div>`
                    : "";
            return `
              <div style="min-width:210px">
                <div style="font-weight:700;margin-bottom:4px">${b.trade_date}</div>
                <div>开: ${b.open.toFixed(2)} &nbsp; 高: ${b.high.toFixed(2)}</div>
                <div>低: ${b.low.toFixed(2)} &nbsp; 收: ${b.close.toFixed(2)}</div>
                <div>涨幅: <span style="color:${color};font-weight:700">${b.pct_chg >= 0 ? "+" : ""}${b.pct_chg.toFixed(2)}%</span></div>
                <div>成交量: ${(b.volume / 10000).toFixed(2)} 万手 &nbsp; 额: ${(b.amount / 1e8).toFixed(2)} 亿</div>
                ${ovLine}
                ${subLine}
                ${sigBlock}
              </div>
            `;
          },
        },
        legend: {
          data: [kLabel, ...overlayLegend, ...subLegend],
          top: 6,
          textStyle: { color: "#94a3b8", fontSize: 11 },
        },
        axisPointer: { link: [{ xAxisIndex: "all" }] },
        grid: grids,
        xAxis: xAxes,
        yAxis: yAxes,
        dataZoom: [
          { type: "inside", xAxisIndex: zoomAxes, start: startZoom, end: endZoom },
          {
            type: "slider",
            xAxisIndex: zoomAxes,
            top: "93%",
            height: 18,
            start: startZoom,
            end: endZoom,
            borderColor: "#334155",
            textStyle: { color: "#94a3b8" },
          },
        ],
        series: [
          {
            name: kLabel,
            type: "candlestick",
            data: ohlc,
            itemStyle: {
              color: "#ef4444",
              color0: "#22c55e",
              borderColor: "#ef4444",
              borderColor0: "#22c55e",
            },
            markPoint: { data: priceMarkers },
          },
          ...overlaySeries,
          {
            name: "成交量(手)",
            type: "bar",
            xAxisIndex: 1,
            yAxisIndex: 1,
            data: volumes,
            markPoint: { data: volMarkers },
          },
          ...subSeries,
        ],
      },
      true
    );

    const onResize = () => chart.resize();
    window.addEventListener("resize", onResize);
    return () => window.removeEventListener("resize", onResize);
  }, [klineData, focused, overlayMode, subIndicator]);

  useEffect(() => {
    return () => {
      instanceRef.current?.dispose();
      instanceRef.current = null;
    };
  }, [signal?.symbol]);

  if (!signal || !focused) return null;

  const allSignals = klineData?.signals || [];

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/75 p-4">
      <div className="w-full max-w-5xl rounded-xl border border-slate-700 bg-slate-900 shadow-2xl">
        <div className="flex flex-wrap items-center justify-between gap-3 border-b border-slate-800 px-5 py-3.5">
          <div className="flex flex-wrap items-center gap-2.5">
            <h3 className="text-lg font-bold text-white">
              {klineData?.stock.name || focused.name || focused.symbol}{" "}
              <span className="text-sm font-mono text-slate-400">{focused.symbol}</span>
            </h3>
            {klineData?.stock.board_label && (
              <span className="rounded bg-slate-800 px-2 py-0.5 text-xs text-slate-300">
                {klineData.stock.board_label}
              </span>
            )}
            <span className="rounded bg-red-500/20 px-2.5 py-0.5 text-xs font-medium text-red-300">
              {focused.matchedRule || "区间全量异动"}
            </span>
            <span className="rounded bg-sky-500/15 px-2 py-0.5 text-xs font-medium text-sky-300">
              区间命中 {allSignals.length} 次异动
            </span>
            {focused.triggerDate && (
              <span className="text-xs text-slate-400">
                聚焦 T: <b className="text-amber-400">{focused.anchorDate}</b> →{" "}
                <b className="text-red-400">{focused.triggerDate}</b>
              </span>
            )}
          </div>

          <div className="flex flex-wrap items-center gap-2">
            <div className="inline-flex rounded-lg border border-slate-700 bg-slate-950 p-0.5 text-xs">
              {PERIOD_KEYS.map((pk) => (
                <button
                  key={pk}
                  type="button"
                  onClick={() => {
                    setPeriod(pk);
                    const nextRange = rangeMode === "custom" ? rangeMode : defaultRangeForPeriod(pk);
                    if (nextRange !== rangeMode) setRangeMode(nextRange);
                    fetchSignalsKline(focused, nextRange, adjust, pk);
                  }}
                  className={`rounded-md px-2 py-1 transition ${
                    period === pk ? "bg-sky-600 text-white" : "text-slate-400 hover:text-white"
                  }`}
                >
                  {PERIOD_LABELS[pk]}
                </button>
              ))}
            </div>
            <select
              value={rangeMode}
              onChange={(e) => {
                const prev = rangeMode;
                const next = e.target.value;
                setRangeMode(next);
                if (next === "custom") return;
                if (prev === "custom") {
                  fetchSignalsKline(focused, next, adjust, period);
                  return;
                }
                if (instanceRef.current && klineData?.bars) {
                  const [sz, ez] = computeZoomWindowPct(
                    klineData.bars,
                    next,
                    focused.centerDate || focused.triggerDate
                  );
                  instanceRef.current.dispatchAction({ type: "dataZoom", start: sz, end: ez });
                }
              }}
              className="rounded-lg border border-slate-700 bg-slate-950 px-2 py-1 text-xs text-white"
            >
              <option value="focus">聚焦信号附近</option>
              <option value="125">近半年视口</option>
              <option value="250">近 1 年视口</option>
              <option value="750">近 3 年视口</option>
              <option value="all">全部历史</option>
              <option value="custom">自定义区间</option>
            </select>
            {rangeMode === "custom" && (
              <div className="flex items-center gap-1 text-xs">
                <input
                  type="date"
                  value={startDate}
                  onChange={(e) => setStartDate(e.target.value)}
                  className="rounded border border-slate-700 bg-slate-950 px-1.5 py-1 text-white"
                />
                <input
                  type="date"
                  value={endDate}
                  onChange={(e) => setEndDate(e.target.value)}
                  className="rounded border border-slate-700 bg-slate-950 px-1.5 py-1 text-white"
                />
                <button
                  type="button"
                  onClick={() => fetchSignalsKline(focused, "custom", adjust, period)}
                  className="rounded bg-slate-800 px-2 py-1 text-sky-400 hover:bg-slate-700"
                >
                  刷新
                </button>
              </div>
            )}
            <div className="inline-flex rounded-lg border border-slate-700 bg-slate-950 p-0.5 text-xs">
              {(
                [
                  ["ma", "MA"],
                  ["boll", "BOLL"],
                  ["none", "裸K"],
                ] as const
              ).map(([modeKey, lbl]) => (
                <button
                  key={modeKey}
                  type="button"
                  onClick={() => setOverlayMode(modeKey)}
                  className={`rounded-md px-2 py-1 transition ${
                    overlayMode === modeKey ? "bg-sky-600 text-white" : "text-slate-400 hover:text-white"
                  }`}
                >
                  {lbl}
                </button>
              ))}
            </div>
            <div className="inline-flex rounded-lg border border-slate-700 bg-slate-950 p-0.5 text-xs">
              {(
                [
                  ["macd", "MACD"],
                  ["rsi", "RSI"],
                  ["kdj", "KDJ"],
                  ["none", "仅量能"],
                ] as const
              ).map(([subKey, lbl]) => (
                <button
                  key={subKey}
                  type="button"
                  onClick={() => setSubIndicator(subKey)}
                  className={`rounded-md px-2 py-1 transition ${
                    subIndicator === subKey ? "bg-sky-600 text-white" : "text-slate-400 hover:text-white"
                  }`}
                >
                  {lbl}
                </button>
              ))}
            </div>
            <div className="inline-flex rounded-lg border border-slate-700 bg-slate-950 p-0.5 text-xs">
              <button
                onClick={() => {
                  setAdjust("none");
                  fetchSignalsKline(focused, rangeMode, "none", period);
                }}
                className={`rounded-md px-2.5 py-1 transition ${
                  adjust === "none" ? "bg-sky-600 text-white" : "text-slate-400 hover:text-white"
                }`}
              >
                不复权
              </button>
              <button
                onClick={() => {
                  setAdjust("qfq");
                  fetchSignalsKline(focused, rangeMode, "qfq", period);
                }}
                className={`rounded-md px-2.5 py-1 transition ${
                  adjust === "qfq" ? "bg-sky-600 text-white" : "text-slate-400 hover:text-white"
                }`}
              >
                前复权
              </button>
            </div>
            <button
              onClick={onClose}
              className="rounded-lg p-1.5 text-slate-400 hover:bg-slate-800 hover:text-white"
            >
              <X className="h-5 w-5" />
            </button>
          </div>
        </div>

        <div className="flex max-h-20 flex-wrap gap-1.5 overflow-y-auto border-b border-slate-800 bg-slate-950/70 px-5 py-2">
          {allSignals.length === 0 ? (
            <span className="text-[11px] text-slate-500">当前 K 线区间内暂无符合该策略参数的触发信号</span>
          ) : (
            allSignals.map((s) => {
              const active = focused.triggerDate === s.trade_date;
              return (
                <button
                  key={`${s.trade_date}-${s.anchor_date}`}
                  type="button"
                  onClick={() =>
                    setFocused({
                      symbol: s.symbol,
                      name: s.name,
                      anchorDate: s.anchor_date,
                      triggerDate: s.trade_date,
                      offsetDays: s.offset_days,
                      volumeRatio: s.volume_ratio,
                      matchedRule: s.matched_rule,
                    })
                  }
                  className={`rounded-md border px-2 py-0.5 text-[11px] transition ${
                    active
                      ? "border-sky-500 bg-sky-500/20 text-sky-300"
                      : "border-slate-800 bg-slate-900 text-slate-400 hover:text-white"
                  }`}
                >
                  {s.volume_ratio > 0
                    ? `${s.trade_date} · T+${s.offset_days} ${s.volume_ratio.toFixed(1)}x`
                    : `${s.trade_date} · 共振`}
                </button>
              );
            })
          )}
        </div>

        <div className="relative h-[580px] w-full p-2">
          {loading && (
            <div className="absolute inset-0 z-10 flex items-center justify-center bg-slate-900/70">
              <Loader2 className="h-7 w-7 animate-spin text-sky-400" />
            </div>
          )}
          {error ? (
            <div className="flex h-full items-center justify-center text-sm text-red-400">
              加载 K 线失败: {error}
            </div>
          ) : (
            <div ref={chartRef} className="h-full w-full" />
          )}
        </div>

        {linkedCommodities.length > 0 && (
          <div className="border-t border-slate-800 bg-slate-950/70 px-5 py-3">
            <div className="mb-2 text-xs font-semibold text-slate-300">
              产业链关联化工/大宗品景气走势
            </div>
            <div className="grid grid-cols-1 gap-2.5 sm:grid-cols-2 lg:grid-cols-3">
              {linkedCommodities.map((c) => {
                const pts = c.series.map((p) => p.price);
                let polyline = "";
                if (pts.length >= 2) {
                  const mn = Math.min(...pts);
                  const mx = Math.max(...pts);
                  const span = Math.max(1e-6, mx - mn);
                  polyline = pts
                    .map((v, idx) => {
                      const px = (idx / (pts.length - 1)) * 180;
                      const py = 32 - ((v - mn) / span) * 26;
                      return `${px.toFixed(1)},${py.toFixed(1)}`;
                    })
                    .join(" ");
                }
                const isUp = (c.pct_20d ?? 0) >= 0;
                return (
                  <div
                    key={c.commodity_symbol}
                    className="rounded-lg border border-slate-800 bg-slate-900 px-3 py-2"
                  >
                    <div className="flex items-center justify-between text-[11px]">
                      <span className="font-semibold text-white">{c.name}</span>
                      <span className="rounded bg-slate-800 px-1.5 py-0.5 text-[10px] text-slate-300">
                        {c.role === "raw_material" ? "核心原料(成本)" : "主营产品"}
                      </span>
                    </div>
                    <div className="mt-1 flex items-center justify-between font-mono text-[11px]">
                      <span className="text-slate-300">
                        {c.latest_price ?? "-"} {c.unit}
                      </span>
                      <span className={isUp ? "text-red-400" : "text-emerald-400"}>
                        20D {c.pct_20d === null ? "-" : `${c.pct_20d > 0 ? "+" : ""}${c.pct_20d.toFixed(1)}%`} · 分位 {c.pctile_1y ?? "-"}%
                      </span>
                    </div>
                    {polyline && (
                      <svg
                        width="100%"
                        height="36"
                        viewBox="0 0 180 36"
                        preserveAspectRatio="none"
                        className="mt-1"
                      >
                        <polyline
                          fill="none"
                          stroke={isUp ? "#ef4444" : "#22c55e"}
                          strokeWidth="1.8"
                          points={polyline}
                        />
                      </svg>
                    )}
                  </div>
                );
              })}
            </div>
          </div>
        )}
      </div>
    </div>
  );
};
