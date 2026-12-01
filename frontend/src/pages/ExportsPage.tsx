import { Download, FileDown, X } from "lucide-react";
import { useState } from "react";
import { Link } from "react-router";

import { Button } from "@/components/ui/Button";
import { DataTable, type DataTableColumn } from "@/components/ui/DataTable";
import { Select } from "@/components/ui/Input";
import { PageHeader } from "@/components/ui/Layout";
import { StatusIndicator } from "@/components/ui/StatusIndicator";
import { useToast } from "@/components/ui/toastContext";
import {
  useCancelExport,
  useDownloadExport,
  useExportHistory,
  useExportOptions,
} from "@/features/exports/hooks";
import { ALL_FORMATS, EXPORT_STATUS, FORMAT_LABEL, SOURCE_LABEL, STATUS_FILTERS, exportErrorMessage, formatBytes } from "@/features/exports/labels";
import { usePermissions } from "@/features/permissions/permissionsContext";
import { Pagination } from "@/features/rbac/components";
import { useDocumentTitle } from "@/hooks/useDocumentTitle";
import type { ExportFormat, ExportJob, ExportSourceType, ExportStatus } from "@/types/exports";
import { formatDateTime } from "@/utils/format";

export const EXPORTS_PAGE_SIZE = 20;

const SOURCES: ExportSourceType[] = ["query_result", "answer", "visualization", "report"];

function statusNote(job: ExportJob): string | null {
  if (job.status === "failed") return job.error?.message ?? "The export could not be generated.";
  if (job.status === "revoked") return "Your permissions changed after it was generated, so the file was deleted.";
  if (job.status === "expired") return "The file was deleted when its retention period ended.";
  if (job.status === "cancelled") return "Cancelled before it was generated.";
  return null;
}

function HistoryActions({ job }: { job: ExportJob }) {
  const download = useDownloadExport();
  const cancel = useCancelExport();
  const toast = useToast();
  return (
    <div className="flex flex-col items-end gap-1">
      <div className="flex justify-end gap-1">
        {job.downloadable && (
          <Button
            size="sm"
            variant="secondary"
            loading={download.isPending}
            aria-label={`Download ${job.file_name ?? "export"}`}
            onClick={() =>
              download.mutate(job, { onSuccess: () => toast.notify({ tone: "success", title: "Export downloaded", description: job.file_name ?? undefined }) })
            }
          >
            <Download aria-hidden="true" className="h-4 w-4" /> Download
          </Button>
        )}
        {job.cancellable && (
          <Button size="sm" variant="ghost" loading={cancel.isPending} onClick={() => cancel.mutate(job.export_id)}>
            <X aria-hidden="true" className="h-4 w-4" /> Cancel
          </Button>
        )}
      </div>
      {download.isError && <p className="max-w-56 text-right text-xs text-danger-text">{exportErrorMessage(download.error, "The file could not be downloaded.")}</p>}
      {cancel.isError && <p className="max-w-56 text-right text-xs text-danger-text">{exportErrorMessage(cancel.error, "The export could not be cancelled.")}</p>}
    </div>
  );
}

