import { Ban, CircleHelp, Info, Loader2, RefreshCw, RotateCcw, Sparkles, UserRound } from "lucide-react";
import { useState, type ReactNode } from "react";

import { Alert } from "@/components/ui/Alert";
import { Badge } from "@/components/ui/Badge";
import { Button } from "@/components/ui/Button";
import { SkeletonText } from "@/components/ui/Skeleton";
import { StatusIndicator } from "@/components/ui/StatusIndicator";
import { isActive, useArtifacts } from "@/features/chat/hooks";
import {
  ARTIFACT_LABELS,
  ARTIFACT_ORDER,
  FAILURE_TITLES,
  PROGRESS_STEPS,
  STAGE_LABELS,
  STATUS,
  UNAVAILABLE_REASONS,
} from "@/features/chat/labels";
import { ExecutionResultView } from "@/features/queryExecution/ExecutionResultView";
import { useExecution } from "@/features/queryExecution/hooks";
import { SqlCode } from "@/features/sqlGeneration/SqlCode";
import type { ArtifactView, ChatMessage, ChatStage } from "@/types/chat";
import { cn } from "@/utils/cn";
import { errorMessage } from "@/utils/errors";
import { formatDateTime, formatTime } from "@/utils/format";

/** The user's own words. Always rendered as text (never as HTML). */
export function UserBubble({ message }: { message: ChatMessage }) {
  return (
    <li className="flex justify-end gap-2" aria-label="Your message">
      <div className="max-w-[85%] rounded-lg rounded-tr-sm bg-accent-subtle px-3.5 py-2.5 text-sm text-fg sm:max-w-[75%]">
        <p className="whitespace-pre-wrap break-words">{message.content}</p>
        <p className="mt-1 text-right text-[11px] text-fg-muted">
          <time dateTime={message.created_at}>{formatTime(message.created_at)}</time>
        </p>
      </div>
      <UserRound aria-hidden="true" className="mt-1 hidden h-6 w-6 shrink-0 rounded-full bg-surface-muted p-1 text-fg-muted sm:block" />
    </li>
  );
}

function Progress({ stage }: { stage: ChatStage | null }) {
  const current = stage && PROGRESS_STEPS.includes(stage) ? PROGRESS_STEPS.indexOf(stage) : -1;
  return (
    <div role="status" aria-live="polite" className="space-y-2">
      <p className="flex items-center gap-2 text-sm text-fg-secondary">
        <Loader2 aria-hidden="true" className="h-4 w-4 animate-spin motion-reduce:animate-none" />
        {stage ? STAGE_LABELS[stage] : "Waiting to start"}…
      </p>
      <ol className="flex flex-wrap gap-1.5" aria-label="Steps">
        {PROGRESS_STEPS.map((step, index) => (
          <li key={step}>
            <Badge tone={index < current ? "success" : index === current ? "info" : "neutral"}>
              <span className="sr-only">{index < current ? "Done: " : index === current ? "In progress: " : "Next: "}</span>
              {STAGE_LABELS[step]}
            </Badge>
          </li>
        ))}
      </ol>
    </div>
  );
}

