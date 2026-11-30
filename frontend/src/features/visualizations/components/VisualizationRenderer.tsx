import { useMemo } from "react";

import { AreaChart } from "@/features/visualizations/components/AreaChart";
import { BarChart } from "@/features/visualizations/components/BarChart";
import { ChartEmptyState } from "@/features/visualizations/components/ChartEmptyState";
import { ComposedChart } from "@/features/visualizations/components/ComposedChart";
import { DataTableVisualization } from "@/features/visualizations/components/DataTableVisualization";
import { DonutChart } from "@/features/visualizations/components/DonutChart";
import { KPIStatCard } from "@/features/visualizations/components/KPIStatCard";
import { LineChart } from "@/features/visualizations/components/LineChart";
import { PieChart } from "@/features/visualizations/components/PieChart";
import { ScatterChart } from "@/features/visualizations/components/ScatterChart";
import { cellKey, chartRows, distinctValues, hasPlottableValues, type ChartRow, type Row } from "@/features/visualizations/data";
import type { QueryExecutionResult } from "@/types/queryExecution";
import type { VisualizationConfig } from "@/types/visualizations";

/** Draws one configuration from the delivered rows it is given (already filtered, sorted and capped). */
export function VisualizationRenderer({
  config,
  rows,
  result,
  height,
  onSelect,
}: {
  config: VisualizationConfig;
  rows: Row[];
  result: QueryExecutionResult;
  height?: number;
  onSelect?: (row: ChartRow) => void;
}) {
  const plotted = useMemo(() => chartRows(config, rows), [config, rows]);
  // Slice colours follow the category's position in the full delivered result, not its rank after filtering.
  const slots = useMemo(() => {
    const column = config.category_field;
    const order = column ? distinctValues(result.rows, column).map(cellKey) : [];
    return new Map(order.map((key, index) => [key, index]));
  }, [config.category_field, result.rows]);
  const slotOf = (row: ChartRow) => slots.get(cellKey(row.xRaw)) ?? 0;

  if (config.chart_type === "kpi") {
    return (
      <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-3">
        {config.kpis.map((item) => (
          <KPIStatCard key={item.column} item={item} />
        ))}
      </div>
    );
  }
  if (config.chart_type === "table") {
    return <DataTableVisualization columns={config.columns} rows={rows} formatting={config.formatting} pageSize={config.page_size} label={config.title} />;
  }
  if (rows.length === 0) return <ChartEmptyState description="No delivered rows match the local filters. Clear them to see the full result again." />;
  if (!hasPlottableValues(config, plotted)) {
    return <ChartEmptyState description="Every series is hidden or has no values in these rows. Missing values are never drawn as zero." />;
  }
  const props = { rows: plotted, height, onSelect };
  switch (config.chart_type) {
    case "bar":
      return <BarChart config={config} {...props} />;
    case "line":
      return <LineChart config={config} {...props} />;
    case "area":
      return <AreaChart config={config} {...props} />;
    case "composed":
      return <ComposedChart config={config} {...props} />;
    case "pie":
      return <PieChart config={config} slotOf={slotOf} {...props} />;
    case "donut":
      return <DonutChart config={config} slotOf={slotOf} {...props} />;
    case "scatter":
      return <ScatterChart config={config} {...props} />;
  }
}
