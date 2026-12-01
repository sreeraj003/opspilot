import { Bar, CartesianGrid, ComposedChart, Line, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";

import { formatMetric } from "@/features/admin/format";
import { chartColor } from "@/features/visualizations/colors";
import { ChartTooltipBody } from "@/features/visualizations/components/ChartTooltip";
import { AXIS_TICK } from "@/features/visualizations/components/chartProps";
import type { Timeseries } from "@/types/admin";

function bucketLabel(value: string, interval: Timeseries["interval"]): string {
  const date = new Date(value);
  return new Intl.DateTimeFormat(undefined, interval === "hour" ? { hour: "2-digit", minute: "2-digit", day: "numeric" } : { month: "short", day: "numeric" }).format(date);
}

/**
 * One usage metric over time. Counts are bars; averages are a line. A bucket where nothing could be measured is a
 * gap (null), never a zero.
 */
export function UsageChart({ series, height = 260 }: { series: Timeseries; height?: number }) {
  const rows = series.points.map((point) => ({ x: point.bucket_start, value: point.value }));
  const average = series.unit === "ms";
  return (
    <div style={{ height }} className="w-full">
      <ResponsiveContainer width="100%" height="100%" initialDimension={{ width: 640, height }}>
        <ComposedChart data={rows} margin={{ top: 8, right: 16, bottom: 4, left: 8 }}>
          <CartesianGrid stroke="var(--color-line)" strokeDasharray="3 3" vertical={false} />
          <XAxis
            dataKey="x"
            tick={AXIS_TICK}
            tickLine={false}
            axisLine={{ stroke: "var(--color-line)" }}
            minTickGap={16}
            tickFormatter={(value: string) => bucketLabel(value, series.interval)}
          />
          <YAxis tick={AXIS_TICK} tickLine={false} axisLine={false} width={56} allowDecimals={average} />
          <Tooltip
            cursor={{ fill: "var(--color-surface-muted)" }}
            content={({ active, payload }) => {
              const row = active ? (payload?.[0]?.payload as { x: string; value: number | null } | undefined) : undefined;
              if (!row) return null;
              return <ChartTooltipBody heading={bucketLabel(row.x, series.interval)} lines={[{ id: "v", label: series.unit, value: formatMetric(row.value, series.unit), slot: 0 }]} />;
            }}
          />
          {average ? (
            <Line type="monotone" dataKey="value" stroke={chartColor(0)} strokeWidth={2} dot={rows.length <= 31} connectNulls={false} isAnimationActive={false} />
          ) : (
            <Bar dataKey="value" fill={chartColor(0)} radius={[3, 3, 0, 0]} isAnimationActive={false} />
          )}
        </ComposedChart>
      </ResponsiveContainer>
    </div>
  );
}
