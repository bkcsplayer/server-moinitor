import { useEffect, useRef } from "react";
import * as echarts from "echarts/core";
import { GaugeChart, LineChart, PieChart } from "echarts/charts";
import {
  GridComponent,
  LegendComponent,
  TooltipComponent,
} from "echarts/components";
import { CanvasRenderer } from "echarts/renderers";

echarts.use([
  GaugeChart,
  LineChart,
  PieChart,
  GridComponent,
  LegendComponent,
  TooltipComponent,
  CanvasRenderer,
]);

const TEXT = "#e6edf7";
const MUTED = "#8ba0c0";
const GRID_LINE = "#1b2946";

export function Chart({ option, className = "chart-box" }) {
  const ref = useRef(null);
  const chartRef = useRef(null);

  useEffect(() => {
    const chart = echarts.init(ref.current);
    chartRef.current = chart;
    const onResize = () => chart.resize();
    window.addEventListener("resize", onResize);
    return () => {
      window.removeEventListener("resize", onResize);
      chart.dispose();
    };
  }, []);

  useEffect(() => {
    chartRef.current?.setOption(option, { notMerge: true });
  }, [option]);

  return <div ref={ref} className={className} />;
}

export function gaugeOption(value, color, subtitle = "健康") {
  return {
    series: [
      {
        type: "gauge",
        startAngle: 220,
        endAngle: -40,
        min: 0,
        max: 100,
        radius: "100%",
        pointer: { show: false },
        progress: {
          show: true,
          width: 16,
          roundCap: true,
          itemStyle: { color },
        },
        axisLine: {
          lineStyle: { width: 16, color: [[1, "#0c1526"]] },
        },
        axisTick: { show: false },
        splitLine: { show: false },
        axisLabel: { show: false },
        title: {
          show: true,
          offsetCenter: [0, "58%"],
          color: MUTED,
          fontSize: 13,
        },
        detail: {
          valueAnimation: true,
          formatter: (v) => `${Math.round(v)}`,
          color: TEXT,
          fontSize: 36,
          fontWeight: 700,
          offsetCenter: [0, "8%"],
        },
        data: [{ value, name: subtitle }],
      },
    ],
  };
}

/** Compact sparkline for metric cards (Atlas-style mid column). */
export function sparkOption(points, key, color) {
  const data = (points || []).map((p) => [p.ts * 1000, p[key] ?? 0]);
  return {
    grid: { left: 0, right: 0, top: 4, bottom: 4 },
    xAxis: { type: "time", show: false },
    yAxis: { type: "value", show: false, scale: true },
    series: [
      {
        type: "line",
        showSymbol: false,
        smooth: 0.35,
        lineStyle: { width: 2, color },
        areaStyle: { color, opacity: 0.18 },
        data,
      },
    ],
  };
}

export function ringOption(usedPct, color, label) {
  return {
    series: [
      {
        type: "pie",
        radius: ["68%", "84%"],
        avoidLabelOverlap: false,
        silent: true,
        label: {
          show: true,
          position: "center",
          formatter: () => `${usedPct.toFixed(0)}%\n${label}`,
          color: TEXT,
          fontSize: 18,
          fontWeight: 600,
          lineHeight: 24,
        },
        data: [
          { value: usedPct, itemStyle: { color } },
          { value: Math.max(100 - usedPct, 0), itemStyle: { color: "#0c1526" } },
        ],
      },
    ],
  };
}

function timeAxis() {
  return {
    type: "time",
    axisLine: { lineStyle: { color: GRID_LINE } },
    axisLabel: { color: MUTED, fontSize: 11, hideOverlap: true },
    splitLine: { show: false },
  };
}

export function lineOption(points, series, { unit = "%", max = null } = {}) {
  return {
    grid: { left: 44, right: 12, top: 28, bottom: 24 },
    tooltip: {
      trigger: "axis",
      backgroundColor: "#111a2e",
      borderColor: GRID_LINE,
      textStyle: { color: TEXT, fontSize: 12 },
    },
    legend: {
      show: series.length > 1,
      top: 0,
      right: 0,
      textStyle: { color: MUTED, fontSize: 11 },
      itemWidth: 14,
      itemHeight: 8,
    },
    xAxis: timeAxis(),
    yAxis: {
      type: "value",
      max,
      axisLabel: {
        color: MUTED,
        fontSize: 11,
        formatter: (v) =>
          unit === "bytes" ? shortBytes(v) : `${v}${unit}`,
      },
      splitLine: { lineStyle: { color: GRID_LINE } },
    },
    series: series.map(({ name, key, color, transform }) => ({
      name,
      type: "line",
      showSymbol: false,
      smooth: 0.3,
      lineStyle: { width: 1.8, color },
      areaStyle: { color, opacity: 0.12 },
      emphasis: { disabled: true },
      data: points.map((p) => [
        p.ts * 1000,
        transform ? transform(p[key]) : p[key],
      ]),
    })),
  };
}

function shortBytes(value) {
  let size = Math.max(Number(value) || 0, 0);
  const units = ["B", "K", "M", "G"];
  let idx = 0;
  while (size >= 1024 && idx < units.length - 1) {
    size /= 1024;
    idx += 1;
  }
  return `${size.toFixed(size >= 100 || idx === 0 ? 0 : 1)}${units[idx]}`;
}
