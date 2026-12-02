import { EXECUTION_ID } from "@/test/queryExecutionFixtures";
import { SCHEMA_ID } from "@/test/schemaFixtures";
import type { ArtifactList, ChatMessage, ChatOptions, ChatSession, MessagePage, SessionPage, StreamEvent } from "@/types/chat";

export const SESSION_ID = "c1c1c1c1-c1c1-4c1c-8c1c-c1c1c1c1c1c1";
export const USER_MESSAGE_ID = "c2c2c2c2-c2c2-4c2c-8c2c-c2c2c2c2c2c2";
export const REPLY_ID = "c3c3c3c3-c3c3-4c3c-8c3c-c3c3c3c3c3c3";

export function makeOptions(overrides: Partial<ChatOptions> = {}): ChatOptions {
  return {
    max_message_chars: 1000,
    clarification_ttl_minutes: 60,
    sources: [{ id: SCHEMA_ID, name: "Sales DB", database_type: "postgresql" }],
    ...overrides,
  };
}

export function makeSession(overrides: Partial<ChatSession> = {}): ChatSession {
  return {
    id: SESSION_ID,
    title: "Revenue by region",
    schema_source_id: SCHEMA_ID,
    schema_name: "Sales DB",
    status: "active",
    message_count: 2,
    created_at: "2026-12-01T08:00:00Z",
    updated_at: "2026-12-01T08:00:00Z",
    last_message_at: "2026-12-01T08:01:00Z",
    archived_at: null,
    processing: false,
    awaiting_clarification: false,
    ...overrides,
  };
}

export function makeSessionPage(items: ChatSession[] = [makeSession()]): SessionPage {
  return { items, total: items.length, offset: 0, limit: 50 };
}

const NO_ACTIONS = { can_cancel: false, can_retry: false, can_regenerate_answer: false };

export function makeUserMessage(overrides: Partial<ChatMessage> = {}): ChatMessage {
  return {
    id: USER_MESSAGE_ID,
    session_id: SESSION_ID,
    role: "user",
    content: "Which regions have the highest revenue?",
    message_type: "text",
    status: "completed",
    sequence_number: 1,
    parent_message_id: null,
    stage: null,
    failure_category: null,
    correlation_id: null,
    created_at: "2026-12-01T08:00:00Z",
    updated_at: "2026-12-01T08:00:00Z",
    completed_at: "2026-12-01T08:00:00Z",
    clarification: null,
    interpreted_question: null,
    follow_up: false,
    execution_id: null,
    answer_id: null,
    withheld: false,
    actions: NO_ACTIONS,
    ...overrides,
  };
}

export function makeReply(overrides: Partial<ChatMessage> = {}): ChatMessage {
  return makeUserMessage({
    id: REPLY_ID,
    role: "assistant",
    content: "Kerala has the highest revenue at 125,000.50.",
    message_type: "business_answer",
    sequence_number: 2,
    parent_message_id: USER_MESSAGE_ID,
    stage: "completed",
    correlation_id: "c4c4c4c4-c4c4-4c4c-8c4c-c4c4c4c4c4c4",
    interpreted_question: "Which regions have the highest revenue?",
    execution_id: EXECUTION_ID,
    answer_id: "abababab-abab-4bab-8bab-abababababab",
    actions: { ...NO_ACTIONS, can_regenerate_answer: true },
    ...overrides,
  });
}

export function makeMessagePage(items: ChatMessage[] = [makeUserMessage(), makeReply()], hasMore = false): MessagePage {
  return { items, has_more: hasMore };
}

export function makeArtifacts(): ArtifactList {
  const base = { created_at: "2026-12-01T08:00:30Z", available: true, unavailable_reason: null };
  return {
    message_id: REPLY_ID,
    items: [
      {
        ...base,
        id: "a1",
        artifact_type: "business_intent",
        reference_id: "b1",
        view: { normalized_question: "Which regions have the highest revenue?", metrics: ["revenue"], dimensions: ["region"], assumptions: [] },
      },
      {
        ...base,
        id: "a2",
        artifact_type: "sql_generation",
        reference_id: "b2",
        view: { status: "generated", sql: null, sql_visible: false, explanation: "Sums order totals per region." },
      },
      {
        ...base,
        id: "a3",
        artifact_type: "security_validation",
        reference_id: "b3",
        view: { status: "approved", approved: true, summary: "The query is read-only and within your permissions.", messages: [] },
      },
      { ...base, id: "a4", artifact_type: "query_execution", reference_id: EXECUTION_ID, view: { status: "succeeded", row_count: 3, duration_ms: 45 } },
      { ...base, id: "a5", artifact_type: "business_answer", reference_id: "b5", available: false, unavailable_reason: "not_permitted", view: null },
    ],
  };
}

/** An SSE body as the server writes it. */
export function sseBody(events: Partial<StreamEvent>[]): string {
  return (
    "retry: 2000\n\n" +
    events
      .map((event, index) => {
        const full = { id: `${REPLY_ID}:${index + 1}`, message_id: REPLY_ID, sequence: index + 1, created_at: "2026-12-01T08:00:00Z", payload: {}, ...event };
        return `id: ${full.id}\nevent: ${full.event_type}\ndata: ${JSON.stringify(full)}\n\n`;
      })
      .join("")
  );
}

export function sseResponse(events: Partial<StreamEvent>[]): Response {
  return new Response(sseBody(events), { status: 200, headers: { "Content-Type": "text/event-stream" } });
}
