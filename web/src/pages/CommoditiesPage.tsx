import React, { useEffect, useRef, useState } from "react";
import * as echarts from "echarts";
import { FlaskConical, RefreshCw, Upload, Sparkles, CandlestickChart } from "lucide-react";
import { api } from "../api/client";
import {
  PERIOD_LABELS,
  type CommoditiesOverviewResponse,
  type CommoditySeriesResponse,
  type CommoditySyncStatus,
  type KlinePeriod,
} from "../types";
import type { SelectedSignalFocus } from "../components/StockKlineModal";

interface Props {
  onInspectStock: (sig: SelectedSignalFocus) => void;
  onNotify: (msg: string) => void;
}

const SIGNAL_OPTIONS = ["全部", "底部拐头", "创60日新高", "周度急涨", "加工费走阔", "高基差升水"];
const PERIOD_KEYS: KlinePeriod[] = ["day", "week", "month", "quarter", "year"];

function computeCommZoomStart(bars: { trade_date: string }[], mode: string): number {
  const n = bars.length;
  if (n <= 1 || mode === "all") return 0;
  const calDays = mode === "125" ? 185 : mode === "250" ? 366 : mode === "750" ? 1096 : 366;
  const d = new Date(bars[n - 1].trade_date);
  d.setDate(d.getDate() - calDays);
  const cut = d.toISOString().slice(0, 10);
  const s = bars.findIndex((b) => b.trade_date >= cut);
  return s > 0 ? Math.min(92, Math.round((s / n) * 100)) : 0;
}

