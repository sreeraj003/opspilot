import { ChevronDown, FolderOpen, Trash } from "lucide-react";
import { useState } from "react";

import { Alert } from "@/components/ui/Alert";
import { Button } from "@/components/ui/Button";
import { Dialog } from "@/components/ui/Dialog";
import { Skeleton } from "@/components/ui/Skeleton";
import { VisualizationView } from "@/features/visualizations/VisualizationView";
import { CHART_TYPE_LABEL } from "@/features/visualizations/labels";
import { ChartEmptyState } from "@/features/visualizations/components/ChartEmptyState";
import { KPIStatCard } from "@/features/visualizations/components/KPIStatCard";
import { useDeleteVisualization, useGeneratedVisualizations, useSavedVisualization, useSavedVisualizations } from "@/features/visualizations/hooks";
import type { QueryExecutionResult } from "@/types/queryExecution";
import type { SavedVisualizationSummary } from "@/types/visualizations";
import { cn } from "@/utils/cn";
import { errorMessage } from "@/utils/errors";
import { formatDateTime } from "@/utils/format";

function SavedVisualization({ summary, result }: { summary: SavedVisualizationSummary; result: QueryExecutionResult }) {
  const saved = useSavedVisualization(summary.visualization_id);
  if (saved.isPending) return <Skeleton className="h-72 w-full" />;
  if (saved.isError) return <Alert tone="error">{errorMessage(saved.error, "The saved visualization could not be opened.")}</Alert>;
  const view = saved.data;
  if (view.delivery !== "delivered" || !view.config) {
    return <Alert tone="warning">{view.delivery_message ?? "The result behind this visualization is not available to you now."}</Alert>;
  }
  return (
    <div className="space-y-1">
      <VisualizationView key={view.updated_at} original={view.config} result={result} answerId={view.answer_id} savedId={view.visualization_id} />
      <p className="text-xs text-fg-muted">{view.data_notice}</p>
    </div>
  );
}

function SavedVisualizations({ result }: { result: QueryExecutionResult }) {
  const list = useSavedVisualizations(result.execution_id);
  const remove = useDeleteVisualization(result.execution_id);
  const [open, setOpen] = useState<string | null>(null);
  const [deleting, setDeleting] = useState<SavedVisualizationSummary | null>(null);
  const items = list.data?.items ?? [];
  if (list.isError) return <Alert tone="error">{errorMessage(list.error, "Saved visualizations could not be loaded.")}</Alert>;
  if (!items.length) return null;
  return (
    <section className="space-y-2" aria-label="Saved visualizations">
      <h5 className="text-sm font-semibold text-fg">Saved visualizations</h5>
      <ul className="divide-y divide-line rounded-md border border-line">
        {items.map((item) => (
          <li key={item.visualization_id} className="space-y-3 p-3">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <div className="min-w-0">
                <p className="truncate text-sm font-medium text-fg">{item.title}</p>
                <p className="text-xs text-fg-muted">
                  {CHART_TYPE_LABEL[item.chart_type]} · saved {formatDateTime(item.updated_at)}
                </p>
              </div>
              <div className="flex gap-1.5">
                <Button size="sm" variant="secondary" aria-expanded={open === item.visualization_id} onClick={() => setOpen(open === item.visualization_id ? null : item.visualization_id)}>
                  <FolderOpen aria-hidden="true" className="h-4 w-4" /> {open === item.visualization_id ? "Close" : "Open"}
                </Button>
                <Button size="icon-sm" variant="danger-ghost" aria-label={`Delete ${item.title}`} onClick={() => setDeleting(item)}>
                  <Trash aria-hidden="true" className="h-4 w-4" />
                </Button>
              </div>
            </div>
            {open === item.visualization_id && <SavedVisualization summary={item} result={result} />}
          </li>
        ))}
      </ul>
      <Dialog
        open={deleting !== null}
        role="alertdialog"
        onClose={() => setDeleting(null)}
        title="Delete saved visualization?"
        description="Only the saved chart settings are deleted. The query result and its audit record stay."
        size="sm"
        footer={
          <>
            <Button variant="secondary" onClick={() => setDeleting(null)}>
              Cancel
            </Button>
            <Button
              variant="danger"
              loading={remove.isPending}
              onClick={() =>
                deleting &&
                remove.mutate(deleting.visualization_id, {
                  onSuccess: () => {
                    if (open === deleting.visualization_id) setOpen(null);
                    setDeleting(null);
                  },
                })
              }
            >
              Delete
            </Button>
          </>
        }
      >
        {remove.isError && <Alert tone="error">{errorMessage(remove.error, "The visualization could not be deleted.")}</Alert>}
      </Dialog>
    </section>
  );
}

