import { Play } from "lucide-react";

import { Alert } from "@/components/ui/Alert";
import { Button } from "@/components/ui/Button";
import { StatusIndicator } from "@/components/ui/StatusIndicator";
import { usePermissions } from "@/features/permissions/permissionsContext";
import { ExecutionResultView } from "@/features/queryExecution/ExecutionResultView";
import { useExecuteApproval, useExecution } from "@/features/queryExecution/hooks";
import { EXECUTION_STATUS } from "@/features/queryExecution/labels";
import type { SqlApproval } from "@/types/sqlSecurity";
import { errorMessage } from "@/utils/errors";

/**
 * Module 12: run a guard-approved query once and show what the server reports.
 *
 * Only the approval id is sent. Nothing is shown as successful until the server says the execution succeeded,
 * and the server re-checks the approval, the exact SQL and the user's permissions before anything is sent.
 */
export function ExecutionPanel({ approval }: { approval: SqlApproval }) {
  const { hasPermission } = usePermissions();
  const execute = useExecuteApproval();
  const executionId = execute.data?.execution_id;
  const execution = useExecution(executionId);
  const result = execution.data ?? execute.data;
  const canExecute = hasPermission("ai.sql.execute");

  return (
    <section aria-label="Query execution" className="space-y-3 rounded-md border border-line p-4">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <h3 className="text-sm font-semibold text-fg">Execution</h3>
        {canExecute && approval.is_usable && !result && (
          <Button size="sm" loading={execute.isPending} onClick={() => execute.mutate(approval.approval_id)}>
            <Play aria-hidden="true" className="h-4 w-4" /> Run query
          </Button>
        )}
      </div>
      {execute.isPending && <StatusIndicator tone="info" label={EXECUTION_STATUS.running.label} pulse />}
      {execute.isError && <Alert tone="error">{errorMessage(execute.error, "The query could not be run.")}</Alert>}
      {result ? (
        <ExecutionResultView result={result} />
      ) : (
        !execute.isPending && (
          <div className="space-y-1">
            <StatusIndicator tone={EXECUTION_STATUS.pending.tone} label={EXECUTION_STATUS.pending.label} />
            <p className="text-sm text-fg-muted">
              {!canExecute
                ? "You do not have permission to run queries."
                : approval.is_usable
                  ? "The approval runs this exact query once. The server checks it again before anything is sent to your company database."
                  : "This approval can no longer be used. Validate the query again to run it."}
            </p>
          </div>
        )
      )}
    </section>
  );
}
