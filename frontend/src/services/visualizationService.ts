import type { ApiClient } from "@/services/apiClient";
import type {
  DrillDownOptions,
  DrillDownRequest,
  DrillDownView,
  SavedVisualizationView,
  UpdateVisualizationRequest,
  VisualizationConfig,
  VisualizationList,
  VisualizationSet,
} from "@/types/visualizations";

/**
 * Typed calls to the Module 15 APIs. Generation sends only the execution id; saving sends a configuration whose
 * server-owned parts the server rebuilds and validates against the delivered result. No call sends rows or SQL.
 */

const enc = encodeURIComponent;

export function generateVisualizations(client: ApiClient, executionId: string, signal?: AbortSignal): Promise<VisualizationSet> {
  return client.post("/api/v1/ai/visualizations/generate", { execution_id: executionId }, { signal });
}

export function listVisualizations(client: ApiClient, executionId: string, signal?: AbortSignal): Promise<VisualizationList> {
  return client.get(`/api/v1/ai/executions/${enc(executionId)}/visualizations`, { signal });
}

export function getVisualization(client: ApiClient, visualizationId: string, signal?: AbortSignal): Promise<SavedVisualizationView> {
  return client.get(`/api/v1/ai/visualizations/${enc(visualizationId)}`, { signal });
}

export function saveVisualization(
  client: ApiClient,
  input: { execution_id: string; answer_id?: string | null; config: VisualizationConfig },
): Promise<SavedVisualizationView> {
  return client.post("/api/v1/ai/visualizations", input);
}

export function updateVisualization(
  client: ApiClient,
  visualizationId: string,
  changes: UpdateVisualizationRequest,
): Promise<SavedVisualizationView> {
  return client.patch(`/api/v1/ai/visualizations/${enc(visualizationId)}`, changes);
}

export function deleteVisualization(client: ApiClient, visualizationId: string): Promise<void> {
  return client.delete(`/api/v1/ai/visualizations/${enc(visualizationId)}`);
}

/** Checks the selection against the result and lists permitted groupings; creates nothing. */
export function drillDownOptions(client: ApiClient, input: DrillDownRequest): Promise<DrillDownOptions> {
  return client.post("/api/v1/ai/visualizations/drilldown/options", input);
}

/** Creates a new business intent. Its SQL is generated, validated and approved again before anything runs. */
export function createDrillDown(client: ApiClient, input: DrillDownRequest): Promise<DrillDownView> {
  return client.post("/api/v1/ai/visualizations/drilldown", input);
}
