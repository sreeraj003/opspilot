import type { ReactNode } from "react";

import { cn } from "@/utils/cn";

/**
 * The frame of one visualization: title, short description, controls and the plot. The figure is labelled so
 * assistive technology announces what is plotted; the same rows are always available as a table.
 */
export function ChartContainer({
  title,
  description,
  chartType,
  toolbar,
  footer,
  children,
  className,
}: {
  title: string;
  description?: ReactNode;
  chartType: string;
  toolbar?: ReactNode;
  footer?: ReactNode;
  children: ReactNode;
  className?: string;
}) {
  return (
    <figure className={cn("min-w-0 space-y-3 rounded-md border border-line bg-surface p-4", className)} aria-label={title} data-chart-type={chartType}>
      <div className="flex flex-wrap items-start justify-between gap-2">
        <figcaption className="min-w-0">
          <p className="text-sm font-semibold text-fg">{title}</p>
          {description && <p className="mt-0.5 text-xs text-fg-muted">{description}</p>}
        </figcaption>
        {toolbar && <div className="flex flex-wrap items-center gap-1.5">{toolbar}</div>}
      </div>
      {children}
      {footer}
    </figure>
  );
}
