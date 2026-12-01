import { CartesianGrid, ResponsiveContainer, Scatter, ScatterChart as RechartsScatterChart, Tooltip, XAxis, YAxis } from "recharts";

import { chartColor } from "@/features/visualizations/colors";
import { ChartTooltipBody } from "@/features/visualizations/components/ChartTooltip";
import { AXIS_TICK, type ChartProps } from "@/features/visualizations/components/chartProps";
import { plotNumber, type ChartRow } from "@/features/visualizations/data";
import { axisFormatter, columnFormat, formatCell, labelText } from "@/features/visualizations/format";
import type { ScatterChartConfig } from "@/types/visualizations";

interface Point {
  x: number;
  y: number;
  row: ChartRow;
}

/**
 * Two measures against each other. It shows an association in the delivered rows only, never a cause; the
 * configuration's note says so beside the chart. Rows missing either value are not plotted.
 */
export function ScatterChart({ config, rows, height = 280 }: ChartProps<ScatterChartConfig>) {
  const xColumn = config.x_axis?.column ?? "";
  const yColumn = config.y_axis?.column ?? config.series[0]?.column ?? "";
  const xSpec = columnFormat(config.formatting, xColumn);
  const ySpec = columnFormat(config.formatting, yColumn);
  const points: Point[] = [];
  for (const row of rows) {
    const x = plotNumber(row.raw[xColumn]);
    const y = plotNumber(row.raw[yColumn]);
    if (x !== null && y !== null) points.push({ x, y, row });
  }
  const label = config.label_column;
  const series = config.series[0];
  return (
    <div style={{ height }} className="w-full">
      <ResponsiveContainer width="100%" height="100%" initialDimension={{ width: 640, height }}>
        <RechartsScatterChart margin={{ top: 8, right: 16, bottom: 4, left: 8 }}>
          <CartesianGrid stroke="var(--color-line)" strokeDasharray="3 3" />
          <XAxis type="number" dataKey="x" name={config.x_axis?.label} tick={AXIS_TICK} tickLine={false} axisLine={{ stroke: "var(--color-line)" }} tickFormatter={axisFormatter(config.formatting, xSpec)} />
          <YAxis type="number" dataKey="y" name={config.y_axis?.label} tick={AXIS_TICK} tickLine={false} axisLine={false} width={72} tickFormatter={axisFormatter(config.formatting, ySpec)} />
          <Tooltip
            cursor={{ strokeDasharray: "3 3" }}
            content={({ active, payload }) => {
              const point = active ? (payload?.[0]?.payload as Point | undefined) : undefined;
              if (!point) return null;
              const heading = label ? labelText(point.row.raw[label], config.formatting, columnFormat(config.formatting, label)) : "Point";
              return (
                <ChartTooltipBody
                  heading={heading}
                  lines={[
                    { id: "x", label: config.x_axis?.label ?? xColumn, value: formatCell(point.row.raw[xColumn], config.formatting, xSpec) },
                    { id: "y", label: config.y_axis?.label ?? yColumn, value: formatCell(point.row.raw[yColumn], config.formatting, ySpec) },
                  ]}
                />
              );
            }}
          />
          <Scatter
            name={series?.label ?? yColumn}
            data={points}
            fill={chartColor(series?.color_index ?? 0)}
            stroke="var(--color-surface)"
            strokeWidth={2}
            isAnimationActive={false}
          />
        </RechartsScatterChart>
      </ResponsiveContainer>
    </div>
  );
}
