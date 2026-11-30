import { Bar, BarChart, CartesianGrid, Line, LineChart, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";

import { axisFormatter, chartPoints, type ChartPoint } from "@/features/answers/chartData";
import type { BusinessAnswer } from "@/types/answers";
import type { QueryExecutionResult } from "@/types/queryExecution";

const AXIS = { fontSize: 12, fill: "var(--color-fg-muted)" };

function ExactTooltip({ active, payload, column }: { active?: boolean; payload?: { payload: ChartPoint }[]; column: string }) {
  const point = active ? payload?.[0]?.payload : undefined;
  if (!point) return null;
  return (
    <div className="rounded-md border border-line bg-surface px-2.5 py-1.5 text-xs shadow-card">
      <p className="font-medium text-fg">{point.x}</p>
      <p className="text-fg-muted">
        <span className="font-mono">{column}</span>: <span className="tabular-nums text-fg">{point.exact ?? "no value"}</span>
      </p>
    </div>
  );
}

/** Plots the actual delivered rows for the backend's chart suggestion; renders nothing when no chart fits. */
export function AnswerChart({ answer, result }: { answer: BusinessAnswer; result: QueryExecutionResult }) {
  const chart = answer.chart;
  const points = chartPoints(result, chart);
  if (!chart || !points) return null;
  const currency = answer.metrics.some((metric) => metric.source_column === chart.y_column && metric.formatting_type === "currency");
  const tick = axisFormatter(answer.formatting, currency);
  const common = {
    data: points,
    margin: { top: 8, right: 16, bottom: 4, left: 8 },
  };
  const axes = (
    <>
      <CartesianGrid stroke="var(--color-line)" strokeDasharray="3 3" vertical={false} />
      <XAxis dataKey="x" tick={AXIS} tickLine={false} axisLine={{ stroke: "var(--color-line)" }} minTickGap={12} />
      <YAxis tick={AXIS} tickLine={false} axisLine={false} width={72} tickFormatter={tick} />
      <Tooltip content={<ExactTooltip column={chart.y_column} />} cursor={{ fill: "var(--color-surface-muted)" }} />
    </>
  );
  return (
    <figure className="space-y-2" aria-label={`Chart of ${chart.y_column} by ${chart.x_column}`} data-chart-type={chart.chart_type}>
      <figcaption className="text-sm text-fg-muted">
        <span className="font-mono">{chart.y_column}</span> by <span className="font-mono">{chart.x_column}</span>, from the {points.length}
        {" "}delivered {points.length === 1 ? "row" : "rows"}
        {result.rows.length > points.length ? ` (first ${points.length} of ${result.rows.length})` : ""}.
      </figcaption>
      <div className="h-64 w-full">
        <ResponsiveContainer width="100%" height="100%" initialDimension={{ width: 600, height: 256 }}>
          {chart.chart_type === "line" ? (
            <LineChart {...common}>
              {axes}
              <Line type="monotone" dataKey="y" stroke="var(--color-accent)" strokeWidth={2} dot={{ r: 3 }} connectNulls={false} isAnimationActive={false} />
            </LineChart>
          ) : (
            <BarChart {...common}>
              {axes}
              <Bar dataKey="y" fill="var(--color-accent)" radius={[3, 3, 0, 0]} isAnimationActive={false} />
            </BarChart>
          )}
        </ResponsiveContainer>
      </div>
    </figure>
  );
}
