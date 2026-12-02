import { Archive, ArchiveRestore, MessageSquarePlus, MoreHorizontal, Pencil, Trash2 } from "lucide-react";
import { useState } from "react";
import { Link } from "react-router";

import { Badge } from "@/components/ui/Badge";
import { Button } from "@/components/ui/Button";
import { ConfirmDialog, Dialog, DialogActions } from "@/components/ui/Dialog";
import { DropdownMenu } from "@/components/ui/DropdownMenu";
import { Input, SearchInput } from "@/components/ui/Input";
import { SkeletonText } from "@/components/ui/Skeleton";
import { useDeleteSession, useHistorySearch, useSessions, useUpdateSession } from "@/features/chat/hooks";
import { useDebounced } from "@/hooks/useDebounced";
import type { ChatSession } from "@/types/chat";
import { cn } from "@/utils/cn";
import { errorMessage } from "@/utils/errors";
import { formatDate } from "@/utils/format";

export interface ConversationSidebarProps {
  activeId: string | undefined;
  onNew: () => void;
  onNavigate?: () => void;
  onDeleted: (sessionId: string) => void;
}

function RenameDialog({ session, onClose }: { session: ChatSession; onClose: () => void }) {
  const [title, setTitle] = useState(session.title);
  const update = useUpdateSession();
  const save = () =>
    void update
      .mutateAsync({ sessionId: session.id, title: title.trim() })
      .then(onClose)
      .catch(() => undefined);
  return (
    <Dialog
      open
      title="Rename conversation"
      onClose={onClose}
      footer={
        <DialogActions>
          <Button variant="secondary" onClick={onClose}>
            Cancel
          </Button>
          <Button onClick={save} loading={update.isPending} disabled={!title.trim() || title.trim().length > 200}>
            Save
          </Button>
        </DialogActions>
      }
    >
      <form
        onSubmit={(event) => {
          event.preventDefault();
          save();
        }}
        className="space-y-2"
      >
        <label className="text-sm font-medium text-fg" htmlFor="conversation-title">
          Title
        </label>
        <Input id="conversation-title" value={title} maxLength={200} onChange={(event) => setTitle(event.target.value)} autoFocus />
        {update.error && <p className="text-sm text-danger-text">{errorMessage(update.error)}</p>}
      </form>
    </Dialog>
  );
}

