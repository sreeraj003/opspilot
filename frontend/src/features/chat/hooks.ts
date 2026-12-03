import { keepPreviousData, useInfiniteQuery, useMutation, useQuery, useQueryClient, type InfiniteData } from "@tanstack/react-query";
import { useEffect, useMemo, useRef, useState } from "react";

import { useApiClient } from "@/hooks/useApiClient";
import { ApiError } from "@/services/apiClient";
import * as api from "@/services/chatService";
import type { ChatMessage, ChatStage, MessagePage, SendMessageRequest, SessionQuery } from "@/types/chat";

export const chatKeys = {
  all: ["chat"] as const,
  options: ["chat", "options"] as const,
  sessions: ["chat", "sessions"] as const,
  sessionList: (query: SessionQuery) => ["chat", "sessions", "list", query] as const,
  session: (sessionId: string) => ["chat", "sessions", "detail", sessionId] as const,
  messages: (sessionId: string) => ["chat", "messages", sessionId] as const,
  artifacts: (messageId: string) => ["chat", "artifacts", messageId] as const,
  search: (q: string) => ["chat", "search", q] as const,
};

export const MESSAGE_PAGE_SIZE = 50;
const ACTIVE = new Set(["pending", "processing"]);
/** How often an unfinished reply is re-read when no status stream is connected. */
export const POLL_INTERVAL_MS = 2_500;

export function isActive(message: Pick<ChatMessage, "status">): boolean {
  return ACTIVE.has(message.status);
}

export function useChatOptions() {
  const client = useApiClient();
  return useQuery({ queryKey: chatKeys.options, queryFn: ({ signal }) => api.getChatOptions(client, signal), staleTime: 60_000 });
}

export function useSessions(query: SessionQuery) {
  const client = useApiClient();
  return useQuery({
    queryKey: chatKeys.sessionList(query),
    queryFn: ({ signal }) => api.listSessions(client, query, signal),
    placeholderData: keepPreviousData,
  });
}

export function useSession(sessionId: string | undefined) {
  const client = useApiClient();
  return useQuery({
    queryKey: chatKeys.session(sessionId ?? ""),
    queryFn: ({ signal }) => api.getSession(client, sessionId!, signal),
    enabled: Boolean(sessionId),
  });
}

/** Messages, newest page first; older pages load on request. Re-read while a reply is unfinished. */
export function useMessages(sessionId: string | undefined, { live }: { live: boolean }) {
  const client = useApiClient();
  const query = useInfiniteQuery({
    queryKey: chatKeys.messages(sessionId ?? ""),
    queryFn: ({ signal, pageParam }) =>
      api.listMessages(client, sessionId!, { before: pageParam, limit: MESSAGE_PAGE_SIZE }, signal),
    initialPageParam: undefined as number | undefined,
    getNextPageParam: (last: MessagePage) => (last.has_more && last.items.length ? last.items[0]!.sequence_number : undefined),
    enabled: Boolean(sessionId),
    // The status stream refreshes the list as a reply progresses; polling is the fallback when it is not connected.
    refetchInterval: (q) => {
      const pages = q.state.data?.pages ?? [];
      const unfinished = pages.some((page) => page.items.some(isActive));
      return unfinished && !live ? POLL_INTERVAL_MS : false;
    },
  });
  const messages = useMemo(() => {
    const pages = query.data?.pages ?? [];
    return [...pages].reverse().flatMap((page) => page.items);
  }, [query.data]);
  return { ...query, messages };
}

export function useArtifacts(messageId: string, enabled: boolean) {
  const client = useApiClient();
  return useQuery({
    queryKey: chatKeys.artifacts(messageId),
    queryFn: ({ signal }) => api.listArtifacts(client, messageId, signal),
    enabled,
  });
}

export function useHistorySearch(q: string) {
  const client = useApiClient();
  const trimmed = q.trim();
  return useQuery({
    queryKey: chatKeys.search(trimmed),
    queryFn: ({ signal }) => api.searchHistory(client, trimmed, signal),
    enabled: trimmed.length >= 2,
    placeholderData: keepPreviousData,
  });
}

