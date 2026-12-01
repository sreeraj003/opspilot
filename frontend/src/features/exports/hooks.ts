import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import { isActive } from "@/features/exports/labels";
import { saveBlob } from "@/features/exports/saveFile";
import { useApiClient } from "@/hooks/useApiClient";
import * as api from "@/services/exportService";
import type { CreateExportRequest, ExportConfigValues, ExportJob, ExportQuery } from "@/types/exports";

export const exportKeys = {
  all: ["exports"] as const,
  options: ["exports", "options"] as const,
  history: (query: ExportQuery) => ["exports", "history", query] as const,
  detail: (exportId: string) => ["exports", "detail", exportId] as const,
  config: ["exports", "config"] as const,
};

/** Poll interval for a queued or running export. */
export const EXPORT_POLL_MS = 1000;

/** What this user can export (to show only usable actions; the server checks every request). */
export function useExportOptions(enabled = true) {
  const client = useApiClient();
  return useQuery({
    queryKey: exportKeys.options,
    queryFn: ({ signal }) => api.getExportOptions(client, signal),
    enabled,
    staleTime: 60_000,
  });
}

export function useExportHistory(query: ExportQuery) {
  const client = useApiClient();
  return useQuery({
    queryKey: exportKeys.history(query),
    queryFn: ({ signal }) => api.listExports(client, query, signal),
    // Keep queued and running exports moving without a manual refresh.
    refetchInterval: (state) => (state.state.data?.items.some((job) => isActive(job.status)) ? EXPORT_POLL_MS * 2 : false),
  });
}

/** One export, polled while it is queued or generating. */
export function useExportJob(exportId: string | null) {
  const client = useApiClient();
  return useQuery({
    queryKey: exportKeys.detail(exportId ?? ""),
    queryFn: ({ signal }) => api.getExport(client, exportId!, signal),
    enabled: Boolean(exportId),
    refetchInterval: (state) => (state.state.data && isActive(state.state.data.status) ? EXPORT_POLL_MS : false),
  });
}

export function useCreateExport() {
  const client = useApiClient();
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (input: CreateExportRequest) => api.createExport(client, input),
    onSuccess: (job) => {
      queryClient.setQueryData(exportKeys.detail(job.export_id), job);
      void queryClient.invalidateQueries({ queryKey: ["exports", "history"] });
    },
  });
}

/** Downloads a completed export and saves it under the server's file name. */
export function useDownloadExport() {
  const client = useApiClient();
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: async (job: Pick<ExportJob, "export_id" | "file_name" | "format">) => {
      const blob = await api.downloadExport(client, job.export_id);
      saveBlob(blob, job.file_name ?? `opspilot-export.${job.format}`);
      return job.export_id;
    },
    // A download can change the job (download count, or revoked/expired when access changed).
    onSettled: (_data, _error, job) => {
      void queryClient.invalidateQueries({ queryKey: exportKeys.detail(job.export_id) });
      void queryClient.invalidateQueries({ queryKey: ["exports", "history"] });
    },
  });
}

export function useCancelExport() {
  const client = useApiClient();
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (exportId: string) => api.cancelExport(client, exportId),
    onSuccess: (job) => {
      queryClient.setQueryData(exportKeys.detail(job.export_id), job);
      void queryClient.invalidateQueries({ queryKey: ["exports", "history"] });
    },
  });
}

export function useExportConfig(enabled = true) {
  const client = useApiClient();
  return useQuery({
    queryKey: exportKeys.config,
    queryFn: ({ signal }) => api.getExportConfig(client, signal),
    enabled,
  });
}

export function useUpdateExportConfig() {
  const client = useApiClient();
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (values: ExportConfigValues) => api.updateExportConfig(client, values),
    onSuccess: (config) => {
      queryClient.setQueryData(exportKeys.config, config);
      void queryClient.invalidateQueries({ queryKey: exportKeys.options });
    },
  });
}

export function useRunExportCleanup() {
  const client = useApiClient();
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: () => api.runExportCleanup(client),
    onSuccess: () => void queryClient.invalidateQueries({ queryKey: ["exports", "history"] }),
  });
}
