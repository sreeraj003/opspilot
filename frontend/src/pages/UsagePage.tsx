import { Cable } from "lucide-react";
import { useState } from "react";
import { Link } from "react-router";

import { Alert } from "@/components/ui/Alert";
import { Card } from "@/components/ui/Card";
import { DataTable, type DataTableColumn } from "@/components/ui/DataTable";
import { Select } from "@/components/ui/Input";
import { PageHeader } from "@/components/ui/Layout";
import { SkeletonText } from "@/components/ui/Skeleton";
import { StatusIndicator } from "@/components/ui/StatusIndicator";
import { useConnectorHealth, useUsageSummary, useUsageTimeseries } from "@/features/admin/hooks";
import { useRange, type RangePreset } from "@/features/admin/range";
import { RangeSelect } from "@/features/admin/RangeSelect";
import { count, ms, percent } from "@/features/admin/format";
import { StatTile } from "@/features/admin/StatTile";
import { UsageChart } from "@/features/admin/UsageChart";
import { ChartContainer } from "@/features/visualizations/components/ChartContainer";
import { useDocumentTitle } from "@/hooks/useDocumentTitle";
import type { ConnectorHealth, TimeseriesMetric, UsageRange, UsageSummary } from "@/types/admin";
import { errorMessage } from "@/utils/errors";
import { formatDateTime, humanize } from "@/utils/format";

const METRICS: { id: TimeseriesMetric; label: string }[] = [
  { id: "ai_requests", label: "AI requests" },
  { id: "ai_failures", label: "Failed AI requests" },
  { id: "ai_tokens", label: "AI tokens (reported)" },
  { id: "ai_latency_avg", label: "Average AI latency" },
  { id: "query_executions", label: "Query executions" },
  { id: "query_failures", label: "Failed query executions" },
  { id: "query_latency_avg", label: "Average query duration" },
  { id: "connector_requests", label: "Connector calls" },
  { id: "connector_failures", label: "Failed connector calls" },
  { id: "exports", label: "Exports" },
  { id: "export_failures", label: "Failed exports" },
  { id: "active_users", label: "Active users" },
  { id: "sign_ins", label: "Sign-ins" },
  { id: "failed_sign_ins", label: "Failed sign-ins" },
];

/** Hourly buckets for a day, daily buckets otherwise (the server allows hourly ranges of up to 14 days). */
function intervalFor(preset: RangePreset) {
  return preset === "24h" ? "hour" : "day";
}

function MetricChart({ metric, range, preset, onMetric }: { metric: TimeseriesMetric; range: UsageRange; preset: RangePreset; onMetric: (metric: TimeseriesMetric) => void }) {
  const series = useUsageTimeseries(metric, range, intervalFor(preset));
  const label = METRICS.find((item) => item.id === metric)!.label;
  return (
    <ChartContainer
      title={label}
      chartType={series.data?.unit === "ms" ? "line" : "bar"}
      description={series.data ? `Per ${series.data.interval}, ${series.data.timezone}. Gaps mean nothing could be measured.` : undefined}
      toolbar={
        <Select aria-label="Metric" size="sm" value={metric} onChange={(event) => onMetric(event.target.value as TimeseriesMetric)}>
          {METRICS.map((item) => (
            <option key={item.id} value={item.id}>
              {item.label}
            </option>
          ))}
        </Select>
      }
    >
      {series.isPending && <SkeletonText lines={5} />}
      {series.isError && <Alert tone="error">{errorMessage(series.error, "The chart could not be loaded.")}</Alert>}
      {series.data && <UsageChart series={series.data} />}
    </ChartContainer>
  );
}