/**
 * Charts for one delivered execution result. The server recommends configurations deterministically from the
 * result's columns and values (no AI call); the browser plots the same delivered rows shown in the result table.
 * This panel is also the entry point a chat view can embed for an execution (it needs only the delivered result).
 */
export function VisualizationPanel({ result, answerId = null }: { result: QueryExecutionResult; answerId?: string | null }) {
  const generated = useGeneratedVisualizations(result.execution_id);
  const [more, setMore] = useState(false);

  let content;
  if (generated.isPending) {
    content = <Skeleton className="h-72 w-full" />;
  } else if (generated.isError) {
    content = <Alert tone="error">{errorMessage(generated.error, "Charts could not be prepared for this result.")}</Alert>;
  } else {
    const set = generated.data;
    const kpis = set.visualizations.filter((config) => config.chart_type === "kpi");
    const charts = set.visualizations.filter((config) => config.chart_type !== "kpi");
    const primary = charts.filter((config) => config.metadata.primary);
    const secondary = charts.filter((config) => !config.metadata.primary);
    const linkedAnswer = answerId ?? set.answer_id;
    content =
      set.status === "empty" ? (
        <ChartEmptyState title="No chart" description={set.message ?? "The query returned no rows, so there is nothing to chart. That is not the same as zero."} />
      ) : (
        <div className="space-y-4">
          {set.truncation_notice && (
            <Alert tone="warning" title="Partial result">
              {set.truncation_notice}
            </Alert>
          )}
          {set.status === "table_only" && set.message && <Alert tone="info">{set.message}</Alert>}
          {kpis.map((config) => (
            <div key={config.visualization_id} className="grid gap-3 sm:grid-cols-2 lg:grid-cols-3" aria-label="Key figures" role="group">
              {config.chart_type === "kpi" && config.kpis.map((item) => <KPIStatCard key={item.column} item={item} />)}
            </div>
          ))}
          {primary.map((config) => (
            <VisualizationView key={config.visualization_id} original={config} result={result} answerId={linkedAnswer} />
          ))}
          {secondary.length > 0 && (
            <div className="space-y-3">
              <Button size="sm" variant="ghost" aria-expanded={more} onClick={() => setMore((open) => !open)}>
                <ChevronDown aria-hidden="true" className={cn("h-4 w-4 transition-transform", more && "rotate-180")} />
                {more ? "Fewer views" : `More views (${secondary.length})`}
              </Button>
              {more &&
                secondary.map((config) => (
                  <VisualizationView key={config.visualization_id} original={config} result={result} answerId={linkedAnswer} />
                ))}
            </div>
          )}
        </div>
      );
  }

  return (
    <section className="space-y-3 border-t border-line pt-4" aria-label="Visualizations">
      <div>
        <h4 className="text-sm font-semibold text-fg">Visualizations</h4>
        <p className="text-xs text-fg-muted">Charts of the rows delivered above, chosen by fixed rules. Nothing is queried again to draw them.</p>
      </div>
      {content}
      <SavedVisualizations result={result} />
    </section>
  );
}