function ArtifactBody({ artifact }: { artifact: ArtifactView }) {
  const view = artifact.view ?? {};
  const text = (key: string) => (typeof view[key] === "string" ? (view[key] as string) : null);
  const list = (key: string) => (Array.isArray(view[key]) ? (view[key] as unknown[]).map(String) : []);
  switch (artifact.artifact_type) {
    case "business_intent":
      return (
        <div className="space-y-1">
          {text("normalized_question") && <p>{text("normalized_question")}</p>}
          <p className="text-fg-muted">
            {[
              list("metrics").length ? `Measures: ${list("metrics").join(", ")}` : null,
              list("dimensions").length ? `Grouped by: ${list("dimensions").join(", ")}` : null,
              text("time_range") ? `Period: ${text("time_range")}` : null,
            ]
              .filter(Boolean)
              .join(" · ") || "No measures or grouping."}
          </p>
          {list("assumptions").length > 0 && (
            <ul className="list-disc pl-5 text-fg-muted" aria-label="Assumptions">
              {list("assumptions").map((item) => (
                <li key={item}>{item}</li>
              ))}
            </ul>
          )}
        </div>
      );
    case "sql_generation":
      return (
        <div className="space-y-2">
          {text("explanation") && <p>{text("explanation")}</p>}
          {text("sql") ? (
            <SqlCode sql={text("sql")!} label="Generated SQL (a candidate: only the approved query below runs)" />
          ) : (
            <p className="text-fg-muted">Your data permissions do not include viewing SQL.</p>
          )}
        </div>
      );
    case "security_validation":
      return (
        <div className="space-y-1">
          <StatusIndicator tone={view.approved ? "success" : "danger"} label={view.approved ? "Approved for one run" : "Not approved"} />
          {text("summary") && <p>{text("summary")}</p>}
          {view.row_restrictions_applied === true && <p className="text-fg-muted">Your row-level restrictions were applied.</p>}
          {list("messages").length > 0 && (
            <ul className="list-disc pl-5 text-fg-muted">
              {list("messages").map((item) => (
                <li key={item}>{item}</li>
              ))}
            </ul>
          )}
        </div>
      );
    case "query_execution":
      return (
        <p>
          {humanStatus(text("status"))}
          {typeof view.row_count === "number" ? ` · ${view.row_count} ${view.row_count === 1 ? "row" : "rows"}` : ""}
          {typeof view.duration_ms === "number" ? ` · ${view.duration_ms} ms` : ""}
          {view.truncated === true ? " · partial result" : ""}
        </p>
      );
    case "business_answer":
      return <p>{typeof view.regenerations_left === "number" ? `Delivered · ${view.regenerations_left} regenerations left` : "Delivered"}</p>;
    case "chart_data":
      return <p>{list("chart_types").length ? `Recommended: ${list("chart_types").join(", ")}` : "No chart recommended."}</p>;
    default:
      return null;
  }
}

function humanStatus(value: string | null): string {
  if (!value) return "Unknown";
  return value.charAt(0).toUpperCase() + value.slice(1).replace(/_/g, " ");
}

/** What happened behind the reply, read again with the viewer's current permissions. */
function Transparency({ message }: { message: ChatMessage }) {
  const artifacts = useArtifacts(message.id, true);
  if (artifacts.isPending) return <SkeletonText lines={3} />;
  if (artifacts.isError) return <Alert tone="error">{errorMessage(artifacts.error, "The details could not be loaded.")}</Alert>;
  const byType = new Map(artifacts.data.items.map((item) => [item.artifact_type, item]));
  const items = ARTIFACT_ORDER.map((type) => byType.get(type)).filter((item): item is ArtifactView => Boolean(item));
  if (items.length === 0) return <p className="text-sm text-fg-muted">No steps were recorded for this reply.</p>;
  return (
    <ol className="space-y-3 text-sm" aria-label="How this reply was produced">
      {items.map((item) => (
        <li key={item.id} className="space-y-1 rounded-md border border-line p-3">
          <h4 className="font-medium text-fg">{ARTIFACT_LABELS[item.artifact_type]}</h4>
          {item.available ? (
            <ArtifactBody artifact={item} />
          ) : (
            <p className="text-fg-muted">{UNAVAILABLE_REASONS[item.unavailable_reason ?? "not_found"]}</p>
          )}
        </li>
      ))}
    </ol>
  );
}

/** The result, full answer, charts and export of the reply's execution, through the existing Module 12-16 views. */
function ResultSection({ executionId }: { executionId: string }) {
  const execution = useExecution(executionId);
  if (execution.isPending) return <SkeletonText lines={4} />;
  if (execution.isError) return <Alert tone="warning">{errorMessage(execution.error, "The result could not be loaded.")}</Alert>;
  return <ExecutionResultView result={execution.data} />;
}

function Disclosure({ label, children, defaultOpen = false }: { label: string; children: ReactNode; defaultOpen?: boolean }) {
  const [open, setOpen] = useState(defaultOpen);
  return (
    <details className="group rounded-md border border-line" open={open} onToggle={(event) => setOpen(event.currentTarget.open)}>
      <summary className="cursor-pointer select-none px-3 py-2 text-sm font-medium text-fg-secondary hover:text-fg">{label}</summary>
      {open && <div className="border-t border-line p-3">{children}</div>}
    </details>
  );
}

export interface AssistantMessageProps {
  message: ChatMessage;
  stage: ChatStage | null;
  latest: boolean;
  onCancel: (message: ChatMessage) => void;
  onRetry: (message: ChatMessage) => void;
  onRegenerate: (message: ChatMessage) => void;
  onAnswerClarification: (message: ChatMessage) => void;
  busy: boolean;
}