function ExportHistory() {
  const [status, setStatus] = useState<ExportStatus | "">("");
  const [source, setSource] = useState<ExportSourceType | "">("");
  const [format, setFormat] = useState<ExportFormat | "">("");
  const [page, setPage] = useState(0);
  const history = useExportHistory({
    offset: page * EXPORTS_PAGE_SIZE,
    limit: EXPORTS_PAGE_SIZE,
    status: status || undefined,
    source_type: source || undefined,
    format: format || undefined,
  });
  const filtered = status !== "" || source !== "" || format !== "";

  const columns: DataTableColumn<ExportJob>[] = [
    {
      id: "file",
      header: "Export",
      cell: (row) => (
        <div className="min-w-0 space-y-0.5">
          <p className="font-medium break-all text-fg">{row.file_name ?? `${SOURCE_LABEL[row.source_type]} (${FORMAT_LABEL[row.format]})`}</p>
          <p className="text-xs text-fg-muted">
            {SOURCE_LABEL[row.source_type]} · {FORMAT_LABEL[row.format]}
            {row.row_count !== null ? ` · ${row.row_count} ${row.row_count === 1 ? "row" : "rows"}` : ""}
            {row.truncated ? " (partial)" : ""}
          </p>
          {statusNote(row) && <p className="text-xs text-fg-secondary">{statusNote(row)}</p>}
        </div>
      ),
    },
    {
      id: "status",
      header: "Status",
      cell: (row) => <StatusIndicator tone={EXPORT_STATUS[row.status].tone} label={EXPORT_STATUS[row.status].label} pulse={row.status === "running"} />,
    },
    { id: "created", header: "Created", hideBelow: "md", cell: (row) => formatDateTime(row.created_at) },
    {
      id: "expires",
      header: "Available until",
      hideBelow: "lg",
      cell: (row) => (row.status === "completed" ? formatDateTime(row.expires_at, undefined, "—") : "—"),
    },
    { id: "size", header: "Size", align: "right", hideBelow: "sm", cell: (row) => formatBytes(row.file_size_bytes) },
    {
      id: "source",
      header: "Source",
      hideBelow: "lg",
      cell: (row) => (
        <Link to={`/admin/sql-executions/${row.execution_id}`} className="font-mono text-xs text-accent-text hover:underline">
          {row.execution_id.slice(0, 8)}
        </Link>
      ),
    },
    { id: "actions", header: <span className="sr-only">Actions</span>, align: "right", cell: (row) => <HistoryActions job={row} /> },
  ];

  return (
    <div className="space-y-4">
      <div className="flex flex-col gap-3 sm:flex-row sm:flex-wrap sm:items-center">
        <Select aria-label="Filter by status" value={status} onChange={(e) => { setStatus(e.target.value as ExportStatus | ""); setPage(0); }} className="sm:w-44">
          <option value="">Any status</option>
          {STATUS_FILTERS.map((value) => (
            <option key={value} value={value}>
              {EXPORT_STATUS[value].label}
            </option>
          ))}
        </Select>
        <Select aria-label="Filter by content" value={source} onChange={(e) => { setSource(e.target.value as ExportSourceType | ""); setPage(0); }} className="sm:w-44">
          <option value="">Any content</option>
          {SOURCES.map((value) => (
            <option key={value} value={value}>
              {SOURCE_LABEL[value]}
            </option>
          ))}
        </Select>
        <Select aria-label="Filter by format" value={format} onChange={(e) => { setFormat(e.target.value as ExportFormat | ""); setPage(0); }} className="sm:w-40">
          <option value="">Any format</option>
          {ALL_FORMATS.map((value) => (
            <option key={value} value={value}>
              {FORMAT_LABEL[value]}
            </option>
          ))}
        </Select>
      </div>
      <DataTable
        caption="Your exports"
        columns={columns}
        rows={history.data?.items}
        getRowId={(row) => row.export_id}
        loading={history.isPending}
        loadingLabel="Loading exports"
        error={history.isError ? exportErrorMessage(history.error, "Exports could not be loaded.") : null}
        onRetry={() => void history.refetch()}
        retrying={history.isFetching}
        empty={{
          icon: FileDown,
          title: filtered ? "No exports match" : "No exports yet",
          description: filtered ? "Try a different filter." : "Use Export on a query result, an answer or a chart to create one.",
        }}
        footer={history.data && <Pagination page={page} pageSize={EXPORTS_PAGE_SIZE} total={history.data.total} onPage={setPage} itemLabel="Exports" />}
      />
    </div>
  );
}

/** Your own exports (download, cancel) and, for administrators, export limits and retention. */
export function ExportsPage() {
  useDocumentTitle("Export history");
  const { hasPermission } = usePermissions();
  const options = useExportOptions();
  const canExport = hasPermission("ai.sql.result.export");
  const canReadSettings = hasPermission("settings:read");
  return (
    <div className="space-y-6">
      <PageHeader
        title="Export history"
        description={`Files you exported from query results, answers and charts. Only you can download them, and only while your permissions still allow it${
          options.data ? `; they are deleted after ${options.data.retention_hours} hours` : ""
        }.`}
      />
      {canExport && <ExportHistory />}
      {canReadSettings && (
        <p className="text-sm text-fg-muted">
          Export formats, limits and retention are in{" "}
          <Link to="/admin/settings?tab=exports" className="text-accent-text hover:underline">
            Installation settings
          </Link>
          .
        </p>
      )}
    </div>
  );
}
