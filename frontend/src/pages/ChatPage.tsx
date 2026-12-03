import { MessagesSquare, PanelLeftOpen } from "lucide-react";
import { useEffect, useMemo, useRef, useState } from "react";
import { useNavigate, useParams } from "react-router";

import { Alert } from "@/components/ui/Alert";
import { Button } from "@/components/ui/Button";
import { Drawer } from "@/components/ui/Drawer";
import { EmptyState } from "@/components/ui/EmptyState";
import { ErrorState } from "@/components/ui/ErrorState";
import { Select } from "@/components/ui/Input";
import { SkeletonText } from "@/components/ui/Skeleton";
import { AssistantMessage, UserBubble } from "@/features/chat/ChatMessageView";
import { Composer } from "@/features/chat/Composer";
import { ConversationSidebar } from "@/features/chat/ConversationSidebar";
import {
  isActive,
  newClientMessageId,
  useCancelMessage,
  useChatOptions,
  useCreateSession,
  useMessages,
  useRegenerateAnswer,
  useReplyProgress,
  useSendMessage,
  useSession,
  useUpdateSession,
} from "@/features/chat/hooks";
import { useDocumentTitle } from "@/hooks/useDocumentTitle";
import { ApiError } from "@/services/apiClient";
import type { ChatMessage } from "@/types/chat";
import { errorMessage } from "@/utils/errors";

function NewConversation({ onCreated }: { onCreated: (sessionId: string) => void }) {
  const options = useChatOptions();
  const create = useCreateSession();
  const [sourceId, setSourceId] = useState("");
  const sources = options.data?.sources ?? [];
  const chosen = sourceId || sources[0]?.id || "";
  if (options.isPending) return <SkeletonText lines={3} />;
  if (options.isError) {
    return <ErrorState title="Conversations unavailable" message={errorMessage(options.error)} onRetry={() => void options.refetch()} />;
  }
  if (sources.length === 0) {
    return (
      <EmptyState
        icon={MessagesSquare}
        title="No data source is available"
        description="An administrator needs to register and activate a data source before questions can be asked."
      />
    );
  }
  return (
    <EmptyState
      icon={MessagesSquare}
      title="Ask questions about your business data"
      description="Each question is interpreted, turned into a query, checked against your permissions and run once. Follow-up questions keep the context of the conversation."
      action={
        <form
          className="flex flex-col items-stretch gap-2 sm:flex-row sm:items-center"
          onSubmit={(event) => {
            event.preventDefault();
            void create
              .mutateAsync({ schema_source_id: chosen })
              .then((session) => onCreated(session.id))
              .catch(() => undefined);
          }}
        >
          {sources.length > 1 && (
            <>
              <label className="sr-only" htmlFor="chat-source">
                Data source
              </label>
              <Select id="chat-source" value={chosen} onChange={(event) => setSourceId(event.target.value)}>
                {sources.map((source) => (
                  <option key={source.id} value={source.id}>
                    {source.name}
                  </option>
                ))}
              </Select>
            </>
          )}
          <Button type="submit" loading={create.isPending}>
            Start a conversation{sources.length === 1 ? ` about ${sources[0]!.name}` : ""}
          </Button>
          {create.error && <p className="text-sm text-danger-text">{errorMessage(create.error)}</p>}
        </form>
      }
    />
  );
}

