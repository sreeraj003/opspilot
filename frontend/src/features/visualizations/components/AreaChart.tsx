import { CartesianChart } from "@/features/visualizations/components/CartesianChart";
import type { ChartProps } from "@/features/visualizations/components/chartProps";
import type { AreaChartConfig } from "@/types/visualizations";

/** Cumulative or stacked volume over time; the server allows it only for non-negative values. */
export function AreaChart(props: ChartProps<AreaChartConfig>) {
  return <CartesianChart {...props} />;
}
