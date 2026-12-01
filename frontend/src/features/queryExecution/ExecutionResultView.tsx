import { Download, TableProperties } from "lucide-react";
import { Suspense, lazy, useMemo, useState, type ReactNode } from "react";

import { Alert } from "@/components/ui/Alert";
import { Badge } from "@/components/ui/Badge";
import { Button } from "@/components/ui/Button";
import { EmptyState } from "@/components/ui/EmptyState";
import { Skeleton } from "@/components/ui/Skeleton";
import { StatusIndicator } from "@/components/ui/StatusIndicator";
import { Table, TableBody, TableCell, TableHead, TableHeaderCell, TableRow } from "@/components/ui/Table";
import { AnswerPanel } from "@/features/answers/AnswerPanel";
import { usePermissions } from "@/features/permissions/permissionsContext";
import { Pagination } from "@/features/rbac/components";
import { SqlCode } from "@/features/sqlGeneration/SqlCode";
import { EXECUTION_STATUS, formatCell, formatDuration, isNumeric } from "@/features/queryExecution/labels";
import { useExportExecution } from "@/features/queryExecution/hooks";
import type { QueryExecutionResult } from "@/types/queryExecution";
import { cn } from "@/utils/cn";
import { errorMessage } from "@/utils/errors";
import { formatDateTime } from "@/utils/format";

export const RESULT_PAGE_SIZE = 25;

// Recharts is loaded only when a result is charted.
const VisualizationPanel = lazy(() =>
  import("@/features/visualizations/VisualizationPanel").then((module) => ({ default: module.VisualizationPanel })),
);

function Row({ label, children }: { label: string; children: ReactNode }) {
  return (
    <div className="flex flex-col gap-0.5 sm:flex-row sm:justify-between sm:gap-4">
      <dt className="text-fg-muted">{label}</dt>
      <dd className="min-w-0 break-words text-fg sm:text-right">{children}</dd>
    </div>
  );
}

/** The bounded result table, paged in the browser (the server already limited the rows). */
export function ResultTable({ result }: { result: QueryExecutionResult }) {
  const [page, setPage] = useState(0);
  const rows = useMemo(() => result.rows.slice(page * RESULT_PAGE_SIZE, (page + 1) * RESULT_PAGE_SIZE), [result.rows, page]);
  if (result.rows.length === 0) {
    return (
      <EmptyState
        icon={TableProperties}
        title="No rows"
        description="The query ran successfully and returned no rows."
      />
    );
  }
  return (
    <div className="space-y-2">
      <div className="max-w-full overflow-x-auto rounded-md border border-line">
        <Table aria-label="Query result">
          <TableHead>
            <TableRow>
              {result.columns.map((column) => (
                <TableHeaderCell key={column.name} className={cn(isNumeric(column) && "text-right")}>
                  <span className="font-mono">{column.name}</span>
                  <span className="ml-1 text-xs font-normal text-fg-muted">{column.data_type}</span>
                </TableHeaderCell>
              ))}
            </TableRow>
          </TableHead>
          <TableBody>
            {rows.map((row, index) => (
              <TableRow key={page * RESULT_PAGE_SIZE + index}>
                {result.columns.map((column) => (
                  <TableCell
                    key={column.name}
                    className={cn("whitespace-nowrap", isNumeric(column) && "text-right tabular-nums", row[column.name] === null && "text-fg-muted")}
                  >
                    {formatCell(row[column.name] ?? null, column)}
                  </TableCell>
                ))}
              </TableRow>
            ))}
          </TableBody>
        </Table>
      </div>
      {result.rows.length > RESULT_PAGE_SIZE && (
        <Pagination page={page} pageSize={RESULT_PAGE_SIZE} total={result.rows.length} onPage={setPage} itemLabel="Result rows" />
      )}
    </div>
  );
}

function ExportButton({ executionId }: { executionId: string }) {
  const exporter = useExportExecution();
  const save = async () => {
    const blob = await exporter.mutateAsync(executionId);
    const url = URL.createObjectURL(blob);
    const link = document.createElement("a");
    link.href = url;
    link.download = `opspilot-result-${executionId}.csv`;
    link.click();
    URL.revokeObjectURL(url);
  };
  return (
    <div className="space-y-1">
      <Button size="sm" variant="secondary" loading={exporter.isPending} onClick={() => void save().catch(() => undefined)}>
        <Download aria-hidden="true" className="h-4 w-4" /> Export CSV
      </Button>
      {exporter.isError && <Alert tone="error">{errorMessage(exporter.error, "The result could not be exported.")}</Alert>}
    </div>
  );
}