function useRefresh() {
  const queryClient = useQueryClient();
  return (sessionId?: string) => {
    void queryClient.invalidateQueries({ queryKey: chatKeys.sessions });
    if (sessionId) void queryClient.invalidateQueries({ queryKey: chatKeys.messages(sessionId) });
  };
}

export function useCreateSession() {
  const client = useApiClient();
  const refresh = useRefresh();
  return useMutation({
    mutationFn: (body: { schema_source_id: string; title?: string }) => api.createSession(client, body),
    onSuccess: () => refresh(),
  });
}

export function useUpdateSession() {
  const client = useApiClient();
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: ({ sessionId, ...body }: { sessionId: string; title?: string; status?: "active" | "archived" }) =>
      api.updateSession(client, sessionId, body),
    onSuccess: (session) => {
      queryClient.setQueryData(chatKeys.session(session.id), session);
      void queryClient.invalidateQueries({ queryKey: chatKeys.sessions });
    },
  });
}

export function useDeleteSession() {
  const client = useApiClient();
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (sessionId: string) => api.deleteSession(client, sessionId),
    onSuccess: (_, sessionId) => {
      queryClient.removeQueries({ queryKey: chatKeys.session(sessionId) });
      queryClient.removeQueries({ queryKey: chatKeys.messages(sessionId) });
      void queryClient.invalidateQueries({ queryKey: chatKeys.sessions });
    },
  });
}

/** A new id per question, so a resend after a network error is recognised by the server instead of asked twice. */
export function newClientMessageId(): string {
  const random = globalThis.crypto?.randomUUID?.() ?? `${Date.now()}-${Math.random().toString(36).slice(2)}`;
  return random.replace(/[^A-Za-z0-9_-]/g, "").slice(0, 64).padEnd(8, "0");
}

/** Id of the stand-in shown for a question until the server has stored it. */
export const OPTIMISTIC_PREFIX = "sending-";

type MessagePages = InfiniteData<MessagePage, number | undefined>;

/** Replaces messages in the newest page: drops ``remove`` ids, then appends ``add`` (unless already listed). */
function patchNewestPage(data: MessagePages | undefined, remove: string[], add: ChatMessage[]): MessagePages | undefined {
  if (!data || data.pages.length === 0) {
    return add.length ? { pages: [{ items: add, has_more: false }], pageParams: [undefined] } : data;
  }
  const [newest, ...older] = data.pages;
  const kept = newest!.items.filter((m) => !remove.includes(m.id));
  const known = new Set(kept.map((m) => m.id));
  return { ...data, pages: [{ ...newest!, items: [...kept, ...add.filter((m) => !known.has(m.id))] }, ...older] };
}

function optimisticQuestion(sessionId: string, body: SendMessageRequest, sequence: number): ChatMessage {
  const now = new Date().toISOString();
  return {
    id: `${OPTIMISTIC_PREFIX}${body.client_message_id ?? now}`,
    session_id: sessionId,
    role: "user",
    content: body.message,
    message_type: "text",
    status: "completed",
    sequence_number: sequence,
    parent_message_id: null,
    stage: null,
    failure_category: null,
    correlation_id: null,
    created_at: now,
    updated_at: now,
    completed_at: now,
    clarification: null,
    interpreted_question: null,
    follow_up: false,
    execution_id: null,
    answer_id: null,
    withheld: false,
    actions: { can_cancel: false, can_retry: false, can_regenerate_answer: false },
  };
}

/**
 * Sends a question. The question appears in the conversation at once (before the server answers), and the
 * stored question and its pending reply replace it as soon as the server returns them.
 */
