/**
 * Module 15: visualizations. A configuration names result columns and presentation choices only; the browser
 * plots the rows the server delivers for the same execution. Nothing here is a data source or an authorization.
 */

export type ChartType = "bar" | "line" | "area" | "pie" | "donut" | "scatter" | "composed" | "table" | "kpi";
export type ValueFormat = "currency" | "percentage" | "integer" | "decimal" | "count" | "date" | "datetime" | "text";
export type AxisScale = "category" | "time" | "number";
export type SeriesKind = "bar" | "line" | "area" | "point" | "slice";

export interface ColumnFormat {
  column: string;
  format: ValueFormat;
  decimals: number | null;
}

export interface FormattingSpec {
  locale: string;
  currency: string | null;
  timezone: string;
  columns: ColumnFormat[];
}

export interface AxisSpec {
  column: string;
  label: string;
  scale: AxisScale;
  format: ValueFormat;
}

export interface SeriesSpec {
  column: string;
  label: string;
  kind: SeriesKind;
  color_index: number;
  hidden: boolean;
}

export interface LegendSpec {
  show: boolean;
  position: "top" | "bottom" | "right";
}

export interface SortingSpec {
  column: string;
  direction: "asc" | "desc";
}

export type FilterScalar = string | number | boolean;

/** Applied in the browser to the delivered rows only; it never changes the database query. */
export interface LocalFilter {
  column: string;
  operator: "in" | "between";
  values: FilterScalar[];
  scope: "local";
}

export interface VisualizationMetadata {
  source: "execution_result";
  row_count: number;
  rows_plotted: number;
  result_complete: boolean;
  truncation_notice: string | null;
  reason: string;
  primary: boolean;
  rank: number;
  alternatives: ChartType[];
  notes: string[];
  data_as_of: string | null;
  generated_at: string;
  limits: { max_chart_points: number; max_categories: number; max_series: number; table_page_size: number };
}

export interface KPIItem {
  column: string;
  label: string;
  /** The exact cell text the server read from the result. */
  value: string | null;
  display: string;
  format: ValueFormat;
}

interface BaseConfig {
  config_version: 1;
  visualization_id: string;
  execution_id: string;
  answer_id: string | null;
  title: string;
  description: string | null;
  x_axis: AxisSpec | null;
  y_axis: AxisSpec | null;
  series: SeriesSpec[];
  category_field: string | null;
  aggregation_label: string | null;
  formatting: FormattingSpec;
  legend: LegendSpec;
  tooltip: { fields: string[] };
  sorting: SortingSpec | null;
  filters: LocalFilter[];
  metadata: VisualizationMetadata;
}

export interface BarChartConfig extends BaseConfig {
  chart_type: "bar";
  orientation: "vertical" | "horizontal";
}
export interface LineChartConfig extends BaseConfig {
  chart_type: "line";
}
export interface AreaChartConfig extends BaseConfig {
  chart_type: "area";
  stacked: boolean;
}
export interface PieChartConfig extends BaseConfig {
  chart_type: "pie";
}
export interface DonutChartConfig extends BaseConfig {
  chart_type: "donut";
  inner_radius_percent: number;
}
export interface ScatterChartConfig extends BaseConfig {
  chart_type: "scatter";
  label_column: string | null;
}
export interface ComposedChartConfig extends BaseConfig {
  chart_type: "composed";
}
export interface TableVisualizationConfig extends BaseConfig {
  chart_type: "table";
  columns: string[];
  page_size: number;
}
export interface KPIConfig extends BaseConfig {
  chart_type: "kpi";
  kpis: KPIItem[];
}

export type VisualizationConfig =
  | BarChartConfig
  | LineChartConfig
  | AreaChartConfig
  | PieChartConfig
  | DonutChartConfig
  | ScatterChartConfig
  | ComposedChartConfig
  | TableVisualizationConfig
  | KPIConfig;

export interface VisualizationSet {
  execution_id: string;
  answer_id: string | null;
  status: "ready" | "table_only" | "empty";
  message: string | null;
  visualizations: VisualizationConfig[];
  row_count: number;
  result_complete: boolean;
  truncation_notice: string | null;
  export_allowed: boolean;
  generated_at: string;
}

export interface SavedVisualizationSummary {
  visualization_id: string;
  execution_id: string;
  answer_id: string | null;
  chart_type: ChartType;
  title: string;
  created_at: string;
  updated_at: string;
}

export interface SavedVisualizationView extends SavedVisualizationSummary {
  delivery: "delivered" | "withheld";
  delivery_message: string | null;
  config: VisualizationConfig | null;
  data_notice: string;
  data_as_of: string | null;
}

export interface VisualizationList {
  execution_id: string;
  items: SavedVisualizationSummary[];
  max_saved: number;
}

export interface UpdateVisualizationRequest {
  title?: string;
  description?: string;
  chart_type?: ChartType;
  sorting?: SortingSpec;
  clear_sorting?: boolean;
  filters?: LocalFilter[];
  legend?: LegendSpec;
  hidden_series?: string[];
}

export interface DrillDownRequest {
  execution_id: string;
  column: string;
  value: FilterScalar;
  breakdown?: string | null;
}

export interface DrillDownSelection {
  column: string;
  value: string;
  label: string;
  kind: "time" | "category";
}

export interface BreakdownOption {
  id: string;
  label: string;
}

export interface DrillDownOptions {
  execution_id: string;
  selection: DrillDownSelection;
  breakdowns: BreakdownOption[];
  suggested_question: string;
  notice: string;
}

export interface DrillDownView {
  intent_id: string;
  schema_source_id: string;
  source_execution_id: string;
  question: string;
  explanation: string;
  selection: DrillDownSelection;
  breakdown: BreakdownOption | null;
  requires_new_query: true;
  notice: string;
}