export function AssistantMessage({ message, stage, latest, onCancel, onRetry, onRegenerate, onAnswerClarification, busy }: AssistantMessageProps) {
  const active = isActive(message);
  const status = STATUS[message.status];
  const failed = message.status === "failed" || message.status === "cancelled";
  const clarification = message.message_type === "clarification" && message.clarification;
  return (
    <li className="flex gap-2" aria-label="Assistant reply">
      <Sparkles aria-hidden="true" className="mt-1 hidden h-6 w-6 shrink-0 rounded-full bg-accent-subtle p-1 text-accent-text sm:block" />
      <div className="min-w-0 flex-1 space-y-3 rounded-lg rounded-tl-sm border border-line bg-surface px-3.5 py-3 shadow-xs">
        <div className="flex flex-wrap items-center gap-2 text-xs text-fg-muted">
          <StatusIndicator tone={status.tone} label={status.label} pulse={active} variant="dot" />
          {message.follow_up && <Badge tone="info">Follow-up</Badge>}
          <time dateTime={message.created_at}>{formatTime(message.created_at)}</time>
        </div>

        {active ? (
          <Progress stage={stage ?? message.stage} />
        ) : message.withheld ? (
          <Alert tone="warning" title="Answer withheld">
            {message.content}
          </Alert>
        ) : clarification ? (
          <div className="space-y-2">
            <p className="flex items-start gap-2 text-sm text-fg">
              <CircleHelp aria-hidden="true" className="mt-0.5 h-4 w-4 shrink-0 text-warning-text" />
              <span className="whitespace-pre-wrap break-words">{message.content}</span>
            </p>
            <p className="text-xs text-fg-muted">
              About: “{message.clarification!.original_question}”
              {message.clarification!.round > 1 ? ` · question ${message.clarification!.round}` : ""}
              {message.status === "awaiting_clarification" && message.clarification!.expires_at
                ? ` · answer before ${formatDateTime(message.clarification!.expires_at)}`
                : ""}
            </p>
            {message.status === "awaiting_clarification" && latest && (
              <Button size="sm" variant="secondary" onClick={() => onAnswerClarification(message)}>
                Answer this question
              </Button>
            )}
            {message.status === "cancelled" && message.failure_category === "clarification_expired" && (
              <p className="text-xs text-fg-muted">This question expired; ask again if you still need the answer.</p>
            )}
          </div>
        ) : failed ? (
          <Alert tone={message.failure_category === "execution_outcome_unknown" ? "warning" : message.status === "cancelled" ? "info" : "error"}
            title={FAILURE_TITLES[message.failure_category ?? ""] ?? "Not answered"}>
            <span className="whitespace-pre-wrap break-words">{message.content}</span>
          </Alert>
        ) : (
          <div className="space-y-1">
            {message.interpreted_question && (
              <p className="flex items-start gap-1.5 text-xs text-fg-muted">
                <Info aria-hidden="true" className="mt-0.5 h-3.5 w-3.5 shrink-0" />
                Answering: {message.interpreted_question}
              </p>
            )}
            <p className="whitespace-pre-wrap break-words text-sm text-fg">{message.content}</p>
          </div>
        )}

        {(message.actions.can_cancel || message.actions.can_retry || message.actions.can_regenerate_answer) && (
          <div className="flex flex-wrap gap-2">
            {message.actions.can_cancel && (
              <Button size="sm" variant="secondary" onClick={() => onCancel(message)} disabled={busy}>
                <Ban aria-hidden="true" className="h-4 w-4" /> Cancel
              </Button>
            )}
            {message.actions.can_retry && latest && (
              <Button size="sm" variant="secondary" onClick={() => onRetry(message)} disabled={busy}>
                <RotateCcw aria-hidden="true" className="h-4 w-4" /> Ask again
              </Button>
            )}
            {message.actions.can_regenerate_answer && (
              <Button size="sm" variant="ghost" onClick={() => onRegenerate(message)} disabled={busy}>
                <RefreshCw aria-hidden="true" className="h-4 w-4" /> {failed ? "Write the answer again" : "Regenerate answer"}
              </Button>
            )}
          </div>
        )}

        {!active && !message.withheld && message.execution_id && (
          <Disclosure label="Result, answer details and charts" defaultOpen={latest}>
            <ResultSection executionId={message.execution_id} />
          </Disclosure>
        )}
        {!active && message.message_type !== "text" && (message.execution_id || message.interpreted_question || failed) && (
          <Disclosure label="How this was answered">
            <Transparency message={message} />
            {message.correlation_id && (
              <p className={cn("mt-2 text-xs text-fg-muted")}>
                Reference: <span className="font-mono">{message.correlation_id}</span>
              </p>
            )}
          </Disclosure>
        )}
      </div>
    </li>
  );
}
