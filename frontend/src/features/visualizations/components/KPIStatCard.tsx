import type { KPIItem } from "@/types/visualizations";

/**
 * One headline number. The display text was formatted by the server from the exact delivered cell, which is
 * kept as the card's title. A missing value says so instead of showing zero.
 */
export function KPIStatCard({ item, note }: { item: KPIItem; note?: string }) {
  const missing = item.value === null;
  return (
    <div className="min-w-0 rounded-md border border-line bg-surface p-4" role="group" aria-label={item.label}>
      <p className="truncate text-xs font-medium text-fg-muted">{item.label}</p>
      <p
        className={missing ? "mt-1 text-sm text-fg-muted" : "mt-1 text-2xl font-semibold tabular-nums text-fg"}
        title={missing ? undefined : `Exact value: ${item.value}`}
        data-testid="kpi-value"
      >
        {missing ? "No value" : item.display}
      </p>
      {note && <p className="mt-1 text-xs text-fg-muted">{note}</p>}
    </div>
  );
}
