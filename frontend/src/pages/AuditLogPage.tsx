import { Eye, ScrollText, Trash2 } from "lucide-react";
import { useState } from "react";

import { Alert } from "@/components/ui/Alert";
import { Badge } from "@/components/ui/Badge";
import { Button } from "@/components/ui/Button";
import { Card } from "@/components/ui/Card";
import { DataTable, type DataTableColumn } from "@/components/ui/DataTable";
import { Dialog } from "@/components/ui/Dialog";
import { Input, Select } from "@/components/ui/Input";
import { PageHeader } from "@/components/ui/Layout";
import { Pagination } from "@/components/ui/Pagination";
import { SkeletonText } from "@/components/ui/Skeleton";
import { StatusIndicator, type StatusTone } from "@/components/ui/StatusIndicator";
import { useApplyRetention, useAuditFacets, useAuditRecord, useAuditRecords, useRetentionStatus } from "@/features/admin/hooks";
import { useRange } from "@/features/admin/range";
import { RangeSelect } from "@/features/admin/RangeSelect";
import { Row } from "@/features/ai/TestResult";
import { usePermissions } from "@/features/permissions/permissionsContext";
import { useDocumentTitle } from "@/hooks/useDocumentTitle";
import type { AuditActor, AuditOutcome, AuditRecord } from "@/types/admin";
import { errorMessage } from "@/utils/errors";
import { formatDateTime, formatEventType, humanize } from "@/utils/format";

export const AUDIT_PAGE_SIZE = 25;

const OUTCOME: Record<AuditOutcome, { tone: StatusTone; label: string }> = {
  success: { tone: "success", label: "Success" },
  failure: { tone: "danger", label: "Failure" },
  denied: { tone: "warning", label: "Denied" },
};

const UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;

function actorText(actor: AuditActor | null): string {
  if (!actor) return "System";
  return actor.full_name || actor.email || `User ${actor.id.slice(0, 8)}`;
}

function RecordDetail({ recordId, onClose }: { recordId: string | null; onClose: () => void }) {
  const record = useAuditRecord(recordId);
  const data = record.data;
  return (
    <Dialog open={recordId !== null} onClose={onClose} title="Audit record" size="lg" description="Sensitive values are redacted by the server.">
      {record.isPending && <SkeletonText lines={6} />}
      {record.isError && <Alert tone="error">{errorMessage(record.error, "The record could not be loaded.")}</Alert>}
      {data && (
        <div className="space-y-4 text-sm">
          <dl className="space-y-2">
            <Row label="Action">{formatEventType(data.action)}</Row>
            <Row label="Outcome">
              <StatusIndicator tone={OUTCOME[data.outcome].tone} label={OUTCOME[data.outcome].label} />
            </Row>
            <Row label="Area">{data.source_label}</Row>
            <Row label="When">{formatDateTime(data.occurred_at)}</Row>
            <Row label="Actor">
              {actorText(data.actor)}
              {data.actor?.email && data.actor.full_name ? <span className="block text-xs text-fg-muted">{data.actor.email}</span> : null}
            </Row>
            {data.resource_type && (
              <Row label="Resource">
                {humanize(data.resource_type)}
                {data.resource_id && <span className="block font-mono text-xs break-all text-fg-muted">{data.resource_id}</span>}
              </Row>
            )}
            {data.subject_user_id && (
              <Row label="Affected user">
                <span className="font-mono text-xs">{data.subject_user_id}</span>
              </Row>
            )}
            {data.request_id && (
              <Row label="Request id">
                <span className="font-mono text-xs">{data.request_id}</span>
              </Row>
            )}
          </dl>
          <div className="space-y-1">
            <p className="font-medium text-fg">Metadata</p>
            {data.metadata_restricted ? (
              <Alert tone="info">The metadata of this record needs an additional permission.</Alert>
            ) : (
              <pre className="max-h-80 overflow-auto rounded-md bg-surface-muted p-3 font-mono text-xs break-all whitespace-pre-wrap text-fg" aria-label="Record metadata">
                {JSON.stringify(data.metadata, null, 2)}
              </pre>
            )}
          </div>
        </div>
      )}
    </Dialog>
  );
}

