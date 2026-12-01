import type { ReactNode } from "react";

import { StatusIndicator } from "@/components/ui/StatusIndicator";
import type { AIProviderTestResult } from "@/types/ai";
import { categoryLabel, tokens } from "@/features/ai/labels";
import { formatDateTime } from "@/utils/format";

export function Row({ label, children }: { label: string; children: ReactNode }) {
  return (
    <div className="flex flex-col gap-0.5 sm:flex-row sm:justify-between sm:gap-4">
      <dt className="text-fg-muted">{label}</dt>
      <dd className="min-w-0 break-words text-fg sm:text-right">{children}</dd>
    </div>
  );
}

/** The outcome of a provider test: one short request, with what the provider reported. */
export function TestResult({ result }: { result: AIProviderTestResult }) {
  const passed = result.status === "passed";
  return (
    <div className="space-y-3 text-sm" role="group" aria-label="Provider test result">
      <div className="flex flex-wrap items-center gap-2">
        <StatusIndicator tone={passed ? "success" : "danger"} label={passed ? "Test passed" : "Test failed"} />
        <span className="text-fg-muted">{result.message}</span>
      </div>
      <dl className="space-y-2">
        {result.error_category && <Row label="Problem">{categoryLabel(result.error_category)}</Row>}
        {result.model && (
          <Row label="Model">
            <span className="font-mono">{result.model}</span>
          </Row>
        )}
        {result.latency_ms !== null && <Row label="Latency">{result.latency_ms} ms</Row>}
        {result.attempts !== null && result.attempts > 1 && <Row label="Attempts">{result.attempts}</Row>}
        {result.finish_reason && <Row label="Finish reason">{result.finish_reason}</Row>}
        {passed && (
          <Row label="Token usage">
            {result.usage_available ? (
              `${tokens(result.input_tokens)} in, ${tokens(result.output_tokens)} out, ${tokens(result.total_tokens)} total`
            ) : (
              <span className="text-fg-muted">Not reported by the provider</span>
            )}
          </Row>
        )}
        {result.response_preview && (
          <Row label="Reply">
            <span className="font-mono text-xs">{result.response_preview}</span>
          </Row>
        )}
        {result.request_id && (
          <Row label="Request id">
            <span className="font-mono text-xs">{result.request_id}</span>
          </Row>
        )}
        <Row label="Tested">{formatDateTime(result.tested_at)}</Row>
      </dl>
    </div>
  );
}

