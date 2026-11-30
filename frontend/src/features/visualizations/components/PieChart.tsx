import { Cell, Pie, PieChart as RechartsPieChart, ResponsiveContainer, Tooltip } from "recharts";

import { ChartTooltipBody } from "@/features/visualizations/components/ChartTooltip";
import type { ChartProps } from "@/features/visualizations/components/chartProps";
import { chartColor } from "@/features/visualizations/colors";
import type { ChartRow } from "@/features/visualizations/data";
import { columnFormat, formatCell, labelText } from "@/features/visualizations/format";
import type { DonutChartConfig, PieChartConfig } from "@/types/visualizations";

export interface SliceProps<C extends PieChartConfig | DonutChartConfig> extends ChartProps<C> {
  /** Fixed colour slot of each category (by delivered order), so a local filter never repaints a slice. */
  slotOf: (row: ChartRow) => number;
}

/**
 * Shares of a whole. The server offers a pie or donut only for a complete result with a few non-negative,
 * uniquely labelled categories; rows without a value are left out of the slices, never counted as zero.
 */
export function SliceChart<C extends PieChartConfig | DonutChartConfig>({ config, rows, height = 280, onSelect, slotOf }: SliceProps<C>) {
  const measure = config.series[0];
  const category = columnFormat(config.formatting, config.category_field ?? "");
  const slices = measure ? rows.filter((row) => (row.values[measure.column] ?? null) !== null) : [];
  const inner = config.chart_type === "donut" ? `${config.inner_radius_percent}%` : 0;
  return (
    <div style={{ height }} className="w-full">
      <ResponsiveContainer width="100%" height="100%" initialDimension={{ width: 640, height }}>
        <RechartsPieChart margin={{ top: 4, right: 4, bottom: 4, left: 4 }}>
          <Pie
            data={slices}
            dataKey={(row: ChartRow) => (measure ? row.values[measure.column] : null)}
            nameKey="x"
            innerRadius={inner}
            outerRadius="85%"
            stroke="var(--color-surface)"
            strokeWidth={2}
            isAnimationActive={false}
            cursor={onSelect ? "pointer" : undefined}
            onClick={(data: { payload?: ChartRow }) => {
              if (data?.payload && onSelect) onSelect(data.payload);
            }}
          >
            {slices.map((row) => (
              <Cell key={row.key} fill={chartColor(slotOf(row))} />
            ))}
          </Pie>
          <Tooltip
            content={({ active, payload }) => {
              const row = active ? (payload?.[0]?.payload as ChartRow | undefined) : undefined;
              if (!row || !measure) return null;
              return (
                <ChartTooltipBody
                  heading={labelText(row.xRaw, config.formatting, category)}
                  lines={[
                    {
                      id: measure.column,
                      label: measure.label,
                      slot: slotOf(row),
                      value: formatCell(row.raw[measure.column], config.formatting, columnFormat(config.formatting, measure.column)),
                    },
                  ]}
                  hint={onSelect ? "Click to drill down" : undefined}
                />
              );
            }}
          />
        </RechartsPieChart>
      </ResponsiveContainer>
    </div>
  );
}

export function PieChart(props: SliceProps<PieChartConfig>) {
  return <SliceChart {...props} />;
}
