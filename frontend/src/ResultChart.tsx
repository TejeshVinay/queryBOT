import { useEffect, useRef, useState } from "react";
import { init, use, type EChartsCoreOption } from "echarts/core";
import { BarChart, LineChart, ScatterChart, HeatmapChart } from "echarts/charts";
import { GridComponent, TooltipComponent, VisualMapComponent } from "echarts/components";
import { CanvasRenderer } from "echarts/renderers";

use([BarChart, LineChart, ScatterChart, HeatmapChart, GridComponent, TooltipComponent, VisualMapComponent, CanvasRenderer]);

export default function ResultChart({ columns, rows }: { columns: string[]; rows: unknown[][] }) {
  const [mode, setMode] = useState("bar");
  const [metric, setMetric] = useState(-1);
  const [dimension, setDimension] = useState(-1);
  const target = useRef<HTMLDivElement>(null);
  const chart = useRef<ReturnType<typeof init> | null>(null);
  const numeric = columns.flatMap((_, i) => rows.some(row => typeof row[i] === "number" && Number.isFinite(row[i])) ? [i] : []);
  const value = numeric.includes(metric) ? metric : numeric[0];
  const second = numeric.includes(dimension) && dimension !== value ? dimension : numeric.find(i => i !== value);
  const twoAxes = mode === "scatter" || mode === "heatmap";

  useEffect(() => {
    const node = target.current;
    if (!node) return;
    const instance = init(node);
    chart.current = instance;
    const resize = new ResizeObserver(() => instance.resize());
    resize.observe(node);
    return () => { resize.disconnect(); instance.dispose(); chart.current = null; };
  }, []);

  useEffect(() => {
    const instance = chart.current;
    if (!instance || value == null) return;
    const points = rows.slice(0, 500).flatMap((row, i) => typeof row[value] === "number" && Number.isFinite(row[value]) ?
      [{ label: dimension < 0 ? `Row ${i + 1}` : String(row[dimension] ?? "Missing"), value: row[value] as number, other: second == null ? null : row[second] }] : []);
    const ink = getComputedStyle(target.current!).getPropertyValue("--muted").trim();
    const line = getComputedStyle(target.current!).getPropertyValue("--line").trim();
    const opts: EChartsCoreOption = {
      animation: false, color: ["#D92235"], textStyle: { color: ink }, tooltip: { renderMode: "richText", trigger: "item", confine: true },
      grid: { top: 18, bottom: mode === "heatmap" ? 64 : 30, left: 60, right: 22 },
    };
    const axis = { axisLabel: { color: ink }, splitLine: { lineStyle: { color: line } } };
    if (mode === "histogram") {
      const values = points.map(point => point.value);
      const minimum = Math.min(...values), maximum = Math.max(...values);
      const width = (maximum - minimum) / 10 || 1;
      const counts = Array<number>(minimum === maximum ? 1 : 10).fill(0);
      values.forEach(n => counts[Math.min(counts.length - 1, Math.floor((n - minimum) / width))]++);
      opts.xAxis = { ...axis, type: "category", data: counts.map((_, i) => Number((minimum + i * width).toPrecision(5)).toString()) };
      opts.yAxis = { ...axis, type: "value", minInterval: 1 }; opts.series = [{ type: "bar", data: counts, barCategoryGap: "0%" }];
    } else if (twoAxes) {
      const pairs = points.flatMap(point => typeof point.other === "number" && Number.isFinite(point.other) ? [[point.other, point.value]] : []);
      opts.xAxis = { ...axis, type: "value" }; opts.yAxis = { ...axis, type: "value" };
      if (mode === "scatter") opts.series = [{ type: "scatter", data: pairs, symbolSize: 7 }];
      else {
        const x = [...new Set(pairs.map(pair => pair[0]))].sort((a, b) => a - b).slice(0, 24);
        const y = [...new Set(pairs.map(pair => pair[1]))].sort((a, b) => a - b).slice(0, 24);
        const counts = new Map<string, [number, number, number]>();
        pairs.forEach(([horizontal, vertical]) => { const i = x.indexOf(horizontal), j = y.indexOf(vertical); if (i < 0 || j < 0) return; const key = `${i}:${j}`; counts.set(key, [i, j, (counts.get(key)?.[2] ?? 0) + 1]); });
        const data = [...counts.values()];
        opts.xAxis = { ...axis, type: "category", data: x }; opts.yAxis = { ...axis, type: "category", data: y };
        opts.visualMap = { min: 0, max: Math.max(1, ...data.map(point => point[2])), orient: "horizontal", left: "center", bottom: 0, textStyle: { color: ink }, inRange: { color: ["#fff0f1", "#b91c2c"] } };
        opts.series = [{ type: "heatmap", data }];
      }
    } else {
      const shown = points.slice(0, 30);
      opts.xAxis = { ...axis, type: "category", data: shown.map(point => point.label), axisLabel: { color: ink, width: 64, overflow: "truncate" } };
      opts.yAxis = { ...axis, type: "value" }; opts.series = [{ type: mode, data: shown.map(point => point.value) }];
    }
    instance.setOption(opts, true);
  }, [columns, rows, value, dimension, second, mode, twoAxes]);

  if (value == null) return null;
  return <>
    <div className="module-actions chart-controls">
      <label>Chart type <select value={mode} onChange={e => { setMode(e.target.value); setDimension(-1); }}>
        <option value="bar">Bar</option><option value="line">Line</option><option value="histogram">Histogram</option>
        <option value="scatter" disabled={numeric.length < 2}>Scatter</option><option value="heatmap" disabled={numeric.length < 2}>Heatmap</option>
      </select></label>
      <label>{twoAxes ? "Y column" : "Value column"} <select value={value} onChange={e => setMetric(Number(e.target.value))}>{numeric.map(i => <option value={i} key={i}>{columns[i]}</option>)}</select></label>
      {mode !== "histogram" && <label>{twoAxes ? "X column" : "Label column"} <select value={twoAxes ? second : dimension} onChange={e => setDimension(Number(e.target.value))}>
        {!twoAxes && <option value={-1}>Row number</option>}{(twoAxes ? numeric.filter(i => i !== value) : columns.map((_, i) => i)).map(i => <option value={i} key={i}>{columns[i]}</option>)}
      </select></label>}
    </div>
    <p className="quiet chart-note">Based on up to {(mode === "bar" || mode === "line") ? 30 : 500} loaded rows with numerical data.{mode === "heatmap" && " Showing counts for up to 24 distinct values per axis."} Exact values are in the Table view.</p>
    <div ref={target} className="chart-canvas" role="img" aria-label={`${mode} chart for ${columns[value]}`} />
    <button type="button" onClick={() => {
      const href = chart.current?.getDataURL({ type: "png", pixelRatio: 2, backgroundColor: getComputedStyle(target.current!).getPropertyValue("--canvas").trim() });
      if (!href) return;
      const link = document.createElement("a"); link.href = href; link.download = "query-chart.png"; link.click();
    }}>Download chart PNG</button>
  </>;
}
