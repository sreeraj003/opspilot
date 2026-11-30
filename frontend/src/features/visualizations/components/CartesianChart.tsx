import {
  Area,
  Bar,
  CartesianGrid,
  ComposedChart as RechartsComposedChart,
  Line,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from "recharts";

import { chartColor } from "@/features/visualizations/colors";
import { ChartTooltipBody } from "@/features/visualizations/components/ChartTooltip";
import { AXIS_TICK, shortLabel, type ChartProps } from "@/features/visualizations/components/chartProps";
import { visibleSeries, type ChartRow } from "@/features/visualizations/data";
import { axisFormatter, columnFormat, formatCell, labelText } from "@/features/visualizations/format";
import type { AreaChartConfig, BarChartConfig, ComposedChartConfig, LineChartConfig, SeriesSpec } from "@/types/visualizations";

type CartesianConfig = BarChartConfig | LineChartConfig | AreaChartConfig | ComposedChartConfig;

function seriesKind(config: CartesianConfig, series: SeriesSpec): "bar" | "line" | "area" {
  if (config.chart_type === "bar") return "bar";
  if (config.chart_type === "line") return "line";
  if (config.chart_type === "area") return "area";
  return series.kind === "bar" ? "bar" : series.kind === "area" ? "area" : "line";
}

/**
 * Bar, line, area and composed charts share one value axis (never a second y-scale: measures on different
 * scales are separate charts). Missing values are gaps, never zeros. Marks follow the series' fixed colour slot.
 */
export function CartesianChart({ config, rows, height = 280, onSelect }: ChartProps<CartesianConfig>) {
  const series = visibleSeries(config);
  const xSpec = columnFormat(config.formatting, config.x_axis?.column ?? "");
  const ySpec = columnFormat(config.formatting, config.y_axis?.column ?? series[0]?.column ?? "");
  const valueTick = axisFormatter(config.formatting, ySpec);
  const horizontal = config.chart_type === "bar" && config.orientation === "horizontal";
  const stacked = config.chart_type === "area" && config.stacked;
  const tickLabel = (value: unknown) => {
    const row = rows.find((entry) => entry.x === value);
    return shortLabel(row ? labelText(row.xRaw, config.formatting, xSpec) : String(value));
  };
  const dots = rows.length <= 31;

  const categoryAxis = horizontal ? (
    <YAxis type="category" dataKey="x" tick={AXIS_TICK} tickLine={false} axisLine={false} width={112} tickFormatter={tickLabel} interval={0} />
  ) : (
    <XAxis dataKey="x" tick={AXIS_TICK} tickLine={false} axisLine={{ stroke: "var(--color-line)" }} minTickGap={12} tickFormatter={tickLabel} />
  );
  const valueAxis = horizontal ? (
    <XAxis type="number" tick={AXIS_TICK} tickLine={false} axisLine={false} tickFormatter={valueTick} />
  ) : (
    <YAxis tick={AXIS_TICK} tickLine={false} axisLine={false} width={72} tickFormatter={valueTick} />
  );

  const select = (row: ChartRow | undefined) => {
    if (row && onSelect) onSelect(row);
  };

  return (
    <div style={{ height }} className="w-full">
      <ResponsiveContainer width="100%" height="100%" initialDimension={{ width: 640, height }}>
        <RechartsComposedChart
          data={rows}
          layout={horizontal ? "vertical" : "horizontal"}
          margin={{ top: 8, right: 16, bottom: 4, left: 8 }}
          barGap={2}
          barCategoryGap="20%"
          onClick={(state) => {
            const index = state?.activeTooltipIndex;
            if (index !== null && index !== undefined && config.chart_type !== "bar") select(rows[Number(index)]);
          }}
        >
          <CartesianGrid stroke="var(--color-line)" strokeDasharray="3 3" vertical={horizontal} horizontal={!horizontal} />
          {categoryAxis}
          {valueAxis}
          <Tooltip
            cursor={{ fill: "var(--color-surface-muted)", stroke: "var(--color-line-strong, var(--color-line))" }}
            content={({ active, payload }) => {
              const row = active ? (payload?.[0]?.payload as ChartRow | undefined) : undefined;
              if (!row) return null;
              return (
                <ChartTooltipBody
                  heading={labelText(row.xRaw, config.formatting, xSpec)}
                  lines={series.map((entry) => ({
                    id: entry.column,
                    label: entry.label,
                    slot: entry.color_index,
                    value: formatCell(row.raw[entry.column], config.formatting, columnFormat(config.formatting, entry.column)),
                  }))}
                  hint={onSelect ? "Click to drill down" : undefined}
                />
              );
            }}
          />
          {series.map((entry) => {
            const color = chartColor(entry.color_index);
            const dataKey = (row: ChartRow) => row.values[entry.column];
            const kind = seriesKind(config, entry);
            if (kind === "bar") {
              return (
                <Bar
                  key={entry.column}
                  name={entry.label}
                  dataKey={dataKey}
                  fill={color}
                  stroke="var(--color-surface)"
                  strokeWidth={1}
                  radius={horizontal ? [0, 4, 4, 0] : [4, 4, 0, 0]}
                  maxBarSize={48}
                  isAnimationActive={false}
                  cursor={onSelect ? "pointer" : undefined}
                  onClick={(data: { payload?: ChartRow }) => select(data?.payload)}
                />
              );
            }
            if (kind === "area") {
              return (
                <Area
                  key={entry.column}
                  name={entry.label}
                  type="linear"
                  dataKey={dataKey}
                  stroke={color}
                  strokeWidth={2}
                  fill={color}
                  fillOpacity={0.18}
                  stackId={stacked ? "stack" : undefined}
                  connectNulls={false}
                  dot={false}
                  activeDot={{ r: 5, stroke: "var(--color-surface)", strokeWidth: 2 }}
                  isAnimationActive={false}
                />
              );
            }
            return (
              <Line
                key={entry.column}
                name={entry.label}
                type="linear"
                dataKey={dataKey}
                stroke={color}
                strokeWidth={2}
                dot={dots ? { r: 4, fill: color, stroke: "var(--color-surface)", strokeWidth: 2 } : false}
                activeDot={{ r: 5, stroke: "var(--color-surface)", strokeWidth: 2 }}
                connectNulls={false}
                isAnimationActive={false}
              />
            );
          })}
        </RechartsComposedChart>
      </ResponsiveContainer>
    </div>
  );
}
