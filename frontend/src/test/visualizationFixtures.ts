import { SCHEMA_ID } from "@/test/schemaFixtures";
import { EXECUTION_ID, makeExecution } from "@/test/queryExecutionFixtures";
import type { QueryExecutionResult } from "@/types/queryExecution";
import type {
  BarChartConfig,
  DrillDownOptions,
  DrillDownView,
  FormattingSpec,
  KPIConfig,
  LineChartConfig,
  SavedVisualizationView,
  VisualizationList,
  VisualizationMetadata,
  VisualizationSet,
} from "@/types/visualizations";

export const VISUALIZATION_ID = "15151515-1515-4515-8515-151515151515";
export const SAVED_ID = "16161616-1616-4616-8616-161616161616";
export const DRILL_INTENT_ID = "17171717-1717-4717-8717-171717171717";

export const FORMATTING: FormattingSpec = {
  locale: "en-US",
  currency: null,
  timezone: "UTC",
  columns: [
    { column: "region", format: "text", decimals: null },
    { column: "revenue", format: "decimal", decimals: 2 },
    { column: "orders", format: "count", decimals: 0 },
  ],
};

export function makeRegionResult(overrides: Partial<QueryExecutionResult> = {}): QueryExecutionResult {
  return makeExecution({
    columns: [
      { name: "region", data_type: "string", nullable: false, timezone: null, type_source: "inferred" },
      { name: "revenue", data_type: "decimal", nullable: true, timezone: null, type_source: "inferred" },
      { name: "orders", data_type: "integer", nullable: false, timezone: null, type_source: "inferred" },
    ],
    rows: [
      { region: "Kerala", revenue: "125000.50", orders: 40 },
      { region: "Goa", revenue: "42000", orders: 22 },
      { region: "Delhi", revenue: null, orders: 9 },
    ],
    row_count: 3,
    rows_received: 3,
    rows_returned: 3,
    ...overrides,
  });
}

export function makeMetadata(overrides: Partial<VisualizationMetadata> = {}): VisualizationMetadata {
  return {
    source: "execution_result",
    row_count: 3,
    rows_plotted: 3,
    result_complete: true,
    truncation_notice: null,
    reason: "Compares revenue across regions.",
    primary: true,
    rank: 0,
    alternatives: ["donut", "table"],
    notes: [],
    data_as_of: "2026-11-27T10:01:01Z",
    generated_at: "2026-11-27T10:02:00Z",
    limits: { max_chart_points: 500, max_categories: 50, max_series: 6, table_page_size: 50 },
    ...overrides,
  };
}

export function makeBarConfig(overrides: Partial<BarChartConfig> = {}): BarChartConfig {
  return {
    config_version: 1,
    visualization_id: VISUALIZATION_ID,
    execution_id: EXECUTION_ID,
    answer_id: null,
    chart_type: "bar",
    orientation: "vertical",
    title: "Revenue by region",
    description: null,
    x_axis: { column: "region", label: "Region", scale: "category", format: "text" },
    y_axis: { column: "revenue", label: "Revenue", scale: "number", format: "decimal" },
    series: [{ column: "revenue", label: "Revenue", kind: "bar", color_index: 0, hidden: false }],
    category_field: null,
    aggregation_label: null,
    formatting: FORMATTING,
    legend: { show: false, position: "bottom" },
    tooltip: { fields: ["region", "revenue"] },
    sorting: { column: "revenue", direction: "desc" },
    filters: [],
    metadata: makeMetadata(),
    ...overrides,
  };
}

export function makeTwoSeriesConfig(): BarChartConfig {
  return makeBarConfig({
    title: "Revenue and orders by region",
    series: [
      { column: "revenue", label: "Revenue", kind: "bar", color_index: 0, hidden: false },
      { column: "orders", label: "Orders", kind: "bar", color_index: 1, hidden: false },
    ],
    legend: { show: true, position: "bottom" },
  });
}

export function makeLineConfig(overrides: Partial<LineChartConfig> = {}): LineChartConfig {
  return {
    ...makeBarConfig(),
    chart_type: "line",
    title: "Revenue by month",
    x_axis: { column: "month", label: "Month", scale: "time", format: "text" },
    series: [{ column: "revenue", label: "Revenue", kind: "line", color_index: 0, hidden: false }],
    sorting: { column: "month", direction: "asc" },
    formatting: { ...FORMATTING, columns: [{ column: "month", format: "text", decimals: null }, { column: "revenue", format: "decimal", decimals: 2 }] },
    metadata: makeMetadata({ alternatives: ["area", "bar", "table"], reason: "Shows how revenue changes over time." }),
    ...overrides,
  } as LineChartConfig;
}

export function makeKpiConfig(): KPIConfig {
  return {
    ...makeBarConfig(),
    chart_type: "kpi",
    visualization_id: "18181818-1818-4818-8818-181818181818",
    title: "Key figures",
    x_axis: null,
    y_axis: null,
    sorting: null,
    kpis: [{ column: "revenue", label: "Revenue", value: "125000.50", display: "125,000.50", format: "decimal" }],
    metadata: makeMetadata({ alternatives: [], reason: "A single row is shown as key figures." }),
  } as KPIConfig;
}

export function makeVisualizationSet(overrides: Partial<VisualizationSet> = {}): VisualizationSet {
  return {
    execution_id: EXECUTION_ID,
    answer_id: null,
    status: "ready",
    message: null,
    visualizations: [makeBarConfig()],
    row_count: 3,
    result_complete: true,
    truncation_notice: null,
    export_allowed: false,
    generated_at: "2026-11-27T10:02:00Z",
    ...overrides,
  };
}

export function makeSavedList(items: VisualizationList["items"] = []): VisualizationList {
  return { execution_id: EXECUTION_ID, items, max_saved: 20 };
}

export function makeSavedView(overrides: Partial<SavedVisualizationView> = {}): SavedVisualizationView {
  return {
    visualization_id: SAVED_ID,
    execution_id: EXECUTION_ID,
    answer_id: null,
    chart_type: "bar",
    title: "Regional revenue",
    created_at: "2026-11-27T10:03:00Z",
    updated_at: "2026-11-27T10:03:00Z",
    delivery: "delivered",
    delivery_message: null,
    config: makeBarConfig({ visualization_id: SAVED_ID, title: "Regional revenue" }),
    data_notice: "Drawn from the stored result of this execution, re-checked against your current data permissions.",
    data_as_of: "2026-11-27T10:01:01Z",
    ...overrides,
  };
}

export function makeDrillOptions(): DrillDownOptions {
  return {
    execution_id: EXECUTION_ID,
    selection: { column: "region", value: "Kerala", label: "region Kerala", kind: "category" },
    breakdowns: [{ id: "sales.products.category", label: "Category" }],
    suggested_question: "Show revenue for region Kerala",
    notice: "This creates a new question. Its SQL is generated, validated and approved again before it runs.",
  };
}

export function makeDrillView(): DrillDownView {
  return {
    intent_id: DRILL_INTENT_ID,
    schema_source_id: SCHEMA_ID,
    source_execution_id: EXECUTION_ID,
    question: "Show revenue by category for region Kerala",
    explanation: "Follow-up from a chart selection.",
    selection: makeDrillOptions().selection,
    breakdown: { id: "sales.products.category", label: "Category" },
    requires_new_query: true,
    notice: makeDrillOptions().notice,
  };
}
