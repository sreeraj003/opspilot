"""Queries for conversations. Every read that serves a user is filtered by ``user_id`` in SQL.

The repository flushes and never commits; services own the transactions.
"""

import re
import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from sqlalchemy import Select, exists, func, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.chat import ChatEvent, ChatMessage, ChatMessageArtifact, ChatMessageEvent, ChatSession

_TOKEN = re.compile(r"[^\W_]+", re.UNICODE)
MAX_SEARCH_TOKENS = 8


def prefix_tsquery(text_query: str) -> str | None:
    """A safe ``to_tsquery`` string: every word becomes a prefix term, all required (``a:* & b:*``).

    Only letters and digits survive, so no tsquery operator can be injected.
    """
    tokens = [t.lower() for t in _TOKEN.findall(text_query)][:MAX_SEARCH_TOKENS]
    tokens = [t[:40] for t in tokens if t]
    return " & ".join(f"{t}:*" for t in tokens) if tokens else None


def like_pattern(text_query: str) -> str:
    escaped = text_query.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    return f"%{escaped}%"


@dataclass(frozen=True, slots=True)
class SessionFilter:
    user_id: uuid.UUID
    statuses: tuple[str, ...] = ("active",)
    search: str | None = None
    schema_source_id: uuid.UUID | None = None
    date_from: datetime | None = None
    date_to: datetime | None = None


@dataclass(frozen=True, slots=True)
class MessageSearch:
    user_id: uuid.UUID
    query: str
    session_statuses: tuple[str, ...] = ("active", "archived")
    schema_source_id: uuid.UUID | None = None
    message_statuses: tuple[str, ...] = ()
    date_from: datetime | None = None
    date_to: datetime | None = None


class ChatRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    # --- sessions ---------------------------------------------------------------------------------------

    async def get_session(self, session_id: uuid.UUID, *, for_update: bool = False) -> ChatSession | None:
        statement = select(ChatSession).where(ChatSession.id == session_id)
        if for_update:
            statement = statement.with_for_update()
        return (await self._session.execute(statement.execution_options(populate_existing=True))).scalar_one_or_none()

    async def count_sessions(self, user_id: uuid.UUID) -> int:
        return int(await self._session.scalar(
            select(func.count()).select_from(ChatSession)
            .where(ChatSession.user_id == user_id, ChatSession.status != "deleted")) or 0)

    def _session_query(self, f: SessionFilter) -> Select[Any]:
        statement = select(ChatSession).where(ChatSession.user_id == f.user_id, ChatSession.status.in_(f.statuses))
        if f.schema_source_id is not None:
            statement = statement.where(ChatSession.schema_source_id == f.schema_source_id)
        if f.date_from is not None:
            statement = statement.where(ChatSession.last_message_at >= f.date_from)
        if f.date_to is not None:
            statement = statement.where(ChatSession.last_message_at < f.date_to)
        if f.search:
            conditions = [ChatSession.title.ilike(like_pattern(f.search), escape="\\")]
            tsquery = prefix_tsquery(f.search)
            if tsquery is not None:
                # Messages of the same user's session; system messages are never searchable.
                conditions.append(exists().where(
                    ChatMessage.session_id == ChatSession.id, ChatMessage.user_id == f.user_id,
                    ChatMessage.role != "system",
                    func.to_tsvector("simple", ChatMessage.content).op("@@")(func.to_tsquery("simple", tsquery)),
                ))
            statement = statement.where(or_(*conditions))
        return statement

    async def page_sessions(self, f: SessionFilter, *, offset: int, limit: int) -> tuple[Sequence[ChatSession], int]:
        statement = self._session_query(f)
        total = int(await self._session.scalar(select(func.count()).select_from(statement.subquery())) or 0)
        rows = (await self._session.execute(
            statement.order_by(ChatSession.last_message_at.desc(), ChatSession.id).offset(offset).limit(limit)
        )).scalars().all()
        return rows, total

    # --- messages ---------------------------------------------------------------------------------------

    async def get_message(self, message_id: uuid.UUID, *, for_update: bool = False) -> ChatMessage | None:
        statement = select(ChatMessage).where(ChatMessage.id == message_id)
        if for_update:
            statement = statement.with_for_update()
        return (await self._session.execute(statement.execution_options(populate_existing=True))).scalar_one_or_none()

    async def message_by_client_id(self, session_id: uuid.UUID, client_message_id: str) -> ChatMessage | None:
        return (await self._session.execute(
            select(ChatMessage).where(ChatMessage.session_id == session_id, ChatMessage.role == "user",
                                      ChatMessage.client_message_id == client_message_id)
        )).scalar_one_or_none()

    async def reply_to(self, user_message_id: uuid.UUID) -> ChatMessage | None:
        return (await self._session.execute(
            select(ChatMessage).where(ChatMessage.parent_message_id == user_message_id,
                                      ChatMessage.role == "assistant")
            .order_by(ChatMessage.sequence_number).limit(1)
        )).scalar_one_or_none()

    async def active_assistant_message(self, session_id: uuid.UUID) -> ChatMessage | None:
        return (await self._session.execute(
            select(ChatMessage).where(ChatMessage.session_id == session_id, ChatMessage.role == "assistant",
                                      ChatMessage.status.in_(("pending", "processing")))
        )).scalar_one_or_none()

    async def page_messages(self, session_id: uuid.UUID, *, before_sequence: int | None, after_sequence: int | None,
                            limit: int) -> tuple[Sequence[ChatMessage], bool]:
        """Messages in ascending order. ``before`` pages back from the newest; ``after`` reads forward."""
        base = select(ChatMessage).where(ChatMessage.session_id == session_id, ChatMessage.role != "system")
        if after_sequence is not None:
            rows = (await self._session.execute(
                base.where(ChatMessage.sequence_number > after_sequence)
                .order_by(ChatMessage.sequence_number).limit(limit + 1))).scalars().all()
            return rows[:limit], len(rows) > limit
        if before_sequence is not None:
            base = base.where(ChatMessage.sequence_number < before_sequence)
        rows = (await self._session.execute(
            base.order_by(ChatMessage.sequence_number.desc()).limit(limit + 1))).scalars().all()
        more = len(rows) > limit
        return list(reversed(rows[:limit])), more

    async def recent_turns(self, session_id: uuid.UUID, *, before_sequence: int, since: datetime,
                           limit: int) -> Sequence[ChatMessage]:
        """Recent assistant replies that interpreted a question (newest first): candidates for follow-up context."""
        return (await self._session.execute(
            select(ChatMessage).where(
                ChatMessage.session_id == session_id, ChatMessage.role == "assistant",
                ChatMessage.sequence_number < before_sequence, ChatMessage.created_at >= since,
                ChatMessage.message_type.in_(("business_answer", "execution_status")),
                ChatMessage.status == "completed",
            ).order_by(ChatMessage.sequence_number.desc()).limit(limit)
        )).scalars().all()

    async def pending_clarification(self, session_id: uuid.UUID) -> ChatMessage | None:
        return (await self._session.execute(
            select(ChatMessage).where(ChatMessage.session_id == session_id, ChatMessage.role == "assistant",
                                      ChatMessage.status == "awaiting_clarification")
            .order_by(ChatMessage.sequence_number.desc()).limit(1)
        )).scalar_one_or_none()

    async def search_messages(self, s: MessageSearch, *, offset: int, limit: int
                              ) -> tuple[Sequence[tuple[ChatMessage, ChatSession]], int]:
        tsquery = prefix_tsquery(s.query)
        if tsquery is None:
            return [], 0
        statement = (
            select(ChatMessage, ChatSession).join(ChatSession, ChatSession.id == ChatMessage.session_id)
            .where(ChatMessage.user_id == s.user_id, ChatSession.user_id == s.user_id,
                   ChatSession.status.in_(s.session_statuses), ChatMessage.role != "system",
                   func.to_tsvector("simple", ChatMessage.content).op("@@")(func.to_tsquery("simple", tsquery)))
        )
        if s.schema_source_id is not None:
            statement = statement.where(ChatSession.schema_source_id == s.schema_source_id)
        if s.message_statuses:
            statement = statement.where(ChatMessage.status.in_(s.message_statuses))
        if s.date_from is not None:
            statement = statement.where(ChatMessage.created_at >= s.date_from)
        if s.date_to is not None:
            statement = statement.where(ChatMessage.created_at < s.date_to)
        total = int(await self._session.scalar(
            select(func.count()).select_from(statement.with_only_columns(ChatMessage.id).subquery())) or 0)
        rows = (await self._session.execute(
            statement.order_by(ChatMessage.created_at.desc(), ChatMessage.id).offset(offset).limit(limit))).all()
        return [(row[0], row[1]) for row in rows], total

    # --- artifacts and events ---------------------------------------------------------------------------

    async def artifacts(self, message_ids: Sequence[uuid.UUID]) -> Sequence[ChatMessageArtifact]:
        if not message_ids:
            return []
        return (await self._session.execute(
            select(ChatMessageArtifact).where(ChatMessageArtifact.message_id.in_(list(message_ids)))
            .order_by(ChatMessageArtifact.created_at, ChatMessageArtifact.id)
        )).scalars().all()

    async def add_artifact(self, message_id: uuid.UUID, artifact_type: str, reference_id: uuid.UUID,
                           metadata: dict[str, Any]) -> None:
        present = await self._session.scalar(select(ChatMessageArtifact.id).where(
            ChatMessageArtifact.message_id == message_id, ChatMessageArtifact.artifact_type == artifact_type,
            ChatMessageArtifact.artifact_reference_id == reference_id))
        if present is None:
            self._session.add(ChatMessageArtifact(message_id=message_id, artifact_type=artifact_type,
                                                  artifact_reference_id=reference_id, metadata_=metadata))
            await self._session.flush()

    async def next_event_sequence(self, message_id: uuid.UUID) -> int:
        current = await self._session.scalar(
            select(func.max(ChatMessageEvent.sequence)).where(ChatMessageEvent.message_id == message_id))
        return int(current or 0) + 1

    async def events_after(self, message_id: uuid.UUID, after: int, *, limit: int = 100) -> Sequence[ChatMessageEvent]:
        return (await self._session.execute(
            select(ChatMessageEvent).where(ChatMessageEvent.message_id == message_id, ChatMessageEvent.sequence > after)
            .order_by(ChatMessageEvent.sequence).limit(limit)
        )).scalars().all()

    def audit(self, event_type: str, **values: Any) -> None:
        self._session.add(ChatEvent(event_type=event_type, **values))

    # --- sweeps -----------------------------------------------------------------------------------------

    async def stale_active_messages(self, cutoff: datetime, *, limit: int = 100) -> Sequence[ChatMessage]:
        return (await self._session.execute(
            select(ChatMessage).where(ChatMessage.status.in_(("pending", "processing")), ChatMessage.updated_at < cutoff)
            .order_by(ChatMessage.updated_at).limit(limit).with_for_update(skip_locked=True)
        )).scalars().all()

    async def expire_clarifications(self, cutoff: datetime) -> int:
        result: Any = await self._session.execute(
            update(ChatMessage)
            .where(ChatMessage.status == "awaiting_clarification", ChatMessage.created_at < cutoff)
            .values(status="cancelled", failure_category="clarification_expired", stage="cancelled",
                    updated_at=func.now())
            .execution_options(synchronize_session=False)
        )
        return int(result.rowcount or 0)
