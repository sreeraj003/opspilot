import { CartesianChart } from "@/features/visualizations/components/CartesianChart";
import type { ChartProps } from "@/features/visualizations/components/chartProps";
import type { LineChartConfig } from "@/types/visualizations";

/** A trend over ordered periods; missing periods stay gaps. */
export function LineChart(props: ChartProps<LineChartConfig>) {
  return <CartesianChart {...props} />;
}
