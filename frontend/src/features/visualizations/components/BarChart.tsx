import { CartesianChart } from "@/features/visualizations/components/CartesianChart";
import type { ChartProps } from "@/features/visualizations/components/chartProps";
import type { BarChartConfig } from "@/types/visualizations";

/** Vertical or horizontal bars (horizontal for many or long category labels), sorted as configured. */
export function BarChart(props: ChartProps<BarChartConfig>) {
  return <CartesianChart {...props} />;
}
