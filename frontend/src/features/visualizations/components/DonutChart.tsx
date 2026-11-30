import { SliceChart, type SliceProps } from "@/features/visualizations/components/PieChart";
import type { DonutChartConfig } from "@/types/visualizations";

/** A pie with a hole: the same share-of-whole rules, easier to compare slice lengths. */
export function DonutChart(props: SliceProps<DonutChartConfig>) {
  return <SliceChart {...props} />;
}
