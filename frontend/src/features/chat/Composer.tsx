import { CircleHelp, SendHorizontal, X } from "lucide-react";
import { useId, useRef, type FormEvent, type KeyboardEvent } from "react";

import { Button } from "@/components/ui/Button";
import { cn } from "@/utils/cn";

export interface ComposerProps {
  value: string;
  onChange: (value: string) => void;
  onSubmit: () => void;
  maxChars: number;
  disabled: boolean;
  disabledReason?: string;
  sending: boolean;
  /** The pending clarification question this message would answer, if any. */
  clarification?: string | null;
  replyToClarification: boolean;
  onAskSomethingElse: () => void;
  onAnswerClarification: () => void;
  textareaRef?: React.RefObject<HTMLTextAreaElement | null>;
}

/** Enter sends; Shift+Enter starts a new line. The text is sent as typed: the server validates it. */
export function Composer({
  value,
  onChange,
  onSubmit,
  maxChars,
  disabled,
  disabledReason,
  sending,
  clarification,
  replyToClarification,
  onAskSomethingElse,
  onAnswerClarification,
  textareaRef,
}: ComposerProps) {
  const fallbackRef = useRef<HTMLTextAreaElement>(null);
  const ref = textareaRef ?? fallbackRef;
  const hintId = useId();
  const tooLong = value.length > maxChars;
  const canSend = !disabled && !sending && value.trim().length > 0 && !tooLong;

  const submit = (event?: FormEvent) => {
    event?.preventDefault();
    if (canSend) onSubmit();
  };

  const onKeyDown = (event: KeyboardEvent<HTMLTextAreaElement>) => {
    if (event.key === "Enter" && !event.shiftKey && !event.nativeEvent.isComposing) {
      event.preventDefault();
      submit();
    }
  };

  const answering = Boolean(clarification) && replyToClarification;
  return (
    <form onSubmit={submit} className="space-y-2" aria-label="Ask a question">
      {clarification && (
        <div className="flex flex-wrap items-center justify-between gap-2 rounded-md border border-warning-line bg-warning-subtle px-3 py-2 text-xs text-warning-text">
          <span className="flex items-center gap-1.5">
            <CircleHelp aria-hidden="true" className="h-3.5 w-3.5" />
            {answering ? "Your next message answers the clarification question." : "Your next message is a new question."}
          </span>
          {answering ? (
            <Button type="button" size="sm" variant="ghost" onClick={onAskSomethingElse}>
              <X aria-hidden="true" className="h-3.5 w-3.5" /> Ask something else instead
            </Button>
          ) : (
            <Button type="button" size="sm" variant="ghost" onClick={onAnswerClarification}>
              Answer the clarification
            </Button>
          )}
        </div>
      )}
      <div className="flex items-end gap-2 rounded-lg border border-line bg-surface p-2 shadow-xs focus-within:border-accent focus-within:ring-2 focus-within:ring-accent/25">
        <label className="sr-only" htmlFor={`${hintId}-input`}>
          {answering ? "Your answer" : "Your question"}
        </label>
        <textarea
          id={`${hintId}-input`}
          ref={ref}
          rows={1}
          value={value}
          onChange={(event) => onChange(event.target.value)}
          onKeyDown={onKeyDown}
          disabled={disabled}
          aria-describedby={hintId}
          aria-invalid={tooLong || undefined}
          placeholder={disabled ? disabledReason : answering ? "Type your answer…" : "Ask a question about your data…"}
          className="max-h-48 min-h-9 flex-1 resize-none bg-transparent px-2 py-1.5 text-sm text-fg outline-none placeholder:text-fg-muted disabled:cursor-not-allowed"
        />
        <Button type="submit" size="icon" disabled={!canSend} loading={sending} aria-label={answering ? "Send answer" : "Send question"}>
          <SendHorizontal aria-hidden="true" className="h-4 w-4" />
        </Button>
      </div>
      <p id={hintId} className={cn("flex justify-between gap-2 text-[11px]", tooLong ? "text-danger-text" : "text-fg-muted")}>
        <span>{disabled && disabledReason ? disabledReason : "Enter to send, Shift+Enter for a new line."}</span>
        <span aria-live="polite">
          {value.length}/{maxChars}
        </span>
      </p>
    </form>
  );
}
