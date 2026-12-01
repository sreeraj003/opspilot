import type { QueryExecutionResult, ResultValue } from "@/types/queryExecution";
import type {
  ChartType,
  FilterScalar,
  LocalFilter,
  SeriesSpec,
  SortingSpec,
  VisualizationConfig,
} from "@/types/visualizations";

/**
 * Chart data is built only from the rows the server delivered for the configuration's execution. Nothing here
 * creates, estimates or fills in a value: a missing cell stays missing (a gap), and plot positions come from the
 * exact delivered text. Local filters and sorting reorder or hide delivered rows; they never query anything.
 */

export type Row = Record<string, ResultValue>;

/** One plotted row. `x` is the category or period label; `raw` keeps the delivered cells for tooltips and drill-down. */
export interface ChartRow {
  key: string;
  x: string;
  xRaw: ResultValue;
  values: Record<string, number | null>;
  raw: Row;
}

const DECIMAL = /^-?\d+(\.\d+)?([eE][-+]?\d+)?$/;

/** A plot position from a delivered cell, or null (shown as a gap, never as zero). */
export function plotNumber(value: ResultValue | undefined): number | null {
  if (typeof value === "number") return Number.isFinite(value) ? value : null;
  if (typeof value === "string" && DECIMAL.test(value.trim())) {
    const parsed = Number(value);
    return Number.isFinite(parsed) ? parsed : null;
  }
  return null;
}

export function cellKey(value: ResultValue | undefined): string {
  if (value === null || value === undefined) return "";
  return typeof value === "object" ? JSON.stringify(value) : String(value);
}

function scalar(value: ResultValue | undefined): FilterScalar | null {
  return typeof value === "string" || typeof value === "number" || typeof value === "boolean" ? value : null;
}

function same(a: ResultValue | undefined, b: FilterScalar): boolean {
  const left = scalar(a);
  if (left === null) return false;
  if (typeof left === typeof b) return left === b;
  const x = plotNumber(left);
  const y = plotNumber(b as ResultValue);
  return x !== null && y !== null ? x === y : String(left) === String(b);
}

function compare(a: ResultValue | undefined, b: ResultValue | undefined): number {
  if (a === null || a === undefined) return b === null || b === undefined ? 0 : 1; // missing values sort last
  if (b === null || b === undefined) return -1;
  const x = plotNumber(a);
  const y = plotNumber(b);
  if (x !== null && y !== null) return x - y;
  return cellKey(a).localeCompare(cellKey(b), undefined, { numeric: true });
}

/** Rows kept by the local filters. Applied to the delivered rows only; never sent to the database. */
export function applyFilters(rows: Row[], filters: LocalFilter[]): Row[] {
  if (!filters.length) return rows;
  return rows.filter((row) =>
    filters.every((filter) => {
      const value = row[filter.column];
      if (filter.operator === "in") return filter.values.some((wanted) => same(value, wanted));
      const [from, to] = filter.values;
      if (from === undefined || to === undefined || value === null || value === undefined) return false;
      return compare(value, from as ResultValue) >= 0 && compare(value, to as ResultValue) <= 0;
    }),
  );
}

export function sortRows(rows: Row[], sorting: SortingSpec | null): Row[] {
  if (!sorting) return rows;
  const direction = sorting.direction === "asc" ? 1 : -1;
  return [...rows].sort((a, b) => {
    const result = compare(a[sorting.column], b[sorting.column]);
    // Missing values stay last in either direction.
    if (a[sorting.column] === null || a[sorting.column] === undefined || b[sorting.column] === null || b[sorting.column] === undefined) {
      return result;
    }
    return result * direction;
  });
}

/** Distinct delivered values of a column, in delivered order (used for filter choices and fixed colours). */
export function distinctValues(rows: Row[], column: string): ResultValue[] {
  const seen = new Map<string, ResultValue>();
  for (const row of rows) {
    const value = row[column];
    if (value === undefined) continue;
    const key = cellKey(value);
    if (!seen.has(key)) seen.set(key, value);
  }
  return [...seen.values()];
}

export function xColumn(config: VisualizationConfig): string | null {
  return config.x_axis?.column ?? config.category_field ?? null;
}

export function visibleSeries(config: VisualizationConfig): SeriesSpec[] {
  return config.series.filter((series) => !series.hidden);
}

