/**
 * Module 14: conversations. Messages carry text and references only; results, answers and charts are read through
 * Modules 12, 13 and 15 with the viewer's current permissions.
 */

export type SessionStatus = "active" | "archived" | "deleted";
export type MessageRole = "user" | "assistant" | "system";
export type MessageType = "text" | "clarification" | "business_answer" | "execution_status" | "error";
export type MessageStatus = "pending" | "processing" | "awaiting_clarification" | "completed" | "failed" | "cancelled";
export type ArtifactType =
  | "business_intent"
  | "sql_generation"
  | "security_validation"
  | "query_execution"
  | "business_answer"
  | "chart_data";

export type ChatStage =
  | "message_received"
  | "understanding_question"
  | "clarification_required"
  | "generating_sql"
  | "validating_sql"
  | "executing_query"
  | "generating_answer"
  | "completed"
  | "failed"
  | "cancelled";

export interface ChatSession {
  id: string;
  title: string;
  schema_source_id: string | null;
  schema_name: string | null;
  status: SessionStatus;
  message_count: number;
  created_at: string;
  updated_at: string;
  last_message_at: string;
  archived_at: string | null;
  processing: boolean;
  awaiting_clarification: boolean;
}

export interface SessionPage {
  items: ChatSession[];
  total: number;
  offset: number;
  limit: number;
}

export interface SessionQuery {
  status: "active" | "archived" | "all";
  search?: string;
  offset?: number;
  limit?: number;
}

export interface ClarificationView {
  question: string;
  round: number;
  original_question: string;
  expires_at: string | null;
  options: string[];
}

export interface MessageActions {
  can_cancel: boolean;
  can_retry: boolean;
  can_regenerate_answer: boolean;
}

export interface ChatMessage {
  id: string;
  session_id: string;
  role: MessageRole;
  content: string;
  message_type: MessageType;
  status: MessageStatus;
  sequence_number: number;
  parent_message_id: string | null;
  stage: ChatStage | null;
  failure_category: string | null;
  correlation_id: string | null;
  created_at: string;
  updated_at: string;
  completed_at: string | null;
  clarification: ClarificationView | null;
  interpreted_question: string | null;
  follow_up: boolean;
  execution_id: string | null;
  answer_id: string | null;
  withheld: boolean;
  actions: MessageActions;
}

export interface MessagePage {
  items: ChatMessage[];
  has_more: boolean;
}

export interface SendMessageRequest {
  message: string;
  client_message_id?: string;
  reply_to_clarification?: boolean | null;
}

export interface SendMessageResponse {
  user_message: ChatMessage;
  assistant_message: ChatMessage;
  replayed: boolean;
}

export interface ArtifactView {
  id: string;
  artifact_type: ArtifactType;
  reference_id: string;
  created_at: string;
  available: boolean;
  unavailable_reason: "not_found" | "not_permitted" | "withheld" | "expired" | null;
  view: Record<string, unknown> | null;
}

export interface ArtifactList {
  message_id: string;
  items: ArtifactView[];
}

export interface StreamEvent {
  id: string;
  message_id: string;
  sequence: number;
  event_type: ChatStage;
  created_at: string;
  payload: Record<string, unknown>;
}

export interface SearchHit {
  session_id: string;
  session_title: string;
  session_status: SessionStatus;
  message_id: string;
  role: MessageRole;
  message_type: MessageType;
  status: MessageStatus;
  snippet: string;
  created_at: string;
}

export interface SearchPage {
  items: SearchHit[];
  total: number;
  offset: number;
  limit: number;
}

export interface ChatSource {
  id: string;
  name: string;
  database_type: string;
}

export interface ChatOptions {
  max_message_chars: number;
  clarification_ttl_minutes: number;
  sources: ChatSource[];
}
