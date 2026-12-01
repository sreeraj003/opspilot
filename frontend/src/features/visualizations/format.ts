import type { ResultValue } from "@/types/queryExecution";
import type { FormattingSpec, ValueFormat } from "@/types/visualizations";

/**
 * Display formatting from the company conventions the server put in the configuration (locale, currency,
 * timezone and a format per column). No currency is ever assumed: a currency style is used only when the
 * configuration names one. Formatting is presentation only; the plotted and exact values are never changed.
 */

export interface ColumnFormatting {
  format: ValueFormat;
  decimals: number | null;
}

export function columnFormat(formatting: FormattingSpec, column: string): ColumnFormatting {
  const found = formatting.columns.find((entry) => entry.column === column);
  return found ? { format: found.format, decimals: found.decimals } : { format: "text", decimals: null };
}

function numberFormat(locale: string, options: Intl.NumberFormatOptions): Intl.NumberFormat {
  try {
    return new Intl.NumberFormat(locale, options);
  } catch {
    return new Intl.NumberFormat(undefined, options);
  }
}

function numberOptions(formatting: FormattingSpec, spec: ColumnFormatting, compact: boolean): Intl.NumberFormatOptions {
  const digits = spec.decimals ?? undefined;
  const base: Intl.NumberFormatOptions = compact
    ? { notation: "compact", maximumFractionDigits: 1 }
    : digits === undefined
      ? { maximumFractionDigits: 4 }
      : { minimumFractionDigits: digits, maximumFractionDigits: digits };
  if (spec.format === "currency" && formatting.currency) return { ...base, style: "currency", currency: formatting.currency };
  if (spec.format === "percentage") return { ...base, style: "percent" };
  return base;
}

/** Percent columns hold percentage points (12.5 means 12.5 %), as on the server. */
function scaled(value: number, format: ValueFormat): number {
  return format === "percentage" ? value / 100 : value;
}

const DECIMAL = /^-?\d+(\.\d+)?$/;

/** Exact display of one delivered cell; a missing value is "No value", never zero. */
export function formatCell(value: ResultValue | undefined, formatting: FormattingSpec, spec: ColumnFormatting): string {
  if (value === null || value === undefined) return "No value";
  if (typeof value === "boolean") return value ? "Yes" : "No";
  if (typeof value === "object") return JSON.stringify(value);
  const numeric = typeof value === "number" || DECIMAL.test(value);
  if (numeric && !["date", "datetime", "text"].includes(spec.format)) {
    const options = numberOptions(formatting, spec, false);
    const format = numberFormat(formatting.locale, options);
    if (spec.format === "percentage") return format.format(scaled(Number(value), "percentage"));
    // A decimal string is formatted from its exact digits (Intl keeps them), not from a rounded float.
    return typeof value === "string" ? format.format(value as unknown as number) : format.format(value);
  }
  if (typeof value === "string" && (spec.format === "date" || spec.format === "datetime")) return formatDateValue(value, formatting, spec.format);
  return String(value);
}

/** Compact axis tick labels (an axis label, never a reported value). */
export function axisFormatter(formatting: FormattingSpec, spec: ColumnFormatting): (value: number) => string {
  const format = numberFormat(formatting.locale, numberOptions(formatting, spec, true));
  return (value: number) => format.format(scaled(value, spec.format));
}

const FULL_DATE = /^\d{4}-\d{2}-\d{2}([T ]\d{2}:\d{2}(:\d{2}(\.\d+)?)?(Z|[+-]\d{2}:?\d{2})?)?$/;

/** Dates and datetimes in the company timezone; period labels such as "2026-11" or "2026-Q3" stay as delivered. */
export function formatDateValue(value: string, formatting: FormattingSpec, format: "date" | "datetime"): string {
  if (!FULL_DATE.test(value)) return value;
  const date = new Date(value.length === 10 ? `${value}T00:00:00Z` : value);
  if (Number.isNaN(date.getTime())) return value;
  const options: Intl.DateTimeFormatOptions =
    format === "datetime" && value.length > 10
      ? { dateStyle: "medium", timeStyle: "short", timeZone: formatting.timezone }
      : { dateStyle: "medium", timeZone: value.length === 10 ? "UTC" : formatting.timezone };
  try {
    return new Intl.DateTimeFormat(formatting.locale, options).format(date);
  } catch {
    return value;
  }
}

/** Category or period label for an axis tick, legend entry or tooltip heading. */
export function labelText(value: ResultValue | undefined, formatting: FormattingSpec, spec: ColumnFormatting): string {
  if (value === null || value === undefined) return "No value";
  if (typeof value === "string" && (spec.format === "date" || spec.format === "datetime")) return formatDateValue(value, formatting, spec.format);
  if (typeof value === "object") return JSON.stringify(value);
  return String(value);
}
