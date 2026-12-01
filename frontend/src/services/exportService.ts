import type { ApiClient } from "@/services/apiClient";
import type {
  CleanupResult,
  CreateExportRequest,
  ExportConfig,
  ExportConfigValues,
  ExportJob,
  ExportOptions,
  ExportPage,
  ExportQuery,
  ExportStatusView,
} from "@/types/exports";

/**
 * Typed calls to the Module 16 export APIs. A create request carries ids and a format only; the server loads and
 * re-authorizes the persisted result, answer or chart itself, and checks permissions again at download.
 */

const enc = encodeURIComponent;

export function getExportOptions(client: ApiClient, signal?: AbortSignal): Promise<ExportOptions> {
  return client.get("/api/v1/exports/options", { signal });
}

export function createExport(client: ApiClient, input: CreateExportRequest): Promise<ExportJob> {
  return client.post("/api/v1/exports", input);
}

export function getExport(client: ApiClient, exportId: string, signal?: AbortSignal): Promise<ExportJob> {
  return client.get(`/api/v1/exports/${enc(exportId)}`, { signal });
}

export function getExportStatus(client: ApiClient, exportId: string, signal?: AbortSignal): Promise<ExportStatusView> {
  return client.get(`/api/v1/exports/${enc(exportId)}/status`, { signal });
}

export function listExports(client: ApiClient, query: ExportQuery, signal?: AbortSignal): Promise<ExportPage> {
  const params = new URLSearchParams({ offset: String(query.offset), limit: String(query.limit) });
  if (query.status) params.set("status", query.status);
  if (query.source_type) params.set("source_type", query.source_type);
  if (query.format) params.set("format", query.format);
  return client.get(`/api/v1/exports?${params.toString()}`, { signal });
}

export function cancelExport(client: ApiClient, exportId: string): Promise<ExportJob> {
  return client.post(`/api/v1/exports/${enc(exportId)}/cancel`);
}

/** The generated file. The server re-checks ownership and current permissions on every download. */
export function downloadExport(client: ApiClient, exportId: string): Promise<Blob> {
  return client.get(`/api/v1/exports/${enc(exportId)}/download`, { asBlob: true });
}

export function getExportConfig(client: ApiClient, signal?: AbortSignal): Promise<ExportConfig> {
  return client.get("/api/v1/exports/config", { signal });
}

export function updateExportConfig(client: ApiClient, values: ExportConfigValues): Promise<ExportConfig> {
  return client.request("/api/v1/exports/config", { method: "PUT", body: values });
}

export function runExportCleanup(client: ApiClient): Promise<CleanupResult> {
  return client.post("/api/v1/exports/cleanup");
}