function RetentionCard({ canManage }: { canManage: boolean }) {
  const status = useRetentionStatus();
  const apply = useApplyRetention();
  const data = status.data;
  const expired = data?.tables.reduce((sum, table) => sum + table.expired_records, 0) ?? 0;
  const days = (value: number | null) => (value === null ? "Kept indefinitely" : `${value} days`);
  return (
    <Card title="Retention" description="Records older than the retention periods are removed automatically. Retention is set in Installation settings.">
      {status.isPending && <SkeletonText lines={3} />}
      {status.isError && <Alert tone="error">{errorMessage(status.error, "Retention could not be loaded.")}</Alert>}
      {data && (
        <div className="space-y-3 text-sm">
          <dl className="space-y-2">
            <Row label="Audit records">{days(data.audit_retention_days)}</Row>
            <Row label="AI usage records">{days(data.usage_retention_days)}</Row>
            <Row label="Expired now">{`${expired}${data.tables.some((t) => t.expired_is_lower_bound) ? "+" : ""} records`}</Row>
            <Row label="Last run">{formatDateTime(data.last_run_at)}</Row>
          </dl>
          {apply.data && (
            <Alert tone="success">
              {Object.keys(apply.data.deleted).length === 0
                ? "Nothing had expired."
                : `Removed ${Object.values(apply.data.deleted).reduce((a, b) => a + b, 0)} records.`}
              {!apply.data.complete && " More remain; run it again to continue."}
            </Alert>
          )}
          {apply.isError && <Alert tone="error">{errorMessage(apply.error, "Retention could not run.")}</Alert>}
          {canManage && (
            <Button variant="secondary" size="sm" loading={apply.isPending} disabled={expired === 0} onClick={() => apply.mutate()}>
              <Trash2 aria-hidden="true" className="h-4 w-4" /> Remove expired records now
            </Button>
          )}
        </div>
      )}
    </Card>
  );
}

