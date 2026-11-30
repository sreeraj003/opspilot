import type { ChartType } from "@/types/visualizations";

export const CHART_TYPE_LABEL: Record<ChartType, string> = {
  bar: "Bar chart",
  line: "Line chart",
  area: "Area chart",
  pie: "Pie chart",
  donut: "Donut chart",
  scatter: "Scatter plot",
  composed: "Bars and lines",
  table: "Table",
  kpi: "Key figures",
};
