"""Messages: submit (idempotent, ordered, one in flight per conversation), read, cancel, regenerate answers.

Lifecycle of a turn::

    user message (completed)  ─┐
    assistant message pending ─┴─> processing ─> completed | awaiting_clarification | failed | cancelled

Both messages are written in one transaction while the conversation row is
locked, so sequence numbers have no gaps or duplicates under concurrent sends.
A partial unique index allows one pending or processing assistant message per
conversation; a second concurrent send gets 409. A resent request with the same
``client_message_id`` returns the stored pair and starts nothing.

Answer text is shown only while the viewer may still see the result it was
written from (Module 12 delivery decision, current permissions); otherwise the
message reports that it was withheld, as Module 13 does for the answer itself.
"""

import logging
import re
import uuid
from collections.abc import Callable, Sequence
from datetime import UTC, datetime
from typing import Any

from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.conversations.policies.limits import ChatLimits
from app.conversations.policies.pipeline import CANCELLABLE_STAGES, Stage
from app.conversations.repositories.chat_repository import ChatRepository, MessageSearch
from app.conversations.schemas.api import (
    ClarificationView,
    MessageActions,
    MessagePage,
    MessageView,
    SearchHit,
    SearchPage,
    SendMessageRequest,
    SendMessageResponse,
    StreamEvent,
)
from app.conversations.services.events import EventRecorder
from app.conversations.services.session_service import (
    DEFAULT_TITLE,
    ChatSchemaUnavailableError,
    ChatSessionBusyError,
    ChatSessionNotFoundError,
    owned_session,
)
from app.core.exceptions import ConflictError, InvalidInputError, NotFoundError
from app.database.transaction import transaction
from app.models.chat import ChatMessage, ChatSession
from app.models.user import User

logger = logging.getLogger("app.conversations")

WITHHELD_TEXT = "This answer is no longer available to you because your data permissions changed."
_CONTROL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
SNIPPET_CHARS = 160

DeliveryCheck = Callable[[User, uuid.UUID], Any]


class ChatMessageNotFoundError(NotFoundError):
    code = "CHAT_MESSAGE_NOT_FOUND"
    message = "The message was not found."


class ChatMessageInvalidError(InvalidInputError):
    code = "CHAT_MESSAGE_INVALID"
    message = "The message cannot be sent."


class ChatSessionArchivedError(ConflictError):
    code = "CHAT_SESSION_ARCHIVED"
    message = "This conversation is archived. Restore it to continue."


class ChatMessageNotCancellableError(ConflictError):
    code = "CHAT_MESSAGE_NOT_CANCELLABLE"
    message = "This message can no longer be cancelled: the query may already be running."


class ChatAnswerNotRegenerableError(ConflictError):
    code = "CHAT_ANSWER_NOT_REGENERABLE"
    message = "The answer to this message cannot be generated again."


def _title_from(message: str) -> str:
    line = " ".join(message.split())
    return line if len(line) <= 80 else line[:77].rstrip() + "…"


