import type { ApiClient } from "@/services/apiClient";
import type {
  ArtifactList,
  ChatMessage,
  ChatOptions,
  ChatSession,
  MessagePage,
  SearchPage,
  SendMessageRequest,
  SendMessageResponse,
  SessionPage,
  SessionQuery,
  StreamEvent,
} from "@/types/chat";

/**
 * Typed calls to the Module 14 APIs. Messages send text only: never SQL, rows, intents or approvals. The server
 * runs every step of the pipeline again for each question; nothing here can skip a check.
 */

const enc = encodeURIComponent;
const BASE = "/api/v1/chat";

function query(params: Record<string, string | number | undefined>): string {
  const search = new URLSearchParams();
  for (const [key, value] of Object.entries(params)) {
    if (value !== undefined && value !== "") search.set(key, String(value));
  }
  const text = search.toString();
  return text ? `?${text}` : "";
}

export function getChatOptions(client: ApiClient, signal?: AbortSignal): Promise<ChatOptions> {
  return client.get(`${BASE}/options`, { signal });
}

export function listSessions(client: ApiClient, q: SessionQuery, signal?: AbortSignal): Promise<SessionPage> {
  return client.get(`${BASE}/sessions${query({ status: q.status, search: q.search, offset: q.offset, limit: q.limit })}`, { signal });
}

export function getSession(client: ApiClient, sessionId: string, signal?: AbortSignal): Promise<ChatSession> {
  return client.get(`${BASE}/sessions/${enc(sessionId)}`, { signal });
}

export function createSession(client: ApiClient, body: { schema_source_id: string; title?: string }): Promise<ChatSession> {
  return client.post(`${BASE}/sessions`, body);
}

export function updateSession(
  client: ApiClient,
  sessionId: string,
  body: { title?: string; status?: "active" | "archived" },
): Promise<ChatSession> {
  return client.patch(`${BASE}/sessions/${enc(sessionId)}`, body);
}

export function deleteSession(client: ApiClient, sessionId: string): Promise<void> {
  return client.delete(`${BASE}/sessions/${enc(sessionId)}`);
}

export function listMessages(
  client: ApiClient,
  sessionId: string,
  params: { before?: number; after?: number; limit?: number } = {},
  signal?: AbortSignal,
): Promise<MessagePage> {
  return client.get(`${BASE}/sessions/${enc(sessionId)}/messages${query(params)}`, { signal });
}

export function sendMessage(client: ApiClient, sessionId: string, body: SendMessageRequest): Promise<SendMessageResponse> {
  return client.post(`${BASE}/sessions/${enc(sessionId)}/messages`, body);
}

export function getMessage(client: ApiClient, messageId: string, signal?: AbortSignal): Promise<ChatMessage> {
  return client.get(`${BASE}/messages/${enc(messageId)}`, { signal });
}

export function cancelMessage(client: ApiClient, messageId: string): Promise<ChatMessage> {
  return client.post(`${BASE}/messages/${enc(messageId)}/cancel`, {});
}

export function regenerateAnswer(client: ApiClient, messageId: string): Promise<ChatMessage> {
  return client.post(`${BASE}/messages/${enc(messageId)}/regenerate-answer`, {});
}

export function listArtifacts(client: ApiClient, messageId: string, signal?: AbortSignal): Promise<ArtifactList> {
  return client.get(`${BASE}/messages/${enc(messageId)}/artifacts`, { signal });
}

export function searchHistory(client: ApiClient, q: string, signal?: AbortSignal): Promise<SearchPage> {
  return client.get(`${BASE}/search${query({ q, limit: 20 })}`, { signal });
}

/**
 * Parses Server-Sent Events from text chunks. Returns the complete events in ``buffer`` and the unfinished rest,
 * which the caller prepends to the next chunk. Comments (keep-alives) and ``retry`` lines are skipped.
 */
export function parseEvents(buffer: string): { events: StreamEvent[]; rest: string } {
  const normalized = buffer.replace(/\r\n?/g, "\n");
  const blocks = normalized.split("\n\n");
  const rest = blocks.pop() ?? "";
  const events: StreamEvent[] = [];
  for (const block of blocks) {
    const data = block
      .split("\n")
      .filter((line) => line.startsWith("data:"))
      .map((line) => line.slice(5).replace(/^ /, ""))
      .join("\n");
    if (!data) continue;
    try {
      const parsed = JSON.parse(data) as StreamEvent;
      if (typeof parsed.sequence === "number" && typeof parsed.event_type === "string") events.push(parsed);
    } catch {
      // A malformed event is ignored; the message itself is re-read from the API when the stream ends.
    }
  }
  return { events, rest };
}

/**
 * Follows a reply's status events until the stream ends. Resumes after ``after`` (the last sequence seen), so a
 * reconnect never repeats or misses an event. Resolves with the last sequence received.
 */
export async function followEvents(
  client: ApiClient,
  messageId: string,
  after: number,
  onEvent: (event: StreamEvent) => void,
  signal: AbortSignal,
): Promise<number> {
  const response = await client.openStream(`${BASE}/messages/${enc(messageId)}/events${query({ after })}`, { signal });
  if (!response.body) throw new Error("Streaming is not supported here.");
  const reader = response.body.pipeThrough(new TextDecoderStream()).getReader();
  let last = after;
  let buffer = "";
  try {
    for (;;) {
      const { value, done } = await reader.read();
      if (done) break;
      const parsed = parseEvents(buffer + value);
      buffer = parsed.rest;
      for (const event of parsed.events) {
        if (event.sequence <= last) continue;
        last = event.sequence;
        onEvent(event);
      }
    }
  } finally {
    reader.releaseLock();
  }
  return last;
}
