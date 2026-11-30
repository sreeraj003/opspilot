import { keepPreviousData, useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import { useApiClient } from "@/hooks/useApiClient";
import * as api from "@/services/queryExecutionService";
import type { ExecutionQuery, QueryExecutionResult } from "@/types/queryExecution";

export const queryExecutionKeys = {
  all: ["ai", "sql", "executions"] as const,
  list: (query: ExecutionQuery) => ["ai", "sql", "executions", "list", query] as const,
  detail: (executionId: string) => ["ai", "sql", "executions", "detail", executionId] as const,
};

/** Sends only the approval id. The server decides everything else and answers with the execution's state. */
export function useExecuteApproval() {
  const client = useApiClient();
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (approvalId: string) => api.executeApproval(client, approvalId),
    onSuccess: (result: QueryExecutionResult) => {
      queryClient.setQueryData(queryExecutionKeys.detail(result.execution_id), result);
      void queryClient.invalidateQueries({ queryKey: queryExecutionKeys.all, exact: false, refetchType: "none" });
      // The approval is now used: re-read its server state.
      void queryClient.invalidateQueries({ queryKey: ["ai", "sql", "security", "approval"] });
    },
  });
}

const IN_FLIGHT = new Set(["pending", "running"]);

/** One execution, re-read while it is still in flight. */
export function useExecution(executionId: string | undefined) {
  const client = useApiClient();
  return useQuery({
    queryKey: queryExecutionKeys.detail(executionId ?? ""),
    queryFn: ({ signal }) => api.getExecution(client, executionId!, signal),
    enabled: Boolean(executionId),
    refetchInterval: (query) => (query.state.data && IN_FLIGHT.has(query.state.data.status) ? 2_000 : false),
  });
}

export function useExecutionHistory(query: ExecutionQuery) {
  const client = useApiClient();
  return useQuery({
    queryKey: queryExecutionKeys.list(query),
    queryFn: ({ signal }) => api.listExecutions(client, query, signal),
    placeholderData: keepPreviousData,
  });
}

export function useExportExecution() {
  const client = useApiClient();
  return useMutation({ mutationFn: (executionId: string) => api.exportExecution(client, executionId) });
}
