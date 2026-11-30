import type { AnswerFormatting, ChartSuggestion } from "@/types/answers";
import type { QueryExecutionResult, ResultValue } from "@/types/queryExecution";

export interface ChartPoint {
  x: string;
  /** Plot position only. The tooltip shows the exact value the server returned. */
  y: number | null;
  exact: string | null;
}

const MAX_POINTS = 200;

function plotNumber(value: ResultValue | undefined): number | null {
  if (typeof value === "number") return Number.isFinite(value) ? value : null;
  if (typeof value === "string" && /^-?\d+(\.\d+)?$/.test(value)) return Number(value);
  return null;
}

/**
 * Builds chart points from the delivered result rows (never from a stored or client-made copy). Returns null when
 * the suggested columns are absent or fewer than two rows have a plottable value, so no misleading chart is drawn.
 */
export function chartPoints(result: QueryExecutionResult, chart: ChartSuggestion | null): ChartPoint[] | null {
  if (!chart || result.delivery !== "delivered") return null;
  const names = new Set(result.columns.map((column) => column.name));
  if (!names.has(chart.x_column) || !names.has(chart.y_column)) return null;
  const points = result.rows.slice(0, MAX_POINTS).map((row) => {
    const raw = row[chart.y_column];
    const label = row[chart.x_column];
    return {
      x: label === null || label === undefined ? "—" : typeof label === "object" ? JSON.stringify(label) : String(label),
      y: plotNumber(raw),
      exact: raw === null || raw === undefined ? null : String(raw),
    };
  });
  return points.filter((point) => point.y !== null).length >= 2 ? points : null;
}

/** Compact axis labels in the company's locale and currency (an axis label, never an answer value). */
export function axisFormatter(formatting: AnswerFormatting, currencyColumn: boolean): (value: number) => string {
  let format: Intl.NumberFormat;
  try {
    format = new Intl.NumberFormat(formatting.locale, {
      notation: "compact",
      maximumFractionDigits: 1,
      ...(currencyColumn && formatting.currency ? { style: "currency", currency: formatting.currency } : {}),
    });
  } catch {
    format = new Intl.NumberFormat(undefined, { notation: "compact", maximumFractionDigits: 1 });
  }
  return (value: number) => format.format(value);
}