function Summary({ data }: { data: UsageSummary }) {
  const ai = data.ai;
  const tokenNote = ai.requests === 0 ? undefined : ai.token_usage_available ? `Reported for ${ai.requests_with_usage} of ${ai.requests} requests` : "The provider reported no token counts";
  return (
    <div className="space-y-6">
      <section aria-label="Overview" className="grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
        <StatTile label="Active users" value={count(data.users.active_users)} note={`${data.users.sign_ins} sign-ins, ${data.users.failed_sign_ins} failed`} />
        <StatTile label="AI requests" value={count(ai.requests)} note={`${ai.failed} failed`} />
        <StatTile label="Query executions" value={count(data.queries.executions)} note={`${data.queries.rejected} rejected before running`} />
        <StatTile label="Errors" value={count(data.errors)} note="Failed AI requests, queries, connector calls, exports and sign-ins" />
      </section>
      <Card title="AI provider" description="From the recorded AI requests. Token counts appear only when the provider reported them.">
        <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
          <StatTile label="AI success rate" value={percent(ai.success_rate)} unavailable="No requests" />
          <StatTile label="Average AI latency" value={ms(ai.avg_latency_ms)} note={ai.p95_latency_ms !== null ? `95th percentile ${ms(ai.p95_latency_ms)}` : undefined} unavailable="No requests" />
          <StatTile label="Total tokens" value={count(ai.total_tokens)} note={tokenNote} />
          <StatTile label="Cost" value={null} unavailable="Not available" note={ai.cost.reason} />
        </div>
        {ai.by_provider.length > 0 && (
          <table className="mt-4 w-full text-sm">
            <caption className="sr-only">AI requests by model</caption>
            <thead>
              <tr className="text-left text-xs text-fg-muted">
                <th className="py-1 font-medium">Model</th>
                <th className="py-1 text-right font-medium">Requests</th>
                <th className="py-1 text-right font-medium">Failed</th>
                <th className="py-1 text-right font-medium">Tokens</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-line">
              {ai.by_provider.map((row) => (
                <tr key={`${row.provider}-${row.model}`}>
                  <td className="py-1.5 break-all">
                    <span className="font-mono text-xs">{row.model}</span> <span className="text-xs text-fg-muted">({humanize(row.provider)})</span>
                  </td>
                  <td className="py-1.5 text-right tabular-nums">{row.requests}</td>
                  <td className="py-1.5 text-right tabular-nums">{row.failed}</td>
                  <td className="py-1.5 text-right tabular-nums">{row.total_tokens === null ? <span className="text-fg-muted">Not reported</span> : row.total_tokens.toLocaleString()}</td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </Card>
      <div className="grid gap-6 lg:grid-cols-3">
        <Card title="Queries" description="Approved SQL sent to the company API.">
          <div className="grid gap-3">
            <StatTile label="Query success rate" value={percent(data.queries.success_rate)} unavailable="No finished executions" />
            <StatTile label="Average query duration" value={ms(data.queries.avg_duration_ms)} unavailable="No finished executions" />
            <StatTile label="Rows returned" value={count(data.queries.rows_returned)} note={`${data.queries.failed + data.queries.timed_out} failed or timed out, ${data.queries.in_progress} in progress`} />
          </div>
        </Card>
        <Card title="Connectors" description="Calls to company APIs.">
          <div className="grid gap-3">
            <StatTile label="Connector calls" value={count(data.connectors.requests)} note={`${data.connectors.configured} connectors, ${data.connectors.active} active`} />
            <StatTile label="Connector failure rate" value={percent(data.connectors.failure_rate)} unavailable="No calls" note={`${data.connectors.failures} failed, ${data.connectors.rejected} refused`} />
            <StatTile label="Average call duration" value={ms(data.connectors.avg_duration_ms)} unavailable="No calls" />
          </div>
        </Card>
        <Card title="Exports" description="Files generated from results, answers and charts.">
          <div className="grid gap-3">
            <StatTile label="Exports requested" value={count(data.exports.requested)} note={`${data.exports.completed} completed, ${data.exports.in_progress} in progress`} />
            <StatTile label="Failed exports" value={count(data.exports.failed)} note={`${data.exports.cancelled} cancelled, ${data.exports.revoked} revoked`} />
            <StatTile label="Downloads" value={count(data.exports.downloads)} />
          </div>
        </Card>
      </div>
    </div>
  );
}

function ConnectorTable({ range }: { range: UsageRange }) {
  const health = useConnectorHealth(range);
  const columns: DataTableColumn<ConnectorHealth>[] = [
    {
      id: "name",
      header: "Connector",
      cell: (row) => (
        <Link to={`/admin/connectors/${row.id}`} className="font-medium text-accent-text hover:underline">
          {row.name}
        </Link>
      ),
    },
    {
      id: "test",
      header: "Last test",
      cell: (row) => (
        <StatusIndicator
          tone={row.last_test_status === "passed" ? "success" : row.last_test_status === "failed" ? "danger" : "neutral"}
          label={`${humanize(row.last_test_status)}${row.last_error_category ? ` (${humanize(row.last_error_category)})` : ""}`}
        />
      ),
    },
    { id: "calls", header: "Calls", align: "right", cell: (row) => row.requests },
    { id: "rate", header: "Failure rate", align: "right", cell: (row) => percent(row.failure_rate) ?? <span className="text-fg-muted">No calls</span> },
    { id: "duration", header: "Average", align: "right", hideBelow: "md", cell: (row) => ms(row.avg_duration_ms) ?? "—" },
    { id: "failure", header: "Last failure", hideBelow: "lg", cell: (row) => formatDateTime(row.last_failure_at, undefined, "None") },
  ];
  return (
    <DataTable
      caption="Connector health"
      columns={columns}
      rows={health.data?.items}
      getRowId={(row) => row.id}
      loading={health.isPending}
      loadingLabel="Loading connector health"
      error={health.isError ? errorMessage(health.error, "Connector health could not be loaded.") : null}
      onRetry={() => void health.refetch()}
      retrying={health.isFetching}
      empty={{ icon: Cable, title: "No connectors", description: "Connectors appear here once they are configured." }}
    />
  );
}

/** Usage from persisted records only: AI requests and reported tokens, queries, connectors, exports and active users. */
export function UsagePage() {
  useDocumentTitle("Usage");
  const { preset, range, setPreset } = useRange("7d");
  const [primary, setPrimary] = useState<TimeseriesMetric>("ai_requests");
  const [secondary, setSecondary] = useState<TimeseriesMetric>("query_executions");
  const summary = useUsageSummary(range);
  return (
    <div className="space-y-6">
      <PageHeader
        title="Usage"
        description="Measured from recorded activity only. A value that was never recorded is shown as not reported, never as zero."
        actions={<RangeSelect value={preset} onChange={setPreset} className="w-44" />}
      />
      {summary.isPending && <SkeletonText lines={6} />}
      {summary.isError && <Alert tone="error">{errorMessage(summary.error, "Usage could not be loaded.")}</Alert>}
      {summary.data && <Summary data={summary.data} />}
      <div className="grid gap-6 xl:grid-cols-2">
        <MetricChart metric={primary} range={range} preset={preset} onMetric={setPrimary} />
        <MetricChart metric={secondary} range={range} preset={preset} onMetric={setSecondary} />
      </div>
      <section className="space-y-3" aria-label="Connector health">
        <h2 className="text-base font-semibold text-fg">Connector health</h2>
        <ConnectorTable range={range} />
      </section>
    </div>
  );
}
