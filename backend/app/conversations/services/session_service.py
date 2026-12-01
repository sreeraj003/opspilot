"""Conversation sessions: create, list, read, rename, archive, restore, delete.

Ownership is the only access rule: a session is visible to the user who
created it and to nobody else (there is no "read all conversations"
permission). Another user's session id, a guessed id and a deleted session
all answer "not found", so ids reveal nothing.
"""

import uuid
from collections.abc import Callable, Sequence
from datetime import UTC, datetime

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.conversations.policies.limits import ChatLimits
from app.conversations.repositories.chat_repository import ChatRepository, SessionFilter
from app.conversations.schemas.api import CreateSessionRequest, SessionPage, SessionView, UpdateSessionRequest
from app.core.exceptions import ConflictError, InvalidInputError, NotFoundError
from app.database.transaction import transaction
from app.models.chat import ChatMessage, ChatSession
from app.models.schema_registry import SchemaSource
from app.models.user import User

DEFAULT_TITLE = "New conversation"


class ChatSessionNotFoundError(NotFoundError):
    code = "CHAT_SESSION_NOT_FOUND"
    message = "The conversation was not found."


class ChatSchemaUnavailableError(InvalidInputError):
    code = "CHAT_SCHEMA_UNAVAILABLE"
    message = "Choose an active data source for the conversation."


class ChatSessionLimitError(ConflictError):
    code = "CHAT_SESSION_LIMIT"
    message = "You have reached the number of conversations you can keep. Delete or archive older ones first."


class ChatSessionBusyError(ConflictError):
    code = "CHAT_SESSION_BUSY"
    message = "A question is still being answered in this conversation. Wait for it or cancel it first."


async def owned_session(session: AsyncSession, user: User, session_id: uuid.UUID, *,
                        for_update: bool = False) -> ChatSession:
    chat = await ChatRepository(session).get_session(session_id, for_update=for_update)
    if chat is None or chat.user_id != user.id or chat.status == "deleted":
        raise ChatSessionNotFoundError()
    return chat


class ChatSessionService:
    def __init__(self, session: AsyncSession, *, limits: ChatLimits,
                 clock: Callable[[], datetime] | None = None) -> None:
        self._session = session
        self._limits = limits
        self._repo = ChatRepository(session)
        self._clock = clock or (lambda: datetime.now(UTC))

    async def _source(self, schema_source_id: uuid.UUID) -> SchemaSource:
        source = await self._session.get(SchemaSource, schema_source_id)
        if source is None or not source.is_active or getattr(source, "deleted_at", None) is not None:
            raise ChatSchemaUnavailableError()
        return source

    async def create(self, user: User, request: CreateSessionRequest) -> SessionView:
        source = await self._source(request.schema_source_id)
        if await self._repo.count_sessions(user.id) >= self._limits.max_sessions_per_user:
            raise ChatSessionLimitError()
        async with transaction(self._session):
            chat = ChatSession(user_id=user.id, title=request.title or DEFAULT_TITLE, schema_source_id=source.id,
                               status="active", last_message_at=self._clock())
            self._session.add(chat)
            await self._session.flush()
            self._repo.audit("session_created", session_id=chat.id, user_id=user.id, status="active",
                             details={"schema_source_id": str(source.id)})
        await self._session.refresh(chat)
        return (await self.views([chat]))[0]

    async def list_sessions(self, user: User, *, statuses: tuple[str, ...], search: str | None,
                   schema_source_id: uuid.UUID | None, date_from: datetime | None, date_to: datetime | None,
                   offset: int, limit: int) -> SessionPage:
        statuses = tuple(s for s in statuses if s in ("active", "archived")) or ("active",)
        rows, total = await self._repo.page_sessions(SessionFilter(
            user_id=user.id, statuses=statuses, search=(search or "").strip()[:200] or None,
            schema_source_id=schema_source_id, date_from=date_from, date_to=date_to), offset=offset, limit=limit)
        return SessionPage(items=await self.views(rows), total=total, offset=offset, limit=limit)

    async def get(self, user: User, session_id: uuid.UUID) -> SessionView:
        return (await self.views([await owned_session(self._session, user, session_id)]))[0]

    async def update(self, user: User, session_id: uuid.UUID, request: UpdateSessionRequest) -> SessionView:
        async with transaction(self._session):
            chat = await owned_session(self._session, user, session_id, for_update=True)
            if request.title is not None and request.title != chat.title:
                chat.title = request.title
                self._repo.audit("session_renamed", session_id=chat.id, user_id=user.id, status=chat.status)
            if request.status is not None and request.status != chat.status:
                if request.status == "archived":
                    if await self._repo.active_assistant_message(chat.id) is not None:
                        raise ChatSessionBusyError()
                    chat.status, chat.archived_at = "archived", self._clock()
                    self._repo.audit("session_archived", session_id=chat.id, user_id=user.id, status="archived")
                else:
                    chat.status, chat.archived_at = "active", None
                    self._repo.audit("session_restored", session_id=chat.id, user_id=user.id, status="active")
        await self._session.refresh(chat)
        return (await self.views([chat]))[0]

    async def delete(self, user: User, session_id: uuid.UUID) -> None:
        """Hidden at once and for good (no restore); the retention sweep then removes it from the database."""
        async with transaction(self._session):
            chat = await owned_session(self._session, user, session_id, for_update=True)
            if await self._repo.active_assistant_message(chat.id) is not None:
                raise ChatSessionBusyError()
            chat.status, chat.deleted_at = "deleted", self._clock()
            self._repo.audit("session_deleted", session_id=chat.id, user_id=user.id, status="deleted")

    async def views(self, rows: Sequence[ChatSession]) -> list[SessionView]:
        if not rows:
            return []
        ids = [r.id for r in rows]
        source_ids = {r.schema_source_id for r in rows if r.schema_source_id is not None}
        names = {s.id: s.name for s in (await self._session.execute(
            select(SchemaSource).where(SchemaSource.id.in_(source_ids)))).scalars().all()} if source_ids else {}
        states = (await self._session.execute(
            select(ChatMessage.session_id, ChatMessage.status).where(
                ChatMessage.session_id.in_(ids), ChatMessage.role == "assistant",
                ChatMessage.status.in_(("pending", "processing", "awaiting_clarification")))
        )).all()
        processing = {s for s, status in states if status in ("pending", "processing")}
        clarifying = {s for s, status in states if status == "awaiting_clarification"}
        return [
            SessionView(
                id=r.id, title=r.title, schema_source_id=r.schema_source_id,
                schema_name=names.get(r.schema_source_id) if r.schema_source_id else None,
                status=r.status,  # type: ignore[arg-type]
                message_count=r.message_count, created_at=r.created_at, updated_at=r.updated_at,
                last_message_at=r.last_message_at, archived_at=r.archived_at,
                processing=r.id in processing, awaiting_clarification=r.id in clarifying,
            )
            for r in rows
        ]
