import { chartColor } from "@/features/visualizations/colors";

export interface TooltipLine {
  id: string;
  label: string;
  value: string;
  slot?: number;
}

/** Tooltip body: the heading plus each value exactly as delivered, formatted in the company's conventions. */
export function ChartTooltipBody({ heading, lines, hint }: { heading: string; lines: TooltipLine[]; hint?: string }) {
  return (
    <div className="max-w-xs rounded-md border border-line bg-surface px-2.5 py-1.5 text-xs shadow-card">
      <p className="font-medium text-fg">{heading}</p>
      <ul className="mt-0.5 space-y-0.5">
        {lines.map((line) => (
          <li key={line.id} className="flex items-center gap-1.5 text-fg-muted">
            {line.slot !== undefined && (
              <span aria-hidden="true" className="inline-block h-2 w-2 shrink-0 rounded-sm" style={{ backgroundColor: chartColor(line.slot) }} />
            )}
            <span>{line.label}:</span>
            <span className="tabular-nums text-fg">{line.value}</span>
          </li>
        ))}
      </ul>
      {hint && <p className="mt-1 text-fg-muted">{hint}</p>}
    </div>
  );
}
