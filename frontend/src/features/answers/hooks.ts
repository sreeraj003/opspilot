import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import { useApiClient } from "@/hooks/useApiClient";
import * as api from "@/services/answerService";
import type { AnswerView } from "@/types/answers";

export const answerKeys = {
  all: ["ai", "answers"] as const,
  detail: (answerId: string) => ["ai", "answers", "detail", answerId] as const,
  forExecution: (executionId: string) => ["ai", "answers", "execution", executionId] as const,
};

/** The answers already generated for one execution (no answer text; the latest is then read by id). */
export function useExecutionAnswers(executionId: string, enabled = true) {
  const client = useApiClient();
  return useQuery({
    queryKey: answerKeys.forExecution(executionId),
    queryFn: ({ signal }) => api.listAnswers(client, executionId, signal),
    enabled,
  });
}

export function useAnswer(answerId: string | undefined) {
  const client = useApiClient();
  return useQuery({
    queryKey: answerKeys.detail(answerId ?? ""),
    queryFn: ({ signal }) => api.getAnswer(client, answerId!, signal),
    enabled: Boolean(answerId),
  });
}

function useStoreAnswer() {
  const queryClient = useQueryClient();
  return (view: AnswerView) => {
    queryClient.setQueryData(answerKeys.detail(view.answer_id), view);
    void queryClient.invalidateQueries({ queryKey: answerKeys.forExecution(view.execution_id) });
  };
}

export function useGenerateAnswer() {
  const client = useApiClient();
  const store = useStoreAnswer();
  return useMutation({ mutationFn: (executionId: string) => api.generateAnswer(client, executionId), onSuccess: store });
}

export function useRegenerateAnswer() {
  const client = useApiClient();
  const store = useStoreAnswer();
  return useMutation({ mutationFn: (answerId: string) => api.regenerateAnswer(client, answerId), onSuccess: store });
}
