import { RefreshCw } from "lucide-react";
import { Link } from "react-router";

import { Alert } from "@/components/ui/Alert";
import { Button } from "@/components/ui/Button";
import { Card } from "@/components/ui/Card";
import { PageHeader } from "@/components/ui/Layout";
import { SkeletonText } from "@/components/ui/Skeleton";
import { StatusIndicator, type StatusTone } from "@/components/ui/StatusIndicator";
import { useSystemHealth } from "@/features/admin/hooks";
import { usePermissions } from "@/features/permissions/permissionsContext";
import { useDocumentTitle } from "@/hooks/useDocumentTitle";
import type { ComponentStatus } from "@/types/admin";
import { errorMessage } from "@/utils/errors";
import { formatDateTime, formatEventType, humanize } from "@/utils/format";

const STATUS: Record<ComponentStatus, { tone: StatusTone; label: string }> = {
  ok: { tone: "success", label: "OK" },
  degraded: { tone: "warning", label: "Degraded" },
  unavailable: { tone: "danger", label: "Unavailable" },
  not_configured: { tone: "neutral", label: "Not configured" },
};

const COMPONENT_LABEL: Record<string, string> = {
  database: "Database",
  ai_provider: "AI provider",
  connectors: "Company API connectors",
  encryption: "Credential encryption",
  export_worker: "Export worker",
};

/** The state of the installation's parts and the most recent failures and denials. */
export function SystemHealthPage() {
  useDocumentTitle("System health");
  const health = useSystemHealth();
  const { hasPermission } = usePermissions();
  const canOpenAudit = hasPermission("audit.read");
  const data = health.data;
  return (
    <div className="space-y-6">
      <PageHeader
        title="System health"
        description="Checked from configuration and recorded activity; no test request is sent to the AI provider or company APIs."
        actions={
          <Button variant="secondary" size="sm" loading={health.isFetching} onClick={() => void health.refetch()}>
            <RefreshCw aria-hidden="true" className="h-4 w-4" /> Refresh
          </Button>
        }
      />
      {health.isPending && <SkeletonText lines={6} />}
      {health.isError && <Alert tone="error">{errorMessage(health.error, "System health could not be loaded.")}</Alert>}
      {data && (
        <>
          <Card title="Components" description={`Checked ${formatDateTime(data.checked_at)}.`}>
            <ul className="divide-y divide-line">
              {data.components.map((component) => (
                <li key={component.name} className="flex flex-col gap-1 py-3 sm:flex-row sm:items-center sm:justify-between sm:gap-4">
                  <div className="min-w-0">
                    <p className="text-sm font-medium text-fg">{COMPONENT_LABEL[component.name] ?? humanize(component.name)}</p>
                    <p className="text-xs text-fg-muted">{component.message}</p>
                  </div>
                  <StatusIndicator tone={STATUS[component.status].tone} label={STATUS[component.status].label} />
                </li>
              ))}
            </ul>
          </Card>
          <Card
            title="Recent errors"
            description={`${data.errors_last_24h} failures and denials in the last 24 hours.`}
            actions={
              canOpenAudit ? (
                <Link to="/admin/audit" className="text-sm text-accent-text hover:underline">
                  Open audit log
                </Link>
              ) : undefined
            }
          >
            {data.recent_errors.length === 0 ? (
              <p className="text-sm text-fg-muted">No recent errors.</p>
            ) : (
              <ul className="divide-y divide-line" aria-label="Recent errors">
                {data.recent_errors.map((error) => (
                  <li key={error.record_id} className="flex flex-col gap-1 py-2.5 sm:flex-row sm:items-center sm:justify-between sm:gap-4">
                    <div className="min-w-0">
                      <p className="text-sm text-fg">{formatEventType(error.action)}</p>
                      <p className="text-xs text-fg-muted">
                        {error.source_label}
                        {error.resource_type ? ` · ${humanize(error.resource_type)}` : ""} · {formatDateTime(error.occurred_at)}
                      </p>
                    </div>
                    <StatusIndicator tone={error.outcome === "denied" ? "warning" : "danger"} label={error.outcome === "denied" ? "Denied" : "Failure"} />
                  </li>
                ))}
              </ul>
            )}
          </Card>
        </>
      )}
    </div>
  );
}
