import { useParams } from "react-router";

import { Card } from "@/components/ui/Card";
import { ErrorState } from "@/components/ui/ErrorState";
import { PageHeader } from "@/components/ui/Layout";
import { SkeletonText } from "@/components/ui/Skeleton";
import { ExecutionResultView } from "@/features/queryExecution/ExecutionResultView";
import { useExecution } from "@/features/queryExecution/hooks";
import { useDocumentTitle } from "@/hooks/useDocumentTitle";
import { errorMessage } from "@/utils/errors";

export function QueryExecutionDetailPage() {
  useDocumentTitle("Query execution");
  const { executionId } = useParams();
  const execution = useExecution(executionId);
  return (
    <div className="space-y-6">
      <PageHeader title="Query execution" description="The outcome of one approved query, as the server recorded it." />
      <Card>
        {execution.isPending ? (
          <SkeletonText lines={4} />
        ) : execution.isError ? (
          <ErrorState
            title="Execution unavailable"
            message={errorMessage(execution.error, "This execution could not be loaded.")}
            onRetry={() => void execution.refetch()}
          />
        ) : (
          <ExecutionResultView result={execution.data} />
        )}
      </Card>
    </div>
  );
}