class ChatMessageService:
    def __init__(self, session: AsyncSession, *, limits: ChatLimits,
                 clock: Callable[[], datetime] | None = None, notifier: Any | None = None) -> None:
        self._session = session
        self._limits = limits
        self._repo = ChatRepository(session)
        self._clock = clock or (lambda: datetime.now(UTC))
        self._events = EventRecorder(session, notifier)

    # =========================================================================================
    # submit
    # =========================================================================================

    def _clean(self, text: str) -> str:
        text = text.replace("\r\n", "\n").strip()
        if _CONTROL.search(text):
            raise ChatMessageInvalidError("The message contains characters that are not allowed.")
        if not text:
            raise ChatMessageInvalidError("Type a message first.")
        if len(text) > self._limits.max_message_chars:
            raise ChatMessageInvalidError(f"The message is too long (at most {self._limits.max_message_chars} "
                                          "characters).")
        return text

    async def submit(self, user: User, session_id: uuid.UUID, request: SendMessageRequest) -> SendMessageResponse:
        text = self._clean(request.message)
        try:
            async with transaction(self._session):
                chat = await owned_session(self._session, user, session_id, for_update=True)
                if request.client_message_id:
                    existing = await self._repo.message_by_client_id(chat.id, request.client_message_id)
                    if existing is not None:
                        return await self._replay(user, existing)
                if chat.status != "active":
                    raise ChatSessionArchivedError()
                if chat.schema_source_id is None:
                    raise ChatSchemaUnavailableError()
                if await self._repo.active_assistant_message(chat.id) is not None:
                    raise ChatSessionBusyError()
                now = self._clock()
                correlation_id = uuid.uuid4()
                details: dict[str, Any] = {}
                if request.reply_to_clarification is not None:
                    details["reply_to_clarification"] = request.reply_to_clarification
                user_message = ChatMessage(
                    session_id=chat.id, user_id=user.id, role="user", content=text, message_type="text",
                    status="completed", sequence_number=chat.message_count + 1,
                    client_message_id=request.client_message_id, correlation_id=correlation_id, details=details,
                    completed_at=now)
                self._session.add(user_message)
                await self._session.flush()
                assistant = ChatMessage(
                    session_id=chat.id, user_id=user.id, role="assistant", content="", message_type="text",
                    status="pending", sequence_number=chat.message_count + 2, parent_message_id=user_message.id,
                    correlation_id=correlation_id, stage=Stage.MESSAGE_RECEIVED.value, details={})
                self._session.add(assistant)
                chat.message_count += 2
                chat.last_message_at = now
                if chat.title == DEFAULT_TITLE and chat.message_count == 2:
                    chat.title = _title_from(text)
                await self._session.flush()
                await self._events.emit(assistant, Stage.MESSAGE_RECEIVED.value, {"status": "pending"}, commit=False)
                self._repo.audit("message_received", session_id=chat.id, message_id=assistant.id, user_id=user.id,
                                 stage=Stage.MESSAGE_RECEIVED.value, status="pending", correlation_id=correlation_id,
                                 details={"user_message_id": str(user_message.id), "chars": len(text)})
        except IntegrityError:
            # A concurrent send won the race: the same client id (replay) or another message in flight (busy).
            await self._session.rollback()
            if request.client_message_id:
                existing = await self._repo.message_by_client_id(session_id, request.client_message_id)
                if existing is not None and existing.user_id == user.id:
                    return await self._replay(user, existing)
            raise ChatSessionBusyError() from None
        await self._session.refresh(user_message)
        await self._session.refresh(assistant)
        return SendMessageResponse(user_message=self.view(user_message), assistant_message=self.view(assistant))

    async def _replay(self, user: User, user_message: ChatMessage) -> SendMessageResponse:
        reply = await self._repo.reply_to(user_message.id)
        if reply is None:  # cannot happen: both are written together
            raise ChatMessageNotFoundError()
        return SendMessageResponse(user_message=self.view(user_message), assistant_message=self.view(reply),
                                   replayed=True)

    async def reload(self, user: User, sent: SendMessageResponse) -> SendMessageResponse:
        user_message = await self._owned_message(user, sent.user_message.id)
        reply = await self._owned_message(user, sent.assistant_message.id)
        return SendMessageResponse(user_message=self.view(user_message), assistant_message=self.view(reply),
                                   replayed=sent.replayed)

    # =========================================================================================
    # reads
    # =========================================================================================

    async def _owned_message(self, user: User, message_id: uuid.UUID) -> ChatMessage:
        message = await self._repo.get_message(message_id)
        if message is None or message.user_id != user.id or message.role == "system":
            raise ChatMessageNotFoundError()
        chat = await self._repo.get_session(message.session_id)
        if chat is None or chat.user_id != user.id or chat.status == "deleted":
            raise ChatMessageNotFoundError()
        return message

    async def owned_message(self, user: User, message_id: uuid.UUID) -> ChatMessage:
        return await self._owned_message(user, message_id)

    async def list_messages(self, user: User, session_id: uuid.UUID, *, before: int | None, after: int | None, limit: int,
                   delivery: DeliveryCheck | None) -> MessagePage:
        chat = await owned_session(self._session, user, session_id)
        rows, more = await self._repo.page_messages(chat.id, before_sequence=before, after_sequence=after, limit=limit)
        return MessagePage(items=await self.views(user, rows, delivery), has_more=more)

    async def get(self, user: User, message_id: uuid.UUID, delivery: DeliveryCheck | None) -> MessageView:
        message = await self._owned_message(user, message_id)
        return (await self.views(user, [message], delivery))[0]

    async def events(self, user: User, message_id: uuid.UUID, after: int) -> list[StreamEvent]:
        message = await self._owned_message(user, message_id)
        rows = await self._repo.events_after(message.id, after)
        return [StreamEvent(id=f"{message.id}:{e.sequence}", message_id=message.id, sequence=e.sequence,
                            event_type=e.event_type, created_at=e.created_at, payload=e.payload or {}) for e in rows]

    async def views(self, user: User, rows: Sequence[ChatMessage], delivery: DeliveryCheck | None) -> list[MessageView]:
        decisions: dict[uuid.UUID, bool] = {}
        views = []
        for message in rows:
            execution = (message.details or {}).get("execution_id")
            withheld = False
            if delivery is not None and execution and message.role == "assistant" and message.status == "completed":
                execution_id = uuid.UUID(str(execution))
                if execution_id not in decisions:
                    decision = await delivery(user, execution_id)
                    decisions[execution_id] = bool(getattr(decision, "allowed", False))
                withheld = not decisions[execution_id]
            views.append(self.view(message, withheld=withheld))
        return views

    def view(self, message: ChatMessage, *, withheld: bool = False) -> MessageView:
        details = message.details or {}
        clarification = None
        state = details.get("clarification")
        if message.message_type == "clarification" and isinstance(state, dict):
            expires = state.get("expires_at")
            clarification = ClarificationView(
                question=str(state.get("question", message.content)), round=int(state.get("round", 1)),
                original_question=str(state.get("original_question", "")),
                expires_at=datetime.fromisoformat(expires) if expires else None,
                options=[str(o) for o in state.get("options", []) if isinstance(o, str)][:10],
            )
        active = message.status in ("pending", "processing")
        execution_id = details.get("execution_id")
        answer_id = details.get("answer_id")
        actions = MessageActions(
            can_cancel=active and message.cancel_requested_at is None
            and (message.stage in {s.value for s in CANCELLABLE_STAGES} or message.stage is None),
            can_retry=message.status in ("failed", "cancelled") and bool(details.get("retryable")),
            can_regenerate_answer=bool(execution_id) and not withheld and message.role == "assistant" and (
                (message.status == "failed" and bool(details.get("can_regenerate_answer")))
                or (message.status == "completed" and message.message_type == "business_answer")),
        )
        content = WITHHELD_TEXT if withheld else message.content
        return MessageView(
            id=message.id, session_id=message.session_id, role=message.role,  # type: ignore[arg-type]
            content=content, message_type=message.message_type,  # type: ignore[arg-type]
            status=message.status,  # type: ignore[arg-type]
            sequence_number=message.sequence_number, parent_message_id=message.parent_message_id,
            stage=message.stage, failure_category=message.failure_category, correlation_id=message.correlation_id,
            created_at=message.created_at, updated_at=message.updated_at, completed_at=message.completed_at,
            clarification=clarification,
            interpreted_question=None if withheld else details.get("interpreted_question"),
            follow_up=bool((details.get("follow_up") or {}).get("is_follow_up")),
            execution_id=None if withheld or not execution_id else uuid.UUID(str(execution_id)),
            answer_id=None if withheld or not answer_id else uuid.UUID(str(answer_id)),
            withheld=withheld, actions=actions,
        )

    # =========================================================================================
    # actions
    # =========================================================================================

    async def cancel(self, user: User, message_id: uuid.UUID) -> MessageView:
        """Honoured only before the query reaches the company API; the orchestrator checks under the same lock."""
        await self._owned_message(user, message_id)
        async with transaction(self._session):
            message = await self._repo.get_message(message_id, for_update=True)
            if message is None or message.role != "assistant" or message.status not in ("pending", "processing"):
                raise ChatMessageNotCancellableError()
            if message.stage is not None and message.stage not in {s.value for s in CANCELLABLE_STAGES}:
                raise ChatMessageNotCancellableError()
            message.cancel_requested_at = self._clock()
            if message.status == "pending":
                # Not started yet: the runner will find it cancelled and do nothing.
                message.status, message.failure_category = "cancelled", "cancelled"
                message.content = "Cancelled before the query was run."
                message.message_type, message.completed_at = "error", self._clock()
                message.details = {**(message.details or {}), "retryable": True}
                await self._events.emit(message, Stage.CANCELLED.value, {"status": "cancelled"}, commit=False)
                self._repo.audit("message_cancelled", session_id=message.session_id, message_id=message.id,
                                 user_id=user.id, stage=Stage.CANCELLED.value, status="cancelled",
                                 failure_category="cancelled", correlation_id=message.correlation_id)
        await self._session.refresh(message)
        return self.view(message)

    async def request_answer_regeneration(self, user: User, message_id: uuid.UUID,
                                          regenerations_left: Callable[[uuid.UUID], Any]) -> MessageView:
        """Queue a new answer from the stored execution result (never a new execution)."""
        await self._owned_message(user, message_id)
        try:
            async with transaction(self._session):
                message = await self._repo.get_message(message_id, for_update=True)
                assert message is not None
                details = dict(message.details or {})
                execution = details.get("execution_id")
                regenerable = bool(execution) and message.role == "assistant" and (
                    (message.status == "failed" and details.get("can_regenerate_answer"))
                    or (message.status == "completed" and message.message_type == "business_answer"))
                if not regenerable:
                    raise ChatAnswerNotRegenerableError()
                chat = await self._repo.get_session(message.session_id, for_update=True)
                if chat is None or chat.status != "active":
                    raise ChatSessionArchivedError()
                if details.get("answer_id") and await regenerations_left(uuid.UUID(str(execution))) < 1:
                    raise ChatAnswerNotRegenerableError("No answer regenerations are left for this result.")
                details.update({"regenerating_answer": True, "can_regenerate_answer": False})
                message.details = details
                message.status, message.failure_category, message.completed_at = "pending", None, None
                await self._session.flush()
                await self._events.emit(message, Stage.MESSAGE_RECEIVED.value, {"status": "pending",
                                                                                "regenerating_answer": True},
                                        commit=False)
        except IntegrityError:
            await self._session.rollback()
            raise ChatSessionBusyError() from None
        await self._session.refresh(message)
        return self.view(message)

    # =========================================================================================
    # search
    # =========================================================================================

    async def search(self, user: User, search: MessageSearch, *, offset: int, limit: int,
                     delivery: DeliveryCheck | None) -> SearchPage:
        rows, total = await self._repo.search_messages(search, offset=offset, limit=limit)
        views = await self.views(user, [m for m, _ in rows], delivery)
        items = []
        withheld = 0
        for (message, chat), view in zip(rows, views, strict=True):
            if view.withheld:
                # The match was in text the viewer may no longer see: the hit itself would reveal it.
                withheld += 1
                continue
            items.append(SearchHit(
                session_id=chat.id, session_title=chat.title, session_status=chat.status,  # type: ignore[arg-type]
                message_id=message.id, role=message.role,  # type: ignore[arg-type]
                message_type=message.message_type,  # type: ignore[arg-type]
                status=message.status,  # type: ignore[arg-type]
                snippet=_snippet(view.content, search.query), created_at=message.created_at))
        return SearchPage(items=items, total=max(0, total - withheld), offset=offset, limit=limit)


def _snippet(content: str, query: str) -> str:
    text = " ".join(content.split())
    words = [w.lower() for w in re.findall(r"[^\W_]+", query)]
    lower = text.lower()
    position = min((lower.find(w) for w in words if lower.find(w) >= 0), default=0)
    start = max(0, position - SNIPPET_CHARS // 3)
    snippet = text[start:start + SNIPPET_CHARS]
    return ("…" if start > 0 else "") + snippet + ("…" if start + SNIPPET_CHARS < len(text) else "")


__all__ = ["ChatMessageService", "ChatSessionNotFoundError", "ChatSession"]
