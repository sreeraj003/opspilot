import { ChartNoAxesColumn } from "lucide-react";

/** Shown instead of a plot when nothing can be drawn; it never draws zeros or placeholder data. */
export function ChartEmptyState({ title = "Nothing to plot", description }: { title?: string; description: string }) {
  return (
    <div role="status" className="flex flex-col items-center justify-center gap-2 rounded-md border border-dashed border-line px-4 py-10 text-center">
      <ChartNoAxesColumn aria-hidden="true" className="h-6 w-6 text-fg-muted" />
      <p className="text-sm font-medium text-fg">{title}</p>
      <p className="max-w-md text-xs text-fg-muted">{description}</p>
    </div>
  );
}
