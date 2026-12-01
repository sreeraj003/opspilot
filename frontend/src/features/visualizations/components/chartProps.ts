import type { ChartRow } from "@/features/visualizations/data";
import type { VisualizationConfig } from "@/types/visualizations";

export interface ChartProps<C extends VisualizationConfig = VisualizationConfig> {
  config: C;
  rows: ChartRow[];
  /** Plot height in pixels. */
  height?: number;
  /** Called with the selected category or period (a click on a bar, point or slice) to offer a drill-down. */
  onSelect?: (row: ChartRow) => void;
}

export const AXIS_TICK = { fontSize: 12, fill: "var(--color-fg-muted)" };
export const MAX_TICK_LABEL = 14;

export function shortLabel(text: string, max = MAX_TICK_LABEL): string {
  return text.length > max ? `${text.slice(0, max - 1)}…` : text;
}
