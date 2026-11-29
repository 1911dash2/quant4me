import React, { useEffect, useRef, useState } from "react";
import * as echarts from "echarts";
import { X, Loader2 } from "lucide-react";
import { api } from "../api/client";
import type { KlineResponse } from "../types";

export interface SelectedSignalFocus {
  symbol: string;
  name?: string;
  anchorDate: string;
  triggerDate: string;
  offsetDays: number;
  volumeRatio: number;
  matchedRule: string;
  centerDate?: string;
}

interface Props {
  signal: SelectedSignalFocus | null;
  onClose: () => void;
}

export const StockKlineModal: React.FC<Props> = ({ signal, onClose }) => {
  const chartRef = useRef<HTMLDivElement | null>(null);
  const instanceRef = useRef<echarts.ECharts | null>(null);
  const [adjust, setAdjust] = useState<"none" | "qfq">("none");
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [klineData, setKlineData] = useState<KlineResponse | null>(null);

  useEffect(() => {
    if (!signal) return;
    let active = true;
    setLoading(true);
    setError(null);
    api
      .getStockKline({
        symbol: signal.symbol,
        adjust,
        limit: 140,
        centerDate: signal.centerDate,
      })
      .then((res) => {
        if (active) setKlineData(res);
      })
      .catch((err) => {
        if (active) setError(err instanceof Error ? err.message : String(err));
      })
      .finally(() => {
        if (active) setLoading(false);
      });
    return () => {
      active = false;
    };
  }, [signal, adjust]);

  useEffect(() => {
    if (!chartRef.current || !klineData || !signal) return;
    if (!instanceRef.current) {
      instanceRef.current = echarts.init(chartRef.current);
    }
    const chart = instanceRef.current;
    const bars = klineData.bars;
    const dates = bars.map((b) => b.trade_date);
    // ECharts candlestick expects [open, close, lowest, highest]
    const ohlc = bars.map((b) => [b.open, b.close, b.low, b.high]);
    const volumes = bars.map((b) => ({
      value: b.volume,
      itemStyle: {
        color: b.close >= b.open ? "#ef4444" : "#22c55e",
      },
    }));

    const anchorBar = bars.find((b) => b.trade_date === signal.anchorDate);
    const triggerBar = bars.find((b) => b.trade_date === signal.triggerDate);

    const priceMarkers: any[] = [];
    const volMarkers: any[] = [];

    if (anchorBar) {
      priceMarkers.push({
        name: "基准日T",
        coord: [anchorBar.trade_date, anchorBar.high],
        value: "T 基准",
        itemStyle: { color: "#f59e0b" },
        symbolOffset: [0, -14],
        label: { color: "#0f172a", fontWeight: "bold", fontSize: 11 },
      });
      volMarkers.push({
        name: "基准量",
        coord: [anchorBar.trade_date, anchorBar.volume],
        value: "T",
        itemStyle: { color: "#f59e0b" },
        symbolSize: 34,
        label: { color: "#0f172a", fontWeight: "bold", fontSize: 11 },
      });
    }

    if (triggerBar) {
      priceMarkers.push({
        name: "触发日",
        coord: [triggerBar.trade_date, triggerBar.high],
        value: `T+${signal.offsetDays}`,
        itemStyle: { color: "#ef4444" },
        symbolOffset: [0, -14],
        label: { color: "#ffffff", fontWeight: "bold", fontSize: 11 },
      });
      volMarkers.push({
        name: "触发放量",
        coord: [triggerBar.trade_date, triggerBar.volume],
        value: `${signal.volumeRatio.toFixed(1)}x`,
        itemStyle: { color: "#ef4444" },
        symbolSize: 40,
        label: { color: "#ffffff", fontWeight: "bold", fontSize: 11 },
      });
    }

    const startZoom = Math.max(0, Math.round(((bars.length - 75) / Math.max(bars.length, 1)) * 100));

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
          formatter: (params: any[]) => {
            if (!params || !params.length) return "";
            const idx = params[0].dataIndex;
            const b = bars[idx];
            if (!b) return "";
            const color = b.pct_chg >= 0 ? "#ef4444" : "#22c55e";
            return `
              <div style="min-width:170px">
                <div style="font-weight:700;margin-bottom:4px">${b.trade_date}</div>
                <div>开: ${b.open.toFixed(2)} &nbsp; 高: ${b.high.toFixed(2)}</div>
                <div>低: ${b.low.toFixed(2)} &nbsp; 收: ${b.close.toFixed(2)}</div>
                <div>涨幅: <span style="color:${color};font-weight:700">${b.pct_chg >= 0 ? "+" : ""}${b.pct_chg.toFixed(2)}%</span></div>
                <div>成交量: ${(b.volume / 10000).toFixed(2)} 万手</div>
                <div>成交额: ${(b.amount / 1e8).toFixed(2)} 亿元</div>
              </div>
            `;
          },
        },
        legend: {
          data: ["日K", "MA5", "MA10", "MA20"],
          top: 6,
          textStyle: { color: "#94a3b8", fontSize: 11 },
        },
        axisPointer: { link: [{ xAxisIndex: "all" }] },
        grid: [
          { left: "6%", right: "4%", top: 40, height: "52%" },
          { left: "6%", right: "4%", top: "68%", height: "20%" },
        ],
        xAxis: [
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
            axisLabel: { color: "#94a3b8", fontSize: 11 },
          },
        ],
        yAxis: [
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
        ],
        dataZoom: [
          { type: "inside", xAxisIndex: [0, 1], start: startZoom, end: 100 },
          {
            type: "slider",
            xAxisIndex: [0, 1],
            top: "92%",
            height: 18,
            start: startZoom,
            end: 100,
            borderColor: "#334155",
            textStyle: { color: "#94a3b8" },
          },
        ],
        series: [
          {
            name: "日K",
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
            name: "成交量(手)",
            type: "bar",
            xAxisIndex: 1,
            yAxisIndex: 1,
            data: volumes,
            markPoint: { data: volMarkers },
          },
        ],
      },
      true
    );

    const onResize = () => chart.resize();
    window.addEventListener("resize", onResize);
    return () => window.removeEventListener("resize", onResize);
  }, [klineData, signal]);

  useEffect(() => {
    return () => {
      instanceRef.current?.dispose();
      instanceRef.current = null;
    };
  }, [signal?.symbol]);

  if (!signal) return null;

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/75 p-4">
      <div className="w-full max-w-5xl rounded-xl border border-slate-700 bg-slate-900 shadow-2xl">
        <div className="flex flex-wrap items-center justify-between gap-3 border-b border-slate-800 px-5 py-3.5">
          <div className="flex items-center gap-3">
            <h3 className="text-lg font-bold text-white">
              {klineData?.stock.name || signal.name || signal.symbol}{" "}
              <span className="text-sm font-mono text-slate-400">{signal.symbol}</span>
            </h3>
            {klineData?.stock.board_label && (
              <span className="rounded bg-slate-800 px-2 py-0.5 text-xs text-slate-300">
                {klineData.stock.board_label}
              </span>
            )}
            <span className="rounded bg-red-500/20 px-2.5 py-0.5 text-xs font-medium text-red-300">
              {signal.matchedRule}
            </span>
            <span className="text-xs text-slate-400">
              基准日 T: <b className="text-amber-400">{signal.anchorDate}</b> → 触发日:{" "}
              <b className="text-red-400">{signal.triggerDate}</b>
            </span>
          </div>

          <div className="flex items-center gap-2">
            <div className="inline-flex rounded-lg border border-slate-700 bg-slate-950 p-0.5 text-xs">
              <button
                onClick={() => setAdjust("none")}
                className={`rounded-md px-2.5 py-1 transition ${
                  adjust === "none" ? "bg-sky-600 text-white" : "text-slate-400 hover:text-white"
                }`}
              >
                不复权
              </button>
              <button
                onClick={() => setAdjust("qfq")}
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

        <div className="relative h-[520px] w-full p-2">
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
      </div>
    </div>
  );
};
