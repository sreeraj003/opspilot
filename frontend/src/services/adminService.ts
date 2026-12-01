import type { ApiClient } from "@/services/apiClient";
import type {
  AISettingsTestResult,
  AuditFacets,
  AuditPage,
  AuditQuery,
  AuditRecordDetail,
  ConnectorHealthList,
  InstallationProfile,
  InstallationSettings,
  RetentionRunResult,
  RetentionStatus,
  SettingSection,
  SettingsSectionName,
  SettingsValidationResult,
  SettingValues,
  SystemHealth,
  Timeseries,
  TimeseriesMetric,
  UsageInterval,
  UsageRange,
  UsageSummary,
} from "@/types/admin";

/**
 * Typed calls to the Module 17 administration APIs. No response carries a secret: API keys are write-only, and
 * the server checks every permission whatever the interface shows.
 */

const enc = encodeURIComponent;

function rangeParams(range: UsageRange, params = new URLSearchParams()): URLSearchParams {
  params.set("date_from", range.date_from);
  if (range.date_to) params.set("date_to", range.date_to);
  return params;
}

// --- settings ------------------------------------------------------------------------------------------------

export function getInstallationSettings(client: ApiClient, signal?: AbortSignal): Promise<InstallationSettings> {
  return client.get("/api/v1/admin/settings", { signal });
}

export function validateSettings(client: ApiClient, section: SettingsSectionName, values: SettingValues): Promise<SettingsValidationResult> {
  return client.post(`/api/v1/admin/settings/${enc(section)}/validate`, { values });
}

export function updateSettings(client: ApiClient, section: SettingsSectionName, values: SettingValues): Promise<SettingSection> {
  return client.request(`/api/v1/admin/settings/${enc(section)}`, { method: "PUT", body: { values } });
}

export function setProviderKey(client: ApiClient, provider: string, apiKey: string): Promise<void> {
  return client.request(`/api/v1/admin/settings/ai/credentials/${enc(provider)}`, { method: "PUT", body: { api_key: apiKey } });
}

export function clearProviderKey(client: ApiClient, provider: string): Promise<void> {
  return client.delete(`/api/v1/admin/settings/ai/credentials/${enc(provider)}`);
}

export function testAISettings(client: ApiClient, values: SettingValues): Promise<AISettingsTestResult> {
  return client.post("/api/v1/admin/settings/ai/test", { values });
}

export function getInstallationProfile(client: ApiClient, signal?: AbortSignal): Promise<InstallationProfile> {
  return client.get("/api/v1/installation/profile", { signal });
}

// --- audit ---------------------------------------------------------------------------------------------------

export function getAuditFacets(client: ApiClient, signal?: AbortSignal): Promise<AuditFacets> {
  return client.get("/api/v1/admin/audit/facets", { signal });
}

export function searchAudit(client: ApiClient, query: AuditQuery, signal?: AbortSignal): Promise<AuditPage> {
  const params = new URLSearchParams({ offset: String(query.offset), limit: String(query.limit) });
  for (const key of ["date_from", "date_to", "source", "action", "outcome", "actor_user_id", "resource_type", "resource_id"] as const) {
    const value = query[key];
    if (value) params.set(key, value);
  }
  return client.get(`/api/v1/admin/audit/records?${params.toString()}`, { signal });
}

export function getAuditRecord(client: ApiClient, recordId: string, signal?: AbortSignal): Promise<AuditRecordDetail> {
  return client.get(`/api/v1/admin/audit/records/${enc(recordId)}`, { signal });
}

export function getRetentionStatus(client: ApiClient, signal?: AbortSignal): Promise<RetentionStatus> {
  return client.get("/api/v1/admin/audit/retention", { signal });
}

export function applyRetention(client: ApiClient): Promise<RetentionRunResult> {
  return client.post("/api/v1/admin/audit/retention/apply");
}

// --- usage ---------------------------------------------------------------------------------------------------

export function getUsageSummary(client: ApiClient, range: UsageRange, signal?: AbortSignal): Promise<UsageSummary> {
  return client.get(`/api/v1/admin/usage/summary?${rangeParams(range).toString()}`, { signal });
}

export function getUsageTimeseries(
  client: ApiClient,
  metric: TimeseriesMetric,
  range: UsageRange,
  interval: UsageInterval,
  signal?: AbortSignal,
): Promise<Timeseries> {
  const params = rangeParams(range, new URLSearchParams({ metric, interval }));
  return client.get(`/api/v1/admin/usage/timeseries?${params.toString()}`, { signal });
}

export function getConnectorHealth(client: ApiClient, range: UsageRange, signal?: AbortSignal): Promise<ConnectorHealthList> {
  return client.get(`/api/v1/admin/usage/connectors?${rangeParams(range).toString()}`, { signal });
}

export function getSystemHealth(client: ApiClient, signal?: AbortSignal): Promise<SystemHealth> {
  return client.get("/api/v1/admin/usage/health", { signal });
}
