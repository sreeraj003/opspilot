import type { ApiClient } from "@/services/apiClient";
import type { ExecutionPage, ExecutionQuery, QueryExecutionResult } from "@/types/queryExecution";

/**
 * Typed calls to the Module 12 APIs. Execution sends only the approval id: the server loads the approved SQL,
 * the connector and the user from its own records.
 */

const enc = encodeURIComponent;

export function executeApproval(client: ApiClient, approvalId: string): Promise<QueryExecutionResult> {
  return client.post(`/api/v1/ai/sql/approvals/${enc(approvalId)}/execute`, {});
}

export function getExecution(client: ApiClient, executionId: string, signal?: AbortSignal): Promise<QueryExecutionResult> {
  return client.get(`/api/v1/ai/sql/executions/${enc(executionId)}`, { signal });
}

export function listExecutions(client: ApiClient, query: ExecutionQuery, signal?: AbortSignal): Promise<ExecutionPage> {
  const params = new URLSearchParams({ offset: String(query.offset), limit: String(query.limit) });
  if (query.status) params.set("status", query.status);
  if (query.from) params.set("from", query.from);
  if (query.to) params.set("to", query.to);
  if (query.scope) params.set("scope", query.scope);
  return client.get(`/api/v1/ai/sql/executions?${params.toString()}`, { signal });
}

/** The result as CSV (needs the export permission on the server; the browser only saves the file). */
export function exportExecution(client: ApiClient, executionId: string): Promise<Blob> {
  return client.get(`/api/v1/ai/sql/executions/${enc(executionId)}/export`, { asBlob: true, headers: { Accept: "text/csv" } });
}
