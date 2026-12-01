import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import { useApiClient } from "@/hooks/useApiClient";
import * as api from "@/services/visualizationService";
import type { DrillDownRequest, SavedVisualizationView, UpdateVisualizationRequest, VisualizationConfig } from "@/types/visualizations";

export const visualizationKeys = {
  all: ["ai", "visualizations"] as const,
  generated: (executionId: string) => ["ai", "visualizations", "generated", executionId] as const,
  saved: (executionId: string) => ["ai", "visualizations", "saved", executionId] as const,
  detail: (visualizationId: string) => ["ai", "visualizations", "detail", visualizationId] as const,
};

/** Deterministic chart configurations for one execution (no AI call; the server reads the delivered result). */
export function useGeneratedVisualizations(executionId: string, enabled = true) {
  const client = useApiClient();
  return useQuery({
    queryKey: visualizationKeys.generated(executionId),
    queryFn: ({ signal }) => api.generateVisualizations(client, executionId, signal),
    enabled,
    staleTime: 5 * 60_000,
    retry: false,
  });
}

export function useSavedVisualizations(executionId: string, enabled = true) {
  const client = useApiClient();
  return useQuery({
    queryKey: visualizationKeys.saved(executionId),
    queryFn: ({ signal }) => api.listVisualizations(client, executionId, signal),
    enabled,
  });
}

export function useSavedVisualization(visualizationId: string | null) {
  const client = useApiClient();
  return useQuery({
    queryKey: visualizationKeys.detail(visualizationId ?? ""),
    queryFn: ({ signal }) => api.getVisualization(client, visualizationId!, signal),
    enabled: Boolean(visualizationId),
  });
}

function useStoreSaved() {
  const queryClient = useQueryClient();
  return (view: SavedVisualizationView) => {
    queryClient.setQueryData(visualizationKeys.detail(view.visualization_id), view);
    void queryClient.invalidateQueries({ queryKey: visualizationKeys.saved(view.execution_id) });
  };
}

export function useSaveVisualization() {
  const client = useApiClient();
  const store = useStoreSaved();
  return useMutation({
    mutationFn: (input: { execution_id: string; answer_id?: string | null; config: VisualizationConfig }) => api.saveVisualization(client, input),
    onSuccess: store,
  });
}

export function useUpdateVisualization() {
  const client = useApiClient();
  const store = useStoreSaved();
  return useMutation({
    mutationFn: ({ id, changes }: { id: string; changes: UpdateVisualizationRequest }) => api.updateVisualization(client, id, changes),
    onSuccess: store,
  });
}

export function useDeleteVisualization(executionId: string) {
  const client = useApiClient();
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (visualizationId: string) => api.deleteVisualization(client, visualizationId),
    onSuccess: (_, visualizationId) => {
      queryClient.removeQueries({ queryKey: visualizationKeys.detail(visualizationId) });
      void queryClient.invalidateQueries({ queryKey: visualizationKeys.saved(executionId) });
    },
  });
}

/** Checks a chart selection against the delivered result and lists permitted groupings; creates nothing. */
export function useDrillDownOptions(input: DrillDownRequest | null) {
  const client = useApiClient();
  return useQuery({
    queryKey: ["ai", "visualizations", "drilldown", input?.execution_id, input?.column, input?.value] as const,
    queryFn: () => api.drillDownOptions(client, input!),
    enabled: input !== null,
    retry: false,
    staleTime: 60_000,
  });
}

export function useCreateDrillDown() {
  const client = useApiClient();
  return useMutation({ mutationFn: (input: DrillDownRequest) => api.createDrillDown(client, input) });
}
