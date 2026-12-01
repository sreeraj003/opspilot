import type { ReactNode } from "react";

/**
 * One headline number. ``null`` means the value could not be measured from recorded data, which is shown as such
 * and never as zero.
 */
export function StatTile({ label, value, note, unavailable = "Not reported" }: { label: string; value: ReactNode | null; note?: ReactNode; unavailable?: string }) {
  const missing = value === null;
  return (
    <div className="min-w-0 rounded-md border border-line bg-surface p-4" role="group" aria-label={label}>
      <p className="truncate text-xs font-medium text-fg-muted">{label}</p>
      <p className={missing ? "mt-1 text-sm text-fg-muted" : "mt-1 text-2xl font-semibold tabular-nums text-fg"} data-testid="stat-value">
        {missing ? unavailable : value}
      </p>
      {note && <p className="mt-1 text-xs text-fg-muted">{note}</p>}
    </div>
  );
}