function Conversation({ sessionId }: { sessionId: string }) {
  const session = useSession(sessionId);
  const options = useChatOptions();
  const update = useUpdateSession();
  const [draft, setDraft] = useState("");
  const [replyToClarification, setReplyToClarification] = useState(true);
  const [notice, setNotice] = useState<string | null>(null);
  const textareaRef = useRef<HTMLTextAreaElement>(null);
  const bottomRef = useRef<HTMLDivElement>(null);
  const [live, setLive] = useState(false);
  const thread = useMessages(sessionId, { live });
  const messages = thread.messages;
  const send = useSendMessage(sessionId);
  const cancel = useCancelMessage(sessionId);
  const regenerate = useRegenerateAnswer(sessionId);

  const pending = useMemo(() => [...messages].reverse().find((m) => m.role === "assistant" && isActive(m)), [messages]);
  const progress = useReplyProgress(sessionId, pending);
  useEffect(() => setLive(progress.live), [progress.live]); // eslint-disable-line react-hooks/set-state-in-effect -- mirrors the stream state into the polling decision
  const lastAssistant = useMemo(() => [...messages].reverse().find((m) => m.role === "assistant"), [messages]);
  const openClarification = lastAssistant?.status === "awaiting_clarification" ? lastAssistant.clarification : null;

  useDocumentTitle(session.data?.title ?? "Conversation");
  useEffect(() => {
    bottomRef.current?.scrollIntoView?.({ block: "end" });
  }, [messages.length, pending?.stage]);

  const archived = session.data?.status === "archived";
  const maxChars = options.data?.max_message_chars ?? 1000;

  const submit = (text = draft) => {
    const body = {
      message: text.trim(),
      client_message_id: newClientMessageId(),
      reply_to_clarification: openClarification ? replyToClarification : null,
    };
    setNotice(null);
    // The question shows in the conversation straight away; the box is cleared now and refilled if sending fails.
    const fromBox = text === draft;
    if (fromBox) setDraft("");
    void send
      .mutateAsync(body)
      .then(() => {
        setReplyToClarification(true);
      })
      .catch((error: unknown) => {
        if (fromBox) setDraft((current) => (current === "" ? text : current));
        if (error instanceof ApiError && error.code === "CHAT_SESSION_BUSY") {
          setNotice("The assistant is still answering your previous question. Wait for it to finish or cancel it.");
        }
      });
  };

  const retry = (message: ChatMessage) => {
    const question = messages.find((m) => m.id === message.parent_message_id);
    if (question) submit(question.content);
  };

  if (session.isPending) return <SkeletonText lines={6} />;
  if (session.isError) {
    return (
      <ErrorState
        title="Conversation unavailable"
        message={
          session.error instanceof ApiError && session.error.status === 404
            ? "This conversation does not exist or was deleted."
            : errorMessage(session.error)
        }
        onRetry={() => void session.refetch()}
      />
    );
  }

  const busyAction = cancel.isPending || regenerate.isPending;
  const actionError = cancel.error ?? regenerate.error;
  return (
    <div className="flex h-full min-h-0 flex-col">
      <header className="flex flex-wrap items-center justify-between gap-2 border-b border-line pb-3">
        <div className="min-w-0">
          <h1 className="truncate text-lg font-semibold text-fg">{session.data.title}</h1>
          <p className="text-xs text-fg-muted">{session.data.schema_name ? `Data source: ${session.data.schema_name}` : "Data source unavailable"}</p>
        </div>
      </header>

      <div className="min-h-0 flex-1 overflow-y-auto py-4" aria-live="off">
        {thread.hasNextPage && (
          <div className="mb-4 flex justify-center">
            <Button size="sm" variant="ghost" onClick={() => void thread.fetchNextPage()} loading={thread.isFetchingNextPage}>
              Load earlier messages
            </Button>
          </div>
        )}
        {thread.isPending ? (
          <SkeletonText lines={4} />
        ) : thread.isError ? (
          <Alert tone="error">{errorMessage(thread.error, "Messages could not be loaded.")}</Alert>
        ) : messages.length === 0 ? (
          <EmptyState
            icon={MessagesSquare}
            title="Ask your first question"
            description="For example: Which regions had the highest revenue last month? Then follow up with “And by product?”"
          />
        ) : (
          <ol className="space-y-4" aria-label="Messages">
            {messages.map((message) =>
              message.role === "user" ? (
                <UserBubble key={message.id} message={message} />
              ) : (
                <AssistantMessage
                  key={message.id}
                  message={message}
                  stage={message.id === pending?.id ? progress.stage : null}
                  latest={message.id === lastAssistant?.id}
                  busy={busyAction || send.isPending}
                  onCancel={(m) => cancel.mutate(m.id)}
                  onRetry={retry}
                  onRegenerate={(m) => regenerate.mutate(m.id)}
                  onAnswerClarification={() => {
                    setReplyToClarification(true);
                    textareaRef.current?.focus();
                  }}
                />
              ),
            )}
          </ol>
        )}
        <div ref={bottomRef} />
      </div>

      <div className="space-y-2 border-t border-line pt-3">
        {actionError && <Alert tone="error">{errorMessage(actionError)}</Alert>}
        {notice && <Alert tone="info">{notice}</Alert>}
        {send.error && !notice && <Alert tone="error">{errorMessage(send.error, "The message could not be sent.")}</Alert>}
        {archived ? (
          <Alert tone="info" title="This conversation is archived">
            <span>Restore it to ask more questions. </span>
            <Button size="sm" variant="secondary" onClick={() => update.mutate({ sessionId, status: "active" })} loading={update.isPending}>
              Restore conversation
            </Button>
          </Alert>
        ) : (
          <Composer
            value={draft}
            onChange={setDraft}
            onSubmit={() => submit()}
            maxChars={maxChars}
            disabled={Boolean(pending)}
            disabledReason={pending ? "Wait for the current answer, or cancel it." : undefined}
            sending={send.isPending}
            clarification={openClarification?.question ?? null}
            replyToClarification={replyToClarification}
            onAskSomethingElse={() => setReplyToClarification(false)}
            onAnswerClarification={() => setReplyToClarification(true)}
            textareaRef={textareaRef}
          />
        )}
      </div>
    </div>
  );
}

/** Module 14: conversations about the company's data, with follow-ups and clarifications. */
export function ChatPage() {
  const { sessionId } = useParams();
  const navigate = useNavigate();
  const [drawer, setDrawer] = useState(false);
  const [starting, setStarting] = useState(false);
  useDocumentTitle(sessionId ? undefined : "Conversations");
  const showNew = !sessionId || starting;

  const sidebar = (
    <ConversationSidebar
      activeId={sessionId}
      onNew={() => {
        setStarting(true);
        setDrawer(false);
        void navigate("/chat");
      }}
      onNavigate={() => {
        setStarting(false);
        setDrawer(false);
      }}
      onDeleted={(id) => {
        if (id === sessionId) void navigate("/chat");
      }}
    />
  );

  return (
    <div className="flex h-[calc(100dvh-8rem)] min-h-[28rem] gap-6">
      <aside className="hidden w-72 shrink-0 lg:block" aria-label="Conversation list">
        {sidebar}
      </aside>
      <Drawer open={drawer} onClose={() => setDrawer(false)} title="Conversations">
        <div className="h-full p-4">{sidebar}</div>
      </Drawer>
      <section className="flex min-w-0 flex-1 flex-col" aria-label="Conversation">
        <div className="mb-2 lg:hidden">
          <Button size="sm" variant="secondary" onClick={() => setDrawer(true)}>
            <PanelLeftOpen aria-hidden="true" className="h-4 w-4" /> Conversations
          </Button>
        </div>
        {showNew ? (
          <div className="flex flex-1 items-center justify-center">
            <NewConversation
              onCreated={(id) => {
                setStarting(false);
                void navigate(`/chat/${id}`);
              }}
            />
          </div>
        ) : (
          <Conversation key={sessionId} sessionId={sessionId!} />
        )}
      </section>
    </div>
  );
}
