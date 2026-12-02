import type { StatusTone } from "@/components/ui/StatusIndicator";
import type { ArtifactType, ChatStage, MessageStatus } from "@/types/chat";

/** What the assistant is doing now, in the order the server runs the steps. */
export const STAGE_LABELS: Record<ChatStage, string> = {
  message_received: "Question received",
  understanding_question: "Understanding your question",
  clarification_required: "Needs a little more detail",
  generating_sql: "Working out where to find the answer",
  validating_sql: "Checking it's safe and within your access",
  executing_query: "Looking up the data",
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
  intent_rejected: "Didn't quite catch that",
  access_denied: "Outside your access",
  clarification_unresolved: "Still not sure what you meant",
  clarification_expired: "My question expired",
  sql_generation_failed: "Couldn't find the answer in the data",
  sql_rejected: "Stopped by the safety checks",
  approval_expired: "Took too long",
  connector_unavailable: "Company data unavailable",
  execution_failed: "Couldn't get the data",
  execution_outcome_unknown: "Not sure it finished",
  result_unavailable: "Result no longer available",
  answer_generation_failed: "Couldn't write the answer",
  schema_unavailable: "Data no longer available",
  provider_unavailable: "AI service problem",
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