export const CommoditiesPage: React.FC<Props> = ({ onInspectStock, onNotify }) => {
  const [category, setCategory] = useState("全部");
  const [signalTag, setSignalTag] = useState("全部");
  const [search, setSearch] = useState("");
  const [overview, setOverview] = useState<CommoditiesOverviewResponse | null>(null);
  const [selectedSymbol, setSelectedSymbol] = useState("");
  const [period, setPeriod] = useState<KlinePeriod>("day");
  const [rangeMode, setRangeMode] = useState<string>("250");
  const [seriesData, setSeriesData] = useState<CommoditySeriesResponse | null>(null);
  const [syncStatus, setSyncStatus] = useState<CommoditySyncStatus | null>(null);

  const chartRef = useRef<HTMLDivElement | null>(null);
  const chartInstanceRef = useRef<echarts.ECharts | null>(null);
  const fileInputRef = useRef<HTMLInputElement | null>(null);

  const loadOverview = async () => {
    try {
      const res = await api.getCommoditiesOverview({
        category,
        signal: signalTag,
        search: search.trim() || undefined,
      });
      setOverview(res);
      const validItems = res.items.filter((x) => x.bar_count > 0);
      if (validItems.length > 0 && !validItems.some((x) => x.symbol === selectedSymbol)) {
        setSelectedSymbol(validItems[0].symbol);
      }
    } catch (err) {
      onNotify(`加载商品看板失败: ${err instanceof Error ? err.message : String(err)}`);
    }
  };

  useEffect(() => {
    loadOverview();
  }, [category, signalTag, search]);

  useEffect(() => {
    if (!selectedSymbol) {
      setSeriesData(null);
      return;
    }
    api
      .getCommoditySeries(selectedSymbol, 2500, period)
      .then(setSeriesData)
      .catch((err) =>
        onNotify(`加载商品序列失败: ${err instanceof Error ? err.message : String(err)}`)
      );
  }, [selectedSymbol, period]);

  useEffect(() => {
    if (!syncStatus?.running) return;
    const timer = setInterval(async () => {
      try {
        const st = await api.getCommoditySyncStatus();
        setSyncStatus(st);
        if (!st.running) {
          clearInterval(timer);
          loadOverview();
        }
      } catch {
        clearInterval(timer);
      }
    }, 700);
    return () => clearInterval(timer);
  }, [syncStatus?.running]);

  useEffect(() => {
    if (!chartRef.current || !seriesData || seriesData.bars.length === 0) return;
    if (!chartInstanceRef.current) {
      chartInstanceRef.current = echarts.init(chartRef.current);
    }
    const chart = chartInstanceRef.current;
    const bars = seriesData.bars;
    const dates = bars.map((b) => b.trade_date);
    const prices = bars.map((b) => b.price);
    const futures = bars.map((b) => b.ref_futures_price);
    const hasFut = futures.some((v) => v !== null);
    const hasBasis = bars.some((b) => b.basis !== null);

    const markLineData: any[] = [];
    if (seriesData.percentiles.p20 !== null) {
      markLineData.push({
        yAxis: seriesData.percentiles.p20,
        name: "P20",
        lineStyle: { color: "#22c55e", type: "dashed" },
      });
    }
    if (seriesData.percentiles.p80 !== null) {
      markLineData.push({
        yAxis: seriesData.percentiles.p80,
        name: "P80",
        lineStyle: { color: "#ef4444", type: "dashed" },
      });
    }

    const startZoom = computeCommZoomStart(bars, rangeMode);
    const xAxisIndexes = hasBasis ? [0, 1] : [0];

    const option: echarts.EChartsOption = {
      backgroundColor: "#0b1222",
      tooltip: {
        trigger: "axis",
        backgroundColor: "#020617",
        borderColor: "#334155",
        textStyle: { color: "#e2e8f0", fontSize: 12 },
      },
      legend: {
        top: 6,
        left: 12,
        textStyle: { color: "#94a3b8", fontSize: 11 },
      },
      grid: hasBasis
        ? [
            { left: 56, right: 18, top: 34, height: "48%" },
            { left: 56, right: 18, top: "67%", height: "17%" },
          ]
        : [{ left: 56, right: 18, top: 34, bottom: 42 }],
      xAxis: hasBasis
        ? [
            { type: "category", data: dates, axisLabel: { color: "#64748b", fontSize: 10 } },
            { type: "category", gridIndex: 1, data: dates, axisLabel: { show: false } },
          ]
        : [{ type: "category", data: dates, axisLabel: { color: "#64748b", fontSize: 10 } }],
      dataZoom: [
        { type: "inside", xAxisIndex: xAxisIndexes, start: startZoom, end: 100 },
        {
          type: "slider",
          xAxisIndex: xAxisIndexes,
          bottom: 4,
          height: 16,
          start: startZoom,
          end: 100,
          borderColor: "#334155",
          textStyle: { color: "#94a3b8", fontSize: 10 },
        },
      ],
      yAxis: hasBasis
        ? [
            {
              type: "value",
              scale: true,
              splitLine: { lineStyle: { color: "#1e293b" } },
              axisLabel: { color: "#64748b", fontSize: 10 },
            },
            {
              type: "value",
              gridIndex: 1,
              splitLine: { show: false },
              axisLabel: { color: "#64748b", fontSize: 10 },
            },
          ]
        : [
            {
              type: "value",
              scale: true,
              splitLine: { lineStyle: { color: "#1e293b" } },
              axisLabel: { color: "#64748b", fontSize: 10 },
            },
          ],
      series: [
        {
          name: "现货/价差",
          type: "line",
          data: prices,
          showSymbol: false,
          lineStyle: { width: 2, color: "#38bdf8" },
          markLine: markLineData.length
            ? { symbol: "none", label: { fontSize: 10 }, data: markLineData }
            : undefined,
        },
        ...(hasFut
          ? [
              {
                name: "主力期货",
                type: "line" as const,
                data: futures,
                showSymbol: false,
                lineStyle: { width: 1.5, type: "dashed" as const, color: "#f59e0b" },
              },
            ]
          : []),
        ...(hasBasis
          ? [
              {
                name: "基差(红升/绿贴)",
                type: "bar" as const,
                xAxisIndex: 1,
                yAxisIndex: 1,
                data: bars.map((b) => ({
                  value: b.basis ?? 0,
                  itemStyle: { color: (b.basis ?? 0) >= 0 ? "#ef4444" : "#22c55e" },
                })),
              },
            ]
          : []),
      ],
    };

    chart.setOption(option, true);
    const onResize = () => chart.resize();
    window.addEventListener("resize", onResize);
    return () => window.removeEventListener("resize", onResize);
  }, [seriesData]);

  const triggerSync = async (mode: "seed" | "all") => {
    try {
      const st = await api.startCommoditySync({ mode, years: 3 });
      setSyncStatus(st);
    } catch (err) {
      onNotify(`启动同步失败: ${err instanceof Error ? err.message : String(err)}`);
    }
  };

  const handleFileChange = (e: React.ChangeEvent<HTMLInputElement>) => {
    const file = e.target.files?.[0];
    if (!file) return;
    const defaultSym = (
      window.prompt(
        "若为单品种 CSV 无 symbol 列，请输入品种代码（如 CHEM.MDI.SPOT），含 symbol 列或宽表留空即可",
        ""
      ) || ""
    ).trim();
    const reader = new FileReader();
    reader.onload = async () => {
      try {
        const res = await api.importCommodityCsv({
          filename: file.name,
          content_text: String(reader.result || ""),
          symbol: defaultSym || null,
        });
        onNotify(`成功导入 ${res.imported_rows} 条 (${res.symbols.join(", ")})`);
        loadOverview();
      } catch (err) {
        onNotify(`CSV 导入失败: ${err instanceof Error ? err.message : String(err)}`);
      }
    };
    reader.readAsText(file, "utf-8");
    e.target.value = "";
  };

  const categories = ["全部", ...(overview?.categories || [])];
  const summary = overview?.summary;
  const items = overview?.items || [];

  const renderPct = (v: number | null) => {
    if (v === null || v === undefined) return <span className="text-slate-500">-</span>;
    const cls = v > 0 ? "text-red-400" : v < 0 ? "text-emerald-400" : "text-slate-300";
    return (
      <span className={`font-mono font-medium ${cls}`}>
        {v > 0 ? "+" : ""}
        {v.toFixed(1)}%
      </span>
    );
  };

  return (
    <div className="flex flex-col gap-4">
      <div className="grid grid-cols-2 gap-4 lg:grid-cols-4">
        <div className="rounded-xl border border-slate-800 bg-slate-900 p-4">
          <div className="text-xs text-slate-400">已同步商品品种</div>
          <div className="mt-1 text-2xl font-bold text-white">
            {summary?.synced_commodities ?? 0}
          </div>
        </div>
        <div className="rounded-xl border border-slate-800 bg-slate-900 p-4">
          <div className="text-xs text-slate-400">化工价差/加工费配方</div>
          <div className="mt-1 text-2xl font-bold text-sky-400">{summary?.spread_count ?? 0}</div>
        </div>
        <div className="rounded-xl border border-slate-800 bg-slate-900 p-4">
          <div className="text-xs text-slate-400">产业链 A 股映射</div>
          <div className="mt-1 text-2xl font-bold text-emerald-400">
            {summary?.mapping_count ?? 0}
          </div>
        </div>
        <div className="rounded-xl border border-slate-800 bg-slate-900 p-4">
          <div className="text-xs text-slate-400">最新报价日期</div>
          <div className="mt-2 font-mono text-sm font-semibold text-slate-200">
            {summary?.max_date || "-"}
          </div>
        </div>
      </div>

      <div className="rounded-xl border border-slate-800 bg-slate-900/90 p-4">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div className="flex flex-wrap items-center gap-1.5">
            {categories.map((cat) => (
              <button
                key={cat}
                type="button"
                onClick={() => setCategory(cat)}
                className={`rounded-lg border px-3 py-1 text-xs font-medium transition ${
                  category === cat
                    ? "border-sky-500 bg-sky-500/20 text-sky-300"
                    : "border-slate-700 bg-slate-950 text-slate-400 hover:text-white"
                }`}
              >
                {cat}
              </button>
            ))}
          </div>

          <div className="flex flex-wrap items-center gap-2">
            <select
              value={signalTag}
              onChange={(e) => setSignalTag(e.target.value)}
              className="rounded-lg border border-slate-700 bg-slate-950 px-2.5 py-1.5 text-xs text-slate-200"
            >
              {SIGNAL_OPTIONS.map((opt) => (
                <option key={opt} value={opt}>
                  {opt === "全部" ? "全部雷达标签" : opt}
                </option>
              ))}
            </select>
            <input
              type="text"
              value={search}
              onChange={(e) => setSearch(e.target.value)}
              placeholder="搜索化工品/代码..."
              className="w-40 rounded-lg border border-slate-700 bg-slate-950 px-3 py-1.5 text-xs text-slate-200"
            />
            <button
              type="button"
              onClick={() => triggerSync("seed")}
              className="inline-flex items-center gap-1 rounded-lg bg-amber-600 px-3 py-1.5 text-xs font-semibold text-white hover:bg-amber-500"
            >
              <Sparkles className="h-3.5 w-3.5" /> 加载商品演示
            </button>
            <button
              type="button"
              onClick={() => triggerSync("all")}
              className="inline-flex items-center gap-1 rounded-lg bg-sky-600 px-3 py-1.5 text-xs font-semibold text-white hover:bg-sky-500"
            >
              <RefreshCw className="h-3.5 w-3.5" /> 同步在线行情
            </button>
            <button
              type="button"
              onClick={() => fileInputRef.current?.click()}
              className="inline-flex items-center gap-1 rounded-lg bg-emerald-600 px-3 py-1.5 text-xs font-semibold text-white hover:bg-emerald-500"
            >
              <Upload className="h-3.5 w-3.5" /> 导入 CSV
            </button>
            <input
              ref={fileInputRef}
              type="file"
              accept=".csv,.txt"
              onChange={handleFileChange}
              className="hidden"
            />
          </div>
        </div>

        {syncStatus && (
          <div className="mt-3 rounded-lg border border-slate-800 bg-slate-950 px-3 py-2 text-xs text-slate-300">
            {syncStatus.message} ({syncStatus.completed}/{syncStatus.total}
            {syncStatus.current_symbol ? ` · ${syncStatus.current_symbol}` : ""})
          </div>
        )}
      </div>

      <div className="grid grid-cols-1 gap-4 xl:grid-cols-12">
        <div className="overflow-hidden rounded-xl border border-slate-800 bg-slate-900 xl:col-span-7">
          <div className="overflow-x-auto">
            <table className="w-full text-left text-xs">
              <thead className="border-b border-slate-800 bg-slate-950/70 text-[11px] text-slate-400">
                <tr>
                  <th className="px-3 py-2.5">品种 / 代码</th>
                  <th className="px-2 py-2.5">最新价</th>
                  <th className="px-2 py-2.5">日涨跌</th>
                  <th className="px-2 py-2.5">5D / 20D</th>
                  <th className="px-2 py-2.5">1Y / 3Y 分位</th>
                  <th className="px-2 py-2.5">基差率</th>
                  <th className="px-2 py-2.5">雷达标签</th>
                  <th className="px-2 py-2.5">关联股</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-800/70">
                {items.length === 0 ? (
                  <tr>
                    <td colSpan={8} className="py-14 text-center text-slate-500">
                      暂无商品数据，请点击「同步在线行情」或「加载商品演示」。
                    </td>
                  </tr>
                ) : (
                  items.map((it) => {
                    const p3 = it.pctile_3y;
                    const barColor =
                      p3 !== null && p3 <= 25
                        ? "bg-emerald-500"
                        : p3 !== null && p3 >= 75
                        ? "bg-red-500"
                        : "bg-sky-400";
                    return (
                      <tr
                        key={it.symbol}
                        onClick={() => setSelectedSymbol(it.symbol)}
                        className={`cursor-pointer transition hover:bg-slate-800/60 ${
                          selectedSymbol === it.symbol ? "bg-sky-500/10" : ""
                        }`}
                      >
                        <td className="px-3 py-2.5">
                          <div className="font-semibold text-white">{it.name}</div>
                          <div className="font-mono text-[10px] text-slate-400">
                            {it.symbol} · {it.category}
                          </div>
                        </td>
                        <td className="px-2 py-2.5 font-mono text-slate-100">
                          {it.latest_price !== null ? `${it.latest_price} ${it.unit}` : "-"}
                        </td>
                        <td className="px-2 py-2.5">{renderPct(it.pct_1d)}</td>
                        <td className="px-2 py-2.5">
                          {renderPct(it.pct_5d)} / {renderPct(it.pct_20d)}
                        </td>
                        <td className="px-2 py-2.5">
                          <div className="font-mono text-[11px] text-slate-300">
                            {it.pctile_1y ?? "-"}% / <b>{p3 ?? "-"}%</b>
                          </div>
                          <div className="mt-1 h-1.5 w-20 overflow-hidden rounded-full bg-slate-800">
                            <div
                              className={`h-full ${barColor}`}
                              style={{ width: `${p3 ?? 0}%` }}
                            />
                          </div>
                        </td>
                        <td className="px-2 py-2.5 font-mono text-slate-300">
                          {it.basis_rate !== null ? `${it.basis_rate > 0 ? "+" : ""}${it.basis_rate.toFixed(1)}%` : "-"}
                        </td>
                        <td className="px-2 py-2.5">
                          <div className="flex flex-wrap gap-1">
                            {it.signals.length === 0 ? (
                              <span className="text-slate-600">-</span>
                            ) : (
                              it.signals.map((sig) => (
                                <span
                                  key={sig}
                                  className="rounded bg-red-500/15 px-1.5 py-0.5 text-[10px] font-medium text-red-300"
                                >
                                  {sig}
                                </span>
                              ))
                            )}
                          </div>
                        </td>
                        <td className="px-2 py-2.5 font-mono text-slate-300">
                          {it.linked_stock_count}
                        </td>
                      </tr>
                    );
                  })
                )}
              </tbody>
            </table>
          </div>
        </div>

        <div className="flex flex-col gap-4 xl:col-span-5">
          <div className="rounded-xl border border-slate-800 bg-slate-900 p-4">
            <div className="mb-2 flex items-center justify-between gap-2">
              <div>
                <div className="flex items-center gap-1.5 text-sm font-bold text-white">
                  <FlaskConical className="h-4 w-4 text-sky-400" />
                  {seriesData?.commodity.name || "请选择左侧品种或价差"}
                </div>
                <div className="text-[11px] text-slate-400">
                  {seriesData?.commodity.description ||
                    `P20=${seriesData?.percentiles.p20 ?? "-"} / P80=${seriesData?.percentiles.p80 ?? "-"}`}
                </div>
              </div>
              <div className="flex flex-wrap items-center gap-1.5">
                <div className="inline-flex rounded border border-slate-700 bg-slate-950 p-0.5 text-[11px]">
                  {PERIOD_KEYS.map((pk) => (
                    <button
                      key={pk}
                      type="button"
                      onClick={() => setPeriod(pk)}
                      className={`rounded px-1.5 py-0.5 transition ${
                        period === pk ? "bg-sky-600 text-white" : "text-slate-400 hover:text-white"
                      }`}
                    >
                      {PERIOD_LABELS[pk].replace("K", "")}
                    </button>
                  ))}
                </div>
                <select
                  value={rangeMode}
                  onChange={(e) => {
                    const next = e.target.value;
                    setRangeMode(next);
                    if (chartInstanceRef.current && seriesData?.bars) {
                      const sz = computeCommZoomStart(seriesData.bars, next);
                      chartInstanceRef.current.dispatchAction({
                        type: "dataZoom",
                        start: sz,
                        end: 100,
                      });
                    }
                  }}
                  className="rounded border border-slate-700 bg-slate-950 px-2 py-1 text-xs text-slate-200"
                >
                  <option value="125">近半年</option>
                  <option value="250">近 1 年</option>
                  <option value="750">近 3 年</option>
                  <option value="all">全部历史</option>
                </select>
              </div>
            </div>
            <div ref={chartRef} className="h-72 w-full rounded-lg bg-[#0b1222]" />
          </div>

          <div className="rounded-xl border border-slate-800 bg-slate-900 p-4">
            <div className="mb-2 text-xs font-bold text-slate-200">
              关联 A 股龙头（点击直接查看 K 线）
            </div>
            <div className="flex flex-wrap gap-2">
              {!seriesData || seriesData.linked_stocks.length === 0 ? (
                <span className="text-xs text-slate-500">暂无关联 A 股映射</span>
              ) : (
                seriesData.linked_stocks.map((st) => (
                  <button
                    key={`${st.commodity_symbol}-${st.stock_symbol}`}
                    type="button"
                    onClick={() =>
                      onInspectStock({
                        symbol: st.stock_symbol,
                        name: st.stock_name || st.stock_symbol,
                        anchorDate: "",
                        triggerDate: "",
                        offsetDays: 0,
                        volumeRatio: 0,
                        matchedRule: `${seriesData.commodity.name} 关联标的`,
                      })
                    }
                    className="inline-flex items-center gap-1.5 rounded-lg border border-slate-700 bg-slate-950 px-2.5 py-1.5 text-xs text-slate-200 hover:border-sky-500 hover:text-white"
                  >
                    <CandlestickChart className="h-3.5 w-3.5 text-sky-400" />
                    <span>{st.stock_name || st.stock_symbol}</span>
                    <span className="font-mono text-[10px] text-slate-400">
                      ({st.role === "raw_material" ? "成本" : "主营"})
                    </span>
                  </button>
                ))
              )}
            </div>
          </div>
        </div>
      </div>
    </div>
  );
};