export function useSendMessage(sessionId: string) {
  const client = useApiClient();
  const queryClient = useQueryClient();
  const refresh = useRefresh();
  const key = chatKeys.messages(sessionId);
  return useMutation({
    mutationFn: (body: SendMessageRequest) => api.sendMessage(client, sessionId, body),
    onMutate: async (body) => {
      await queryClient.cancelQueries({ queryKey: key });
      const current = queryClient.getQueryData<MessagePages>(key);
      const last = current?.pages[0]?.items.at(-1)?.sequence_number ?? 0;
      const standIn = optimisticQuestion(sessionId, body, last + 1);
      queryClient.setQueryData<MessagePages>(key, (data) => patchNewestPage(data, [], [standIn]));
      return { standInId: standIn.id };
    },
    onSuccess: (sent, _body, context) => {
      queryClient.setQueryData<MessagePages>(key, (data) =>
        patchNewestPage(data, context ? [context.standInId] : [], [sent.user_message, sent.assistant_message]),
      );
      refresh(sessionId);
    },
    // The server may have stored it (e.g. 409 busy): the list shows the truth either way.
    onError: (_error, _body, context) => {
      if (context) queryClient.setQueryData<MessagePages>(key, (data) => patchNewestPage(data, [context.standInId], []));
      refresh(sessionId);
    },
  });
}

export function useCancelMessage(sessionId: string) {
  const client = useApiClient();
  const refresh = useRefresh();
  return useMutation({
    mutationFn: (messageId: string) => api.cancelMessage(client, messageId),
    onSettled: () => refresh(sessionId),
  });
}

export function useRegenerateAnswer(sessionId: string) {
  const client = useApiClient();
  const refresh = useRefresh();
  return useMutation({
    mutationFn: (messageId: string) => api.regenerateAnswer(client, messageId),
    onSettled: () => refresh(sessionId),
  });
}

const RECONNECT_DELAYS_MS = [1_000, 2_000, 5_000, 10_000];

/**
 * Follows the status events of the one unfinished reply in a conversation. Returns the current stage and whether a
 * stream is connected (the message list polls when it is not). Reconnects with the last event id after a drop;
 * closing the page never cancels the reply, which continues on the server.
 */
export function useReplyProgress(sessionId: string | undefined, message: ChatMessage | undefined) {
  const client = useApiClient();
  const queryClient = useQueryClient();
  const [stage, setStage] = useState<ChatStage | null>(null);
  const [live, setLive] = useState(false);
  const lastSequence = useRef(0);
  const messageId = message && isActive(message) ? message.id : undefined;

  // When the reply finishes (or the view closes), refresh the conversation list so its "Working" badge clears.
  useEffect(() => {
    if (!messageId) return;
    return () => {
      void queryClient.invalidateQueries({ queryKey: chatKeys.sessions });
    };
  }, [messageId, queryClient]);

  useEffect(() => {
    if (!messageId || !sessionId) return;
    const controller = new AbortController();
    lastSequence.current = 0;
    let attempt = 0;
    const refresh = () => {
      void queryClient.invalidateQueries({ queryKey: chatKeys.messages(sessionId) });
    };
    const run = async () => {
      while (!controller.signal.aborted) {
        try {
          setLive(true);
          lastSequence.current = await api.followEvents(
            client,
            messageId,
            lastSequence.current,
            (event) => {
              attempt = 0;
              setStage(event.event_type);
              refresh();
            },
            controller.signal,
          );
        } catch (error) {
          if (controller.signal.aborted) return;
          // Not found or not permitted: stop and let the message list (polling) show the state.
          if (error instanceof ApiError && error.status >= 400 && error.status < 500 && error.status !== 429) {
            setLive(false);
            return;
          }
        }
        setLive(false);
        refresh();
        const latest = await api.getMessage(client, messageId, controller.signal).catch(() => undefined);
        if (controller.signal.aborted || (latest && !isActive(latest))) return;
        const delay = RECONNECT_DELAYS_MS[Math.min(attempt, RECONNECT_DELAYS_MS.length - 1)]!;
        attempt += 1;
        if (attempt > 20) return;
        await new Promise((resolve) => setTimeout(resolve, delay));
      }
    };
    void run();
    return () => {
      controller.abort();
      setLive(false);
      setStage(null);
    };
  }, [client, messageId, queryClient, sessionId]);

  return { stage: messageId ? (stage ?? message?.stage ?? null) : null, live };
}
