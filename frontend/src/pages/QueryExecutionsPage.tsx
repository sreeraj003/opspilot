import { History } from "lucide-react";
import { useState } from "react";
import { Link } from "react-router";

import { DataTable, type DataTableColumn } from "@/components/ui/DataTable";
import { Input, Select } from "@/components/ui/Input";
import { PageHeader } from "@/components/ui/Layout";
import { StatusIndicator } from "@/components/ui/StatusIndicator";
import { usePermissions } from "@/features/permissions/permissionsContext";
import { useExecutionHistory } from "@/features/queryExecution/hooks";
import { EXECUTION_STATUS, STATUS_FILTERS, formatDuration } from "@/features/queryExecution/labels";
import { Pagination } from "@/features/rbac/components";
import { useDocumentTitle } from "@/hooks/useDocumentTitle";
import type { ExecutionStatus, ExecutionSummary } from "@/types/queryExecution";
import { errorMessage } from "@/utils/errors";
import { formatDateTime } from "@/utils/format";

export const EXECUTIONS_PAGE_SIZE = 20;

/** A date input (YYYY-MM-DD, local) as the start of that day in ISO 8601, or undefined. */
function dayStart(value: string, addDays = 0): string | undefined {
  if (!value) return undefined;
  const date = new Date(`${value}T00:00:00`);
  if (Number.isNaN(date.getTime())) return undefined;
  date.setDate(date.getDate() + addDays);
  return date.toISOString();
}

export function QueryExecutionsPage() {
  useDocumentTitle("Query executions");
  const { hasPermission } = usePermissions();
  const canSeeAll = hasPermission("ai.sql.execution.read_all");
  const [status, setStatus] = useState<ExecutionStatus | "">("");
  const [from, setFrom] = useState("");
  const [to, setTo] = useState("");
  const [scope, setScope] = useState<"mine" | "all">("mine");
  const [page, setPage] = useState(0);
  const history = useExecutionHistory({
    offset: page * EXECUTIONS_PAGE_SIZE,
    limit: EXECUTIONS_PAGE_SIZE,
    status,
    from: dayStart(from),
    to: dayStart(to, 1),
    scope: canSeeAll ? scope : "mine",
  });
  const filtered = status !== "" || from !== "" || to !== "";
  const resetPage = () => setPage(0);

  const columns: DataTableColumn<ExecutionSummary>[] = [
    {
      id: "created",
      header: "Executed",
      cell: (row) =>
        row.is_own ? (
          <Link to={`/admin/sql-executions/${row.execution_id}`} className="font-medium text-accent-text hover:underline">
            {formatDateTime(row.started_at ?? row.created_at)}
          </Link>
        ) : (
          <span>{formatDateTime(row.started_at ?? row.created_at)}</span>
        ),
    },
    {
      id: "status",
      header: "Status",
      cell: (row) => <StatusIndicator tone={EXECUTION_STATUS[row.status].tone} label={EXECUTION_STATUS[row.status].label} />,
    },
    {
      id: "generation",
      header: "Query generation",
      hideBelow: "md",
      cell: (row) => <span className="font-mono text-xs">{row.generation_id ? row.generation_id.slice(0, 8) : "—"}</span>,
    },
    { id: "duration", header: "Duration", align: "right", hideBelow: "sm", cell: (row) => formatDuration(row.duration_ms) },
    {
      id: "rows",
      header: "Rows",
      align: "right",
      cell: (row) => (row.rows_returned === null ? "—" : `${row.rows_returned}${row.truncated ? " (partial)" : ""}`),
    },
  ];
  if (canSeeAll && scope === "all") {
    columns.push({
      id: "user",
      header: "Requested by",
      hideBelow: "md",
      cell: (row) => row.requested_by?.full_name ?? row.requested_by?.email ?? "—",
    });
  }

  return (
    <div className="space-y-6">
      <PageHeader
        title="Query executions"
        description="Approved queries that were run through your company API, with their outcome. Results stay visible only to the person who ran them."
      />
      <div className="flex flex-col gap-3 sm:flex-row sm:flex-wrap sm:items-center">
        <Select
          aria-label="Filter by status"
          value={status}
          onChange={(event) => {
            setStatus(event.target.value as ExecutionStatus | "");
            resetPage();
          }}
          className="sm:w-48"
        >
          <option value="">Any status</option>
          {STATUS_FILTERS.map((value) => (
            <option key={value} value={value}>
              {EXECUTION_STATUS[value].label}
            </option>
          ))}
        </Select>
        <Input type="date" aria-label="From date" value={from} onChange={(e) => { setFrom(e.target.value); resetPage(); }} className="sm:w-44" />
        <Input type="date" aria-label="To date" value={to} onChange={(e) => { setTo(e.target.value); resetPage(); }} className="sm:w-44" />
        {canSeeAll && (
          <Select
            aria-label="Whose executions"
            value={scope}
            onChange={(event) => {
              setScope(event.target.value as "mine" | "all");
              resetPage();
            }}
            className="sm:w-44"
          >
            <option value="mine">My executions</option>
            <option value="all">All users</option>
          </Select>
        )}
      </div>
      <DataTable
        caption="Query executions"
        columns={columns}
        rows={history.data?.items}
        getRowId={(row) => row.execution_id}
        loading={history.isPending}
        loadingLabel="Loading executions"
        error={history.isError ? errorMessage(history.error, "Executions could not be loaded.") : null}
        onRetry={() => void history.refetch()}
        retrying={history.isFetching}
        empty={{
          icon: History,
          title: filtered ? "No executions match" : "No executions yet",
          description: filtered ? "Try a different filter." : "Validate a generated query, then run it from SQL generation.",
        }}
        footer={
          history.data && (
            <Pagination page={page} pageSize={EXECUTIONS_PAGE_SIZE} total={history.data.total} onPage={setPage} itemLabel="Executions" />
          )
        }
      />
    </div>
  );
}