/** Delivered rows for the configuration: filtered, sorted and capped at the chart point limit. */
export function preparedRows(config: VisualizationConfig, result: QueryExecutionResult): { rows: Row[]; capped: boolean; total: number } {
  const filtered = sortRows(applyFilters(result.rows, config.filters), config.sorting);
  const limit = config.metadata.limits.max_chart_points;
  return { rows: filtered.slice(0, limit), capped: filtered.length > limit, total: filtered.length };
}

export function chartRows(config: VisualizationConfig, rows: Row[]): ChartRow[] {
  const x = xColumn(config);
  return rows.map((row, index) => {
    const values: Record<string, number | null> = {};
    for (const series of config.series) values[series.column] = plotNumber(row[series.column]);
    const xRaw = x ? (row[x] ?? null) : null;
    return { key: `${index}:${cellKey(xRaw)}`, x: x ? cellKey(xRaw) || "No value" : String(index + 1), xRaw, values, raw: row };
  });
}

/** True when every visible series has at least one plottable value; otherwise the empty state is shown. */
export function hasPlottableValues(config: VisualizationConfig, rows: ChartRow[]): boolean {
  const series = visibleSeries(config);
  return series.length > 0 && series.some((entry) => rows.some((row) => row.values[entry.column] !== null && row.values[entry.column] !== undefined));
}

const CARTESIAN: ChartType[] = ["bar", "line", "area", "composed"];

export function isCartesian(type: ChartType): boolean {
  return CARTESIAN.includes(type);
}

const KIND: Partial<Record<ChartType, SeriesSpec["kind"]>> = { bar: "bar", line: "line", area: "area", pie: "slice", donut: "slice", scatter: "point" };

/**
 * The same configuration shown as another chart type the server listed as suitable for this result. The server
 * rebuilds and re-validates the whole configuration on save, so this is only a local preview of that choice.
 */
export function switchChartType(config: VisualizationConfig, type: ChartType): VisualizationConfig {
  if (type === config.chart_type) return config;
  const base = { ...config } as Record<string, unknown>;
  for (const key of ["orientation", "stacked", "inner_radius_percent", "label_column", "columns", "page_size", "kpis"]) delete base[key];
  const kind = KIND[type];
  const series = kind ? config.series.map((entry) => ({ ...entry, kind })) : config.series;
  const common = { ...base, series, chart_type: type } as Record<string, unknown>;
  const x = xColumn(config);
  switch (type) {
    case "bar":
      return { ...common, orientation: "vertical", category_field: null, x_axis: config.x_axis ?? axisFor(config, x) } as VisualizationConfig;
    case "line":
    case "area":
    case "composed": {
      const composedSeries = type === "composed" ? config.series.map((entry, index) => ({ ...entry, kind: index === 0 ? ("bar" as const) : ("line" as const) })) : series;
      return {
        ...common,
        series: composedSeries,
        category_field: null,
        x_axis: config.x_axis ?? axisFor(config, x),
        ...(type === "area" ? { stacked: false } : {}),
      } as VisualizationConfig;
    }
    case "pie":
    case "donut":
      return {
        ...common,
        category_field: x,
        x_axis: null,
        y_axis: null,
        legend: { ...config.legend, show: true },
        ...(type === "donut" ? { inner_radius_percent: 60 } : {}),
      } as VisualizationConfig;
    case "scatter":
      return { ...common, category_field: null, label_column: null } as VisualizationConfig;
    case "table":
      return {
        ...common,
        columns: [...new Set([x, ...config.series.map((entry) => entry.column)].filter((c): c is string => Boolean(c)))],
        page_size: config.metadata.limits.table_page_size,
      } as VisualizationConfig;
    default:
      return config;
  }
}

function axisFor(config: VisualizationConfig, column: string | null) {
  if (!column) return null;
  const format = config.formatting.columns.find((entry) => entry.column === column)?.format ?? "text";
  return { column, label: column, scale: format === "date" || format === "datetime" ? ("time" as const) : ("category" as const), format };
}

/** The chart types the user can switch between: the current one plus the server's suitable alternatives. */
export function switchableTypes(config: VisualizationConfig, original: VisualizationConfig): ChartType[] {
  const allowed = new Set<ChartType>([original.chart_type, ...original.metadata.alternatives]);
  if (original.chart_type !== "kpi") allowed.add("table");
  allowed.delete("kpi");
  if (config.chart_type !== "kpi") allowed.add(config.chart_type);
  return [...allowed];
}
