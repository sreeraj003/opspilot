import type { StatusTone } from "@/components/ui/StatusIndicator";
import type { ArtifactType, ChatStage, MessageStatus } from "@/types/chat";

/** What the assistant is doing now, in the order the server runs the steps. */
export const STAGE_LABELS: Record<ChatStage, string> = {
  message_received: "Question received",
  understanding_question: "Understanding the question",
  clarification_required: "Needs clarification",
  generating_sql: "Preparing the query",
  validating_sql: "Checking the query against your permissions",
  executing_query: "Running the approved query",
  generating_answer: "Writing the answer",
  completed: "Done",
  failed: "Stopped",
  cancelled: "Cancelled",
};

/** The steps shown while a reply is prepared. */
export const PROGRESS_STEPS: ChatStage[] = [
  "understanding_question",
  "generating_sql",
  "validating_sql",
  "executing_query",
  "generating_answer",
];

export const STATUS: Record<MessageStatus, { label: string; tone: StatusTone }> = {
  pending: { label: "Waiting", tone: "info" },
  processing: { label: "Working", tone: "info" },
  awaiting_clarification: { label: "Waiting for your answer", tone: "warning" },
  completed: { label: "Answered", tone: "success" },
  failed: { label: "Not answered", tone: "danger" },
  cancelled: { label: "Cancelled", tone: "neutral" },
};

export const FAILURE_TITLES: Record<string, string> = {
  permission_denied: "Permission needed",
  intent_rejected: "The question could not be interpreted",
  access_denied: "Data you cannot query",
  clarification_unresolved: "Still unclear",
  clarification_expired: "Clarification expired",
  sql_generation_failed: "No query could be prepared",
  sql_rejected: "Blocked by the security checks",
  approval_expired: "Approval expired",
  connector_unavailable: "Data connection unavailable",
  execution_failed: "The query did not return a result",
  execution_outcome_unknown: "Outcome unknown",
  result_unavailable: "Result no longer available",
  answer_generation_failed: "The answer could not be written",
  schema_unavailable: "Data source unavailable",
  provider_unavailable: "AI service unavailable",
  rate_limited: "Too many questions",
  interrupted: "Interrupted",
  cancelled: "Cancelled",
  internal_error: "Something went wrong",
};

export const ARTIFACT_LABELS: Record<ArtifactType, string> = {
  business_intent: "How the question was understood",
  sql_generation: "Generated query",
  security_validation: "Security validation",
  query_execution: "Query execution",
  business_answer: "Business answer",
  chart_data: "Charts",
};

export const ARTIFACT_ORDER: ArtifactType[] = [
  "business_intent",
  "sql_generation",
  "security_validation",
  "query_execution",
  "business_answer",
  "chart_data",
];

export const UNAVAILABLE_REASONS: Record<string, string> = {
  not_found: "No longer available.",
  not_permitted: "Your current permissions do not include this step.",
  withheld: "Withheld: your data permissions no longer allow this result.",
  expired: "Expired.",
};
