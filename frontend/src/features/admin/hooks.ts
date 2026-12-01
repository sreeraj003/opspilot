import { keepPreviousData, useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import { aiKeys } from "@/features/ai/hooks";
import { exportKeys } from "@/features/exports/hooks";
import { useApiClient } from "@/hooks/useApiClient";
import * as api from "@/services/adminService";
import type { AuditQuery, SettingsSectionName, SettingValues, TimeseriesMetric, UsageInterval, UsageRange } from "@/types/admin";

export const adminKeys = {
  settings: ["admin", "settings"] as const,
  profile: ["installation", "profile"] as const,
  facets: ["admin", "audit", "facets"] as const,
  audit: (query: AuditQuery) => ["admin", "audit", "records", query] as const,
  auditRecord: (id: string) => ["admin", "audit", "record", id] as const,
  retention: ["admin", "audit", "retention"] as const,
  usageSummary: (range: UsageRange) => ["admin", "usage", "summary", range] as const,
  timeseries: (metric: TimeseriesMetric, range: UsageRange, interval: UsageInterval) =>
    ["admin", "usage", "timeseries", metric, range, interval] as const,
  connectors: (range: UsageRange) => ["admin", "usage", "connectors", range] as const,
  health: ["admin", "usage", "health"] as const,
};

// --- settings ------------------------------------------------------------------------------------------------

export function useInstallationSettings() {
  const client = useApiClient();
  return useQuery({ queryKey: adminKeys.settings, queryFn: ({ signal }) => api.getInstallationSettings(client, signal) });
}

/** Name, timezone, locale and currency of the installation (any signed-in user). */
export function useInstallationProfile(enabled = true) {
  const client = useApiClient();
  return useQuery({
    queryKey: adminKeys.profile,
    queryFn: ({ signal }) => api.getInstallationProfile(client, signal),
    enabled,
    staleTime: 5 * 60_000,
    retry: false,
  });
}

/** Settings affect other screens (AI provider, export limits, retention, the header): refresh what depends on them. */
function useSettingsInvalidation() {
  const queryClient = useQueryClient();
  return () => {
    void queryClient.invalidateQueries({ queryKey: adminKeys.settings });
    void queryClient.invalidateQueries({ queryKey: adminKeys.profile });
    void queryClient.invalidateQueries({ queryKey: adminKeys.retention });
    void queryClient.invalidateQueries({ queryKey: aiKeys.all });
    void queryClient.invalidateQueries({ queryKey: exportKeys.all });
  };
}

export function useValidateSettings() {
  const client = useApiClient();
  return useMutation({
    mutationFn: ({ section, values }: { section: SettingsSectionName; values: SettingValues }) => api.validateSettings(client, section, values),
  });
}

export function useUpdateSettings() {
  const client = useApiClient();
  const invalidate = useSettingsInvalidation();
  return useMutation({
    mutationFn: ({ section, values }: { section: SettingsSectionName; values: SettingValues }) => api.updateSettings(client, section, values),
    onSuccess: invalidate,
  });
}

export function useSetProviderKey() {
  const client = useApiClient();
  const invalidate = useSettingsInvalidation();
  return useMutation({
    mutationFn: ({ provider, apiKey }: { provider: string; apiKey: string }) => api.setProviderKey(client, provider, apiKey),
    onSuccess: invalidate,
  });
}

export function useClearProviderKey() {
  const client = useApiClient();
  const invalidate = useSettingsInvalidation();
  return useMutation({ mutationFn: (provider: string) => api.clearProviderKey(client, provider), onSuccess: invalidate });
}

export function useTestAISettings() {
  const client = useApiClient();
  return useMutation({ mutationFn: (values: SettingValues) => api.testAISettings(client, values) });
}

// --- audit ---------------------------------------------------------------------------------------------------

export function useAuditFacets() {
  const client = useApiClient();
  return useQuery({ queryKey: adminKeys.facets, queryFn: ({ signal }) => api.getAuditFacets(client, signal), staleTime: 10 * 60_000 });
}

export function useAuditRecords(query: AuditQuery) {
  const client = useApiClient();
  return useQuery({
    queryKey: adminKeys.audit(query),
    queryFn: ({ signal }) => api.searchAudit(client, query, signal),
    placeholderData: keepPreviousData,
  });
}

export function useAuditRecord(recordId: string | null) {
  const client = useApiClient();
  return useQuery({
    queryKey: adminKeys.auditRecord(recordId ?? ""),
    queryFn: ({ signal }) => api.getAuditRecord(client, recordId!, signal),
    enabled: Boolean(recordId),
  });
}

export function useRetentionStatus() {
  const client = useApiClient();
  return useQuery({ queryKey: adminKeys.retention, queryFn: ({ signal }) => api.getRetentionStatus(client, signal) });
}

export function useApplyRetention() {
  const client = useApiClient();
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: () => api.applyRetention(client),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ["admin", "audit"] });
      void queryClient.invalidateQueries({ queryKey: ["admin", "usage"] });
    },
  });
}

// --- usage ---------------------------------------------------------------------------------------------------

export function useUsageSummary(range: UsageRange) {
  const client = useApiClient();
  return useQuery({
    queryKey: adminKeys.usageSummary(range),
    queryFn: ({ signal }) => api.getUsageSummary(client, range, signal),
    placeholderData: keepPreviousData,
  });
}

export function useUsageTimeseries(metric: TimeseriesMetric, range: UsageRange, interval: UsageInterval) {
  const client = useApiClient();
  return useQuery({
    queryKey: adminKeys.timeseries(metric, range, interval),
    queryFn: ({ signal }) => api.getUsageTimeseries(client, metric, range, interval, signal),
    placeholderData: keepPreviousData,
  });
}

export function useConnectorHealth(range: UsageRange) {
  const client = useApiClient();
  return useQuery({
    queryKey: adminKeys.connectors(range),
    queryFn: ({ signal }) => api.getConnectorHealth(client, range, signal),
    placeholderData: keepPreviousData,
  });
}

export function useSystemHealth() {
  const client = useApiClient();
  return useQuery({ queryKey: adminKeys.health, queryFn: ({ signal }) => api.getSystemHealth(client, signal), refetchInterval: 60_000 });
}