/** Conversation list: search, active / archived, rename, archive, restore and delete. */
export function ConversationSidebar({ activeId, onNew, onNavigate, onDeleted }: ConversationSidebarProps) {
  const [view, setView] = useState<"active" | "archived">("active");
  const [search, setSearch] = useState("");
  const debounced = useDebounced(search, 300);
  const sessions = useSessions({ status: view, search: debounced.trim() || undefined, limit: 50 });
  const history = useHistorySearch(debounced);
  const update = useUpdateSession();
  const remove = useDeleteSession();
  const [renaming, setRenaming] = useState<ChatSession | null>(null);
  const [deleting, setDeleting] = useState<ChatSession | null>(null);

  return (
    <nav aria-label="Conversations" className="flex h-full min-h-0 flex-col gap-3">
      <Button onClick={onNew} fullWidth>
        <MessageSquarePlus aria-hidden="true" className="h-4 w-4" /> New conversation
      </Button>
      <SearchInput label="Search conversations" value={search} onValueChange={setSearch} placeholder="Search conversations" size="sm" />
      <div role="tablist" aria-label="Conversation list" className="flex gap-1 rounded-md bg-surface-muted p-1 text-xs">
        {(["active", "archived"] as const).map((option) => (
          <button
            key={option}
            role="tab"
            type="button"
            aria-selected={view === option}
            onClick={() => setView(option)}
            className={cn(
              "flex-1 rounded px-2 py-1 font-medium",
              view === option ? "bg-surface text-fg shadow-xs" : "text-fg-muted hover:text-fg",
            )}
          >
            {option === "active" ? "Active" : "Archived"}
          </button>
        ))}
      </div>

      <div className="min-h-0 flex-1 space-y-1 overflow-y-auto">
        {sessions.isPending ? (
          <SkeletonText lines={5} />
        ) : sessions.isError ? (
          <p className="text-sm text-danger-text">{errorMessage(sessions.error, "Conversations could not be loaded.")}</p>
        ) : sessions.data.items.length === 0 ? (
          <p className="px-1 text-sm text-fg-muted">
            {debounced ? "No conversations match." : view === "active" ? "No conversations yet." : "No archived conversations."}
          </p>
        ) : (
          <ul className="space-y-0.5" aria-label={view === "active" ? "Active conversations" : "Archived conversations"}>
            {sessions.data.items.map((session) => (
              <li key={session.id} className="group flex items-center gap-1">
                <Link
                  to={`/chat/${session.id}`}
                  onClick={onNavigate}
                  aria-current={session.id === activeId ? "page" : undefined}
                  className={cn(
                    "min-w-0 flex-1 rounded-md px-2 py-1.5 text-sm",
                    session.id === activeId ? "bg-accent-subtle text-accent-text" : "text-fg-secondary hover:bg-surface-muted hover:text-fg",
                  )}
                >
                  <span className="block truncate font-medium">{session.title}</span>
                  <span className="flex items-center gap-1.5 text-[11px] text-fg-muted">
                    {formatDate(session.last_message_at)}
                    {session.processing && <Badge tone="info">Working</Badge>}
                    {session.awaiting_clarification && <Badge tone="warning">Question for you</Badge>}
                  </span>
                </Link>
                <DropdownMenu
                  label={`Actions for ${session.title}`}
                  trigger={(props) => (
                    <button
                      {...props}
                      type="button"
                      aria-label={`Actions for ${session.title}`}
                      className="rounded p-1 text-fg-muted hover:bg-surface-muted hover:text-fg"
                    >
                      <MoreHorizontal aria-hidden="true" className="h-4 w-4" />
                    </button>
                  )}
                  items={[
                    { id: "rename", label: "Rename", icon: <Pencil className="h-4 w-4" />, onSelect: () => setRenaming(session) },
                    session.status === "archived"
                      ? {
                          id: "restore",
                          label: "Restore",
                          icon: <ArchiveRestore className="h-4 w-4" />,
                          onSelect: () => update.mutate({ sessionId: session.id, status: "active" }),
                        }
                      : {
                          id: "archive",
                          label: "Archive",
                          icon: <Archive className="h-4 w-4" />,
                          onSelect: () => update.mutate({ sessionId: session.id, status: "archived" }),
                        },
                    { id: "delete", label: "Delete", tone: "danger", icon: <Trash2 className="h-4 w-4" />, onSelect: () => setDeleting(session) },
                  ]}
                />
              </li>
            ))}
          </ul>
        )}

        {history.data && history.data.items.length > 0 && (
          <section aria-label="Matching messages" className="mt-3 space-y-1 border-t border-line pt-3">
            <h3 className="px-1 text-xs font-semibold text-fg-muted">Matching messages</h3>
            <ul className="space-y-0.5">
              {history.data.items.map((hit) => (
                <li key={hit.message_id}>
                  <Link
                    to={`/chat/${hit.session_id}`}
                    onClick={onNavigate}
                    className="block rounded-md px-2 py-1.5 text-xs text-fg-secondary hover:bg-surface-muted hover:text-fg"
                  >
                    <span className="block truncate font-medium">{hit.session_title}</span>
                    <span className="line-clamp-2 text-fg-muted">{hit.snippet}</span>
                  </Link>
                </li>
              ))}
            </ul>
          </section>
        )}
      </div>

      {update.error && <p className="text-xs text-danger-text">{errorMessage(update.error)}</p>}
      {renaming && <RenameDialog session={renaming} onClose={() => setRenaming(null)} />}
      <ConfirmDialog
        open={Boolean(deleting)}
        title="Delete conversation?"
        description="The conversation and its messages are removed. Query results and answers follow their own retention."
        confirmLabel="Delete"
        tone="danger"
        pending={remove.isPending}
        error={remove.error ? errorMessage(remove.error) : null}
        onCancel={() => setDeleting(null)}
        onConfirm={() => {
          if (!deleting) return;
          const id = deleting.id;
          void remove
            .mutateAsync(id)
            .then(() => {
              setDeleting(null);
              onDeleted(id);
            })
            .catch(() => undefined);
        }}
      />
    </nav>
  );
}
