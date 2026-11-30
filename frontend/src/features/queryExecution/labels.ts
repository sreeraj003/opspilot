import type { StatusTone } from "@/components/ui/StatusIndicator";
import type { ExecutionStatus, ResultColumn, ResultValue } from "@/types/queryExecution";

export const EXECUTION_STATUS: Record<ExecutionStatus, { tone: StatusTone; label: string }> = {
  pending: { tone: "info", label: "Awaiting execution" },
  running: { tone: "info", label: "Executing" },
  succeeded: { tone: "success", label: "Succeeded" },
  failed: { tone: "danger", label: "Failed" },
  timed_out: { tone: "warning", label: "Timed out" },
  outcome_unknown: { tone: "warning", label: "Outcome unknown" },
  rejected: { tone: "danger", label: "Rejected" },
  cancelled: { tone: "neutral", label: "Cancelled" },
};

export const STATUS_FILTERS: ExecutionStatus[] = ["succeeded", "failed", "timed_out", "outcome_unknown", "rejected", "cancelled"];

export function formatDuration(ms: number | null | undefined): string {
  if (ms === null || ms === undefined) return "—";
  if (ms < 1000) return `${ms} ms`;
  return `${(ms / 1000).toFixed(ms < 10_000 ? 2 : 1)} s`;
}

/** Groups the integer part of an exact decimal string without converting it to a (rounding) JS number. */
function groupDigits(text: string, locale?: string): string {
  const negative = text.startsWith("-");
  const body = negative ? text.slice(1) : text;
  if (!/^\d+(\.\d+)?$/.test(body)) return text;
  const [whole = "", fraction] = body.split(".");
  const separator = new Intl.NumberFormat(locale).format(1000).replace(/\d/g, "") || ",";
  const decimal = new Intl.NumberFormat(locale).format(1.5).replace(/\d/g, "") || ".";
  const grouped = whole.replace(/\B(?=(\d{3})+(?!\d))/g, separator);
  return `${negative ? "-" : ""}${grouped}${fraction !== undefined ? decimal + fraction : ""}`;
}

/** Formats one cell for display. Values are shown as the server returned them; nothing is rounded or invented. */
export function formatCell(value: ResultValue, column: ResultColumn, locale?: string): string {
  if (value === null) return "—";
  switch (column.data_type) {
    case "integer":
    case "decimal":
      return typeof value === "number" ? new Intl.NumberFormat(locale, { maximumFractionDigits: 20 }).format(value) : groupDigits(String(value), locale);
    case "float":
      return typeof value === "number" ? new Intl.NumberFormat(locale, { maximumSignificantDigits: 15 }).format(value) : String(value);
    case "boolean":
      return value ? "true" : "false";
    case "date":
      return typeof value === "string" ? formatIsoDate(value, locale) : String(value);
    case "datetime":
      return typeof value === "string" ? formatIsoDateTime(value, column.timezone, locale) : String(value);
    case "json":
    case "unknown":
      return typeof value === "object" ? JSON.stringify(value) : String(value);
    default:
      return String(value);
  }
}

function formatIsoDate(value: string, locale?: string): string {
  const match = /^(\d{4})-(\d{2})-(\d{2})$/.exec(value);
  if (!match) return value;
  // A calendar date has no time zone: format it in UTC so it never shifts by a day.
  const date = new Date(Date.UTC(Number(match[1]), Number(match[2]) - 1, Number(match[3])));
  return new Intl.DateTimeFormat(locale, { dateStyle: "medium", timeZone: "UTC" }).format(date);
}

function formatIsoDateTime(value: string, timezone: ResultColumn["timezone"], locale?: string): string {
  const utc = value.endsWith("Z");
  const date = new Date(utc ? value : `${value}Z`);
  if (Number.isNaN(date.getTime())) return value;
  // Naive date-times are shown exactly as stored (no time zone is assumed); UTC ones are labelled.
  const text = new Intl.DateTimeFormat(locale, { dateStyle: "medium", timeStyle: "medium", timeZone: "UTC" }).format(date);
  return utc || timezone === "utc" ? `${text} UTC` : text;
}

export function isNumeric(column: ResultColumn): boolean {
  return column.data_type === "integer" || column.data_type === "decimal" || column.data_type === "float";
}
