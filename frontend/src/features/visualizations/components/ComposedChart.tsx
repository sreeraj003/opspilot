import { CartesianChart } from "@/features/visualizations/components/CartesianChart";
import type { ChartProps } from "@/features/visualizations/components/chartProps";
import type { ComposedChartConfig } from "@/types/visualizations";

/** Bars and lines for measures on the same scale, on one shared value axis. */
export function ComposedChart(props: ChartProps<ComposedChartConfig>) {
  return <CartesianChart {...props} />;
}
