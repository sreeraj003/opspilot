/** Number formatting for usage figures. ``null`` (not measured) stays ``null`` so callers can say so. */

export function percent(value: number | null): string | null {
  return value === null ? null : `${(value * 100).toLocaleString(undefined, { maximumFractionDigits: 1 })}%`;
}

export function count(value: number | null): string | null {
  return value === null ? null : value.toLocaleString();
}

export function ms(value: number | null): string | null {
  return value === null ? null : `${Math.round(value).toLocaleString()} ms`;
}

export function formatMetric(value: number | null, unit: string): string {
  if (value === null) return "Not measured";
  const rounded = Number.isInteger(value) ? value.toLocaleString() : value.toLocaleString(undefined, { maximumFractionDigits: 1 });
  return unit === "ms" ? `${rounded} ms` : rounded;
}
