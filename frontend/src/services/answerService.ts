import type { ApiClient } from "@/services/apiClient";
import type { AnswerList, AnswerView } from "@/types/answers";

/**
 * Typed calls to the Module 13 APIs. Generation sends only the execution id: the server loads the stored
 * result itself and never accepts rows, values or SQL from the browser.
 */

const enc = encodeURIComponent;

export function generateAnswer(client: ApiClient, executionId: string): Promise<AnswerView> {
  return client.post("/api/v1/ai/answers/generate", { execution_id: executionId });
}

export function getAnswer(client: ApiClient, answerId: string, signal?: AbortSignal): Promise<AnswerView> {
  return client.get(`/api/v1/ai/answers/${enc(answerId)}`, { signal });
}

export function listAnswers(client: ApiClient, executionId: string, signal?: AbortSignal): Promise<AnswerList> {
  return client.get(`/api/v1/ai/executions/${enc(executionId)}/answers`, { signal });
}

export function regenerateAnswer(client: ApiClient, answerId: string): Promise<AnswerView> {
  return client.post(`/api/v1/ai/answers/${enc(answerId)}/regenerate`, {});
}
