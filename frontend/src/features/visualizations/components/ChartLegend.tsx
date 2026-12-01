import { chartColor } from "@/features/visualizations/colors";
import { cn } from "@/utils/cn";

export interface LegendEntry {
  id: string;
  label: string;
  slot: number;
  hidden?: boolean;
}

/**
 * Legend entries in the text colour with a colour swatch beside them, so identity never relies on colour alone.
 * With `onToggle`, each entry is a toggle button that hides or shows its series (a local view change only).
 */
export function ChartLegend({ entries, onToggle, className }: { entries: LegendEntry[]; onToggle?: (id: string) => void; className?: string }) {
  if (entries.length === 0) return null;
  return (
    <ul className={cn("flex flex-wrap gap-x-3 gap-y-1.5 text-xs", className)} aria-label="Legend">
      {entries.map((entry) => {
        const swatch = (
          <span
            aria-hidden="true"
            className={cn("inline-block h-2.5 w-2.5 shrink-0 rounded-sm", entry.hidden && "opacity-30")}
            style={{ backgroundColor: chartColor(entry.slot) }}
          />
        );
        return (
          <li key={entry.id}>
            {onToggle ? (
              <button
                type="button"
                aria-pressed={!entry.hidden}
                onClick={() => onToggle(entry.id)}
                className={cn(
                  "inline-flex min-h-6 items-center gap-1.5 rounded px-1 text-fg-secondary hover:bg-surface-muted hover:text-fg focus-visible:outline-2 focus-visible:outline-offset-1 focus-visible:outline-accent",
                  entry.hidden && "text-fg-muted line-through",
                )}
                title={entry.hidden ? `Show ${entry.label}` : `Hide ${entry.label}`}
              >
                {swatch}
                {entry.label}
              </button>
            ) : (
              <span className="inline-flex items-center gap-1.5 text-fg-secondary">
                {swatch}
                {entry.label}
              </span>
            )}
          </li>
        );
      })}
    </ul>
  );
}