/** Read-only, redacted audit log across every module, with filters and a detail view. */
export function AuditLogPage() {
  useDocumentTitle("Audit log");
  const { hasPermission } = usePermissions();
  const facets = useAuditFacets();
  const { preset, range, setPreset } = useRange("7d");
  const [source, setSource] = useState("");
  const [action, setAction] = useState("");
  const [outcome, setOutcome] = useState<AuditOutcome | "">("");
  const [actor, setActor] = useState("");
  const [page, setPage] = useState(0);
  const [selected, setSelected] = useState<string | null>(null);

  const actorId = UUID.test(actor.trim()) ? actor.trim() : undefined;
  const records = useAuditRecords({
    offset: page * AUDIT_PAGE_SIZE,
    limit: AUDIT_PAGE_SIZE,
    date_from: range.date_from,
    source: source || undefined,
    action: action || undefined,
    outcome: outcome || undefined,
    actor_user_id: actorId,
  });
  const actions = facets.data?.sources.find((item) => item.name === source)?.actions ?? [];
  const filtered = source !== "" || action !== "" || outcome !== "" || actorId !== undefined;
  const filter = <T,>(setter: (value: T) => void) => (value: T) => {
    setter(value);
    setPage(0);
  };

  const columns: DataTableColumn<AuditRecord>[] = [
    { id: "when", header: "When", cell: (row) => <span className="whitespace-nowrap">{formatDateTime(row.occurred_at)}</span> },
    {
      id: "action",
      header: "Action",
      cell: (row) => (
        <div className="min-w-0">
          <p className="font-medium text-fg">{formatEventType(row.action)}</p>
          <p className="text-xs text-fg-muted">{row.source_label}</p>
        </div>
      ),
    },
    { id: "outcome", header: "Outcome", cell: (row) => <StatusIndicator tone={OUTCOME[row.outcome].tone} label={OUTCOME[row.outcome].label} /> },
    { id: "actor", header: "Actor", hideBelow: "md", cell: (row) => actorText(row.actor) },
    {
      id: "resource",
      header: "Resource",
      hideBelow: "lg",
      cell: (row) => (row.resource_type ? humanize(row.resource_type) : <span className="text-fg-muted">—</span>),
    },
    {
      id: "view",
      header: <span className="sr-only">Details</span>,
      align: "right",
      cell: (row) => (
        <Button size="sm" variant="ghost" aria-label={`View ${formatEventType(row.action)} record`} onClick={() => setSelected(row.id)}>
          <Eye aria-hidden="true" className="h-4 w-4" /> View
        </Button>
      ),
    },
  ];

  return (
    <div className="space-y-6">
      <PageHeader
        title="Audit log"
        description="Who did what, and with what outcome, across sign-in, access, schemas, connectors, AI, queries, exports and settings. Records cannot be changed or deleted here; secrets and query values are redacted."
      />
      <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-5">
        <RangeSelect value={preset} onChange={filter(setPreset)} />
        <Select
          aria-label="Filter by area"
          value={source}
          onChange={(event) => {
            setSource(event.target.value);
            setAction("");
            setPage(0);
          }}
        >
          <option value="">All areas</option>
          {facets.data?.sources.map((item) => (
            <option key={item.name} value={item.name}>
              {item.label}
            </option>
          ))}
        </Select>
        <Select aria-label="Filter by action" value={action} disabled={!source} onChange={(event) => filter(setAction)(event.target.value)}>
          <option value="">{source ? "All actions" : "Choose an area first"}</option>
          {actions.map((item) => (
            <option key={item} value={item}>
              {formatEventType(item)}
            </option>
          ))}
        </Select>
        <Select aria-label="Filter by outcome" value={outcome} onChange={(event) => filter(setOutcome)(event.target.value as AuditOutcome | "")}>
          <option value="">Any outcome</option>
          {(Object.keys(OUTCOME) as AuditOutcome[]).map((item) => (
            <option key={item} value={item}>
              {OUTCOME[item].label}
            </option>
          ))}
        </Select>
        <Input
          aria-label="Filter by actor id"
          placeholder="Actor user id"
          value={actor}
          onChange={(event) => filter(setActor)(event.target.value)}
          aria-invalid={actor.trim() !== "" && !actorId}
        />
      </div>
      {actor.trim() !== "" && !actorId && <p className="text-xs text-danger-text">Enter a full user id to filter by actor.</p>}
      <DataTable
        caption="Audit records"
        columns={columns}
        rows={records.data?.items}
        getRowId={(row) => row.id}
        loading={records.isPending}
        loadingLabel="Loading audit records"
        error={records.isError ? errorMessage(records.error, "Audit records could not be loaded.") : null}
        onRetry={() => void records.refetch()}
        retrying={records.isFetching}
        empty={{
          icon: ScrollText,
          title: filtered ? "No records match" : "No records in this period",
          description: filtered ? "Try different filters or a longer period." : "Choose a longer period.",
        }}
        footer={
          records.data && (
            <div className="space-y-2">
              <Pagination page={page} pageSize={AUDIT_PAGE_SIZE} total={records.data.total} onPage={setPage} itemLabel="Audit records" />
              {records.data.total_is_lower_bound && (
                <p className="text-xs text-fg-muted">
                  <Badge>{records.data.total}+</Badge> More records match than are counted. Narrow the filters to see older ones.
                </p>
              )}
            </div>
          )
        }
      />
      <RetentionCard canManage={hasPermission("audit.manage")} />
      <RecordDetail recordId={selected} onClose={() => setSelected(null)} />
    </div>
  );
}