/** One execution as the server reported it. Rows appear only when the server confirmed success and delivered them. */
export function ExecutionResultView({ result }: { result: QueryExecutionResult }) {
  const { hasPermission } = usePermissions();
  const status = EXECUTION_STATUS[result.status];
  const delivered = result.status === "succeeded" && result.delivery === "delivered";
  const inFlight = result.status === "pending" || result.status === "running";
  const resultsAnchor = `execution-result-${result.execution_id}`;
  return (
    <div className="space-y-4" aria-label="Execution result" role="region">
      <div className="flex flex-wrap items-center gap-2">
        <StatusIndicator tone={status.tone} label={status.label} pulse={inFlight} />
        {delivered && <Badge>{`${result.row_count} ${result.row_count === 1 ? "row" : "rows"}`}</Badge>}
        {result.duration_ms !== null && <Badge>{formatDuration(result.duration_ms)}</Badge>}
      </div>

      {result.error && (
        <Alert tone={result.outcome_known ? "error" : "warning"} title={result.outcome_known ? "The query did not return a result" : "Outcome unknown"}>
          {result.error.message}
        </Alert>
      )}
      {!result.outcome_known && !inFlight && result.correlation_id && (
        <p className="text-xs text-fg-muted">
          It was not retried automatically. Reference for your company API team: <span className="font-mono">{result.correlation_id}</span>
        </p>
      )}
      {result.delivery_message && result.delivery !== "delivered" && (
        <Alert tone={result.delivery === "withheld" ? "warning" : "info"}>{result.delivery_message}</Alert>
      )}

      {delivered && (result.truncated || result.limit_reached) && (
        <Alert tone="warning" title="Partial result">
          {result.truncated
            ? `Showing ${result.row_count} of ${result.rows_received ?? "more"} rows the company API returned; the rest exceeded this installation's result limits.`
            : null}
          {result.truncated && result.limit_reached ? " " : null}
          {result.limit_reached
            ? `The query's row limit (${result.query_row_limit}) was reached, so more matching rows may exist.`
            : null}
        </Alert>
      )}
      {delivered && result.withheld_columns_count > 0 && (
        <Alert tone="info">
          {result.withheld_columns_count === 1 ? "1 column" : `${result.withheld_columns_count} columns`} the approved query did not select
          {" "}were removed from the company API's answer.
        </Alert>
      )}

      {delivered && (
        <div id={resultsAnchor} tabIndex={-1} className="scroll-mt-4">
          <ResultTable result={result} />
        </div>
      )}

      {delivered && result.is_own && hasPermission("ai.answer.generate") && hasPermission("ai.sql.execute") && (
        <AnswerPanel result={result} resultsAnchor={resultsAnchor} />
      )}

      {delivered && result.is_own && hasPermission("ai.visualization.use") && hasPermission("ai.sql.execute") && (
        <Suspense fallback={<Skeleton className="h-72 w-full" />}>
          <VisualizationPanel result={result} />
        </Suspense>
      )}

      {delivered && result.can_export && hasPermission("ai.sql.result.export") && <ExportButton executionId={result.execution_id} />}

      <dl className="space-y-2 text-sm" aria-label="Execution details">
        <Row label="Executed">{formatDateTime(result.started_at ?? result.created_at)}</Row>
        <Row label="Duration">{formatDuration(result.duration_ms)}</Row>
        {result.external_execution_time_ms !== null && <Row label="Company API time">{formatDuration(result.external_execution_time_ms)}</Row>}
        {result.schema_version !== null && <Row label="Schema version">{result.schema_version}</Row>}
        {result.generation_id && (
          <Row label="Query generation">
            <span className="font-mono break-all">{result.generation_id}</span>
          </Row>
        )}
        {result.result_expires_at && <Row label="Result kept until">{formatDateTime(result.result_expires_at)}</Row>}
      </dl>

      {result.sql_visible && result.sql && (
        <div className="space-y-1">
          <h4 className="text-sm font-semibold text-fg">Executed SQL</h4>
          <SqlCode sql={result.sql} label="Executed SQL" />
        </div>
      )}
    </div>
  );
}
