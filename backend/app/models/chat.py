"""Conversations (Module 14).

* ``ChatSession``: one conversation, owned by one user and bound to one
  explicitly selected schema source. ``status`` is ``active``, ``archived`` or
  ``deleted`` (hidden at once; removed for good by the retention sweep).
* ``ChatMessage``: one message in a session, ordered by ``sequence_number``
  (unique per session). User messages carry the text the user typed; assistant
  messages carry the reply and the lifecycle ``status``. ``client_message_id``
  makes a resent request idempotent. A partial unique index allows at most one
  assistant message in ``pending`` or ``processing`` per session, so concurrent
  sends cannot run two pipelines in one conversation.
* ``ChatMessageArtifact``: references from an assistant message to the records
  the pipeline produced (intent, SQL generation, validation, execution, answer,
  chart recommendation). Only ids and small display metadata; the artifacts
  themselves stay in their modules and are re-authorized on every read.
* ``ChatMessageEvent``: the ordered status events of one assistant message
  (the Server-Sent Events stream replays them, so a reconnecting client misses
  nothing). Safe display data only.
* ``ChatEvent``: append-only conversation audit log (ids, stage, duration,
  status, failure category; never message text, SQL, rows or prompts). Part of
  the Module 17 audit trail.
"""

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import CheckConstraint, ForeignKey, Index, Integer, String, Text, UniqueConstraint, func, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.database.base import Base
from app.models.base_model import TimestampMixin, UUIDPrimaryKeyMixin

SESSION_STATUSES = ("active", "archived", "deleted")
MESSAGE_ROLES = ("user", "assistant", "system")
MESSAGE_TYPES = ("text", "clarification", "business_answer", "execution_status", "error")
MESSAGE_STATUSES = ("pending", "processing", "awaiting_clarification", "completed", "failed", "cancelled")
ACTIVE_MESSAGE_STATUSES = ("pending", "processing")
ARTIFACT_TYPES = (
    "business_intent", "sql_generation", "security_validation", "query_execution", "business_answer", "chart_data",
)
PIPELINE_STAGES = (
    "message_received", "understanding_question", "clarification_required", "generating_sql", "validating_sql",
    "executing_query", "generating_answer", "completed", "failed", "cancelled",
)
FAILURE_CATEGORIES = (
    "permission_denied", "intent_rejected", "access_denied", "clarification_unresolved", "clarification_expired",
    "sql_generation_failed", "sql_rejected", "approval_expired", "connector_unavailable", "execution_failed",
    "execution_outcome_unknown", "result_unavailable", "answer_generation_failed", "schema_unavailable",
    "provider_unavailable", "rate_limited", "interrupted", "cancelled", "internal_error",
)
CHAT_EVENT_TYPES = (
    "session_created", "session_renamed", "session_archived", "session_restored", "session_deleted",
    "message_received", "message_completed", "message_failed", "message_cancelled", "clarification_requested",
    "answer_regenerated", "access_denied", "sessions_purged",
)
MAX_TITLE_CHARS = 200
MAX_CONTENT_CHARS = 20_000


def _in(column: str, values: tuple[str, ...]) -> str:
    return f"{column} IN (" + ", ".join(f"'{v}'" for v in values) + ")"


class ChatSession(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    __tablename__ = "chat_sessions"
    __table_args__ = (
        CheckConstraint(_in("status", SESSION_STATUSES), name="status_valid"),
        CheckConstraint(f"char_length(title) BETWEEN 1 AND {MAX_TITLE_CHARS}", name="title_length"),
        CheckConstraint("message_count >= 0", name="message_count_non_negative"),
        CheckConstraint("(status = 'archived') = (archived_at IS NOT NULL) OR status = 'deleted'",
                        name="archived_at_matches_status"),
        CheckConstraint("(status = 'deleted') = (deleted_at IS NOT NULL)", name="deleted_at_matches_status"),
        # The conversation list: one user's sessions by status, most recent activity first.
        Index("ix_chat_sessions_user_status_last_message", "user_id", "status", text("last_message_at DESC")),
        # Retention: sessions by last activity, and deleted sessions awaiting removal.
        Index("ix_chat_sessions_last_message_at", "last_message_at"),
        {"comment": "Conversations: owner, selected schema source, lifecycle. Messages are in chat_messages."},
    )

    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    title: Mapped[str] = mapped_column(String(MAX_TITLE_CHARS))
    # SET NULL: a removed schema leaves the conversation readable but unable to take new questions.
    schema_source_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("schema_sources.id", ondelete="SET NULL"))
    status: Mapped[str] = mapped_column(String(16), default="active", server_default=text("'active'"))
    message_count: Mapped[int] = mapped_column(Integer, default=0, server_default=text("0"))
    last_message_at: Mapped[datetime] = mapped_column(server_default=func.now())
    archived_at: Mapped[datetime | None] = mapped_column(default=None)
    deleted_at: Mapped[datetime | None] = mapped_column(default=None)

    def __repr__(self) -> str:
        return f"ChatSession(id={self.id!s}, status={self.status!r})"


class ChatMessage(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    __tablename__ = "chat_messages"
    __table_args__ = (
        CheckConstraint(_in("role", MESSAGE_ROLES), name="role_valid"),
        CheckConstraint(_in("message_type", MESSAGE_TYPES), name="message_type_valid"),
        CheckConstraint(_in("status", MESSAGE_STATUSES), name="status_valid"),
        CheckConstraint(f"stage IS NULL OR {_in('stage', PIPELINE_STAGES)}", name="stage_valid"),
        CheckConstraint(f"failure_category IS NULL OR {_in('failure_category', FAILURE_CATEGORIES)}",
                        name="failure_category_valid"),
        CheckConstraint(f"char_length(content) <= {MAX_CONTENT_CHARS}", name="content_length"),
        CheckConstraint("sequence_number >= 1", name="sequence_positive"),
        CheckConstraint("jsonb_typeof(details) = 'object'", name="details_is_object"),
        CheckConstraint("client_message_id IS NULL OR client_message_id ~ '^[A-Za-z0-9_-]{8,64}$'",
                        name="client_message_id_format"),
        UniqueConstraint("session_id", "sequence_number", name="uq_chat_messages_session_sequence"),
        # Idempotency: a resent request with the same client id returns the stored messages.
        Index("uq_chat_messages_session_client_id", "session_id", "client_message_id", unique=True,
              postgresql_where=text("client_message_id IS NOT NULL")),
        # At most one pipeline in flight per conversation (concurrent sends get 409).
        Index("uq_chat_messages_one_active_per_session", "session_id", unique=True,
              postgresql_where=text("role = 'assistant' AND status IN ('pending', 'processing')")),
        # The stale-processing sweep.
        Index("ix_chat_messages_active_updated", "updated_at",
              postgresql_where=text("status IN ('pending', 'processing')")),
        # History search across one user's messages (whole words and prefixes, PostgreSQL full text).
        Index("ix_chat_messages_content_fts", text("to_tsvector('simple', content)"), postgresql_using="gin"),
        Index("ix_chat_messages_user_created", "user_id", "created_at"),
        {"comment": "Conversation messages in order. Assistant replies hold display text, never prompts or SQL."},
    )

    session_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("chat_sessions.id", ondelete="CASCADE"))
    # The conversation owner, kept on every message for direct ownership checks and search.
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    role: Mapped[str] = mapped_column(String(16))
    content: Mapped[str] = mapped_column(Text, default="", server_default=text("''"))
    message_type: Mapped[str] = mapped_column(String(20), default="text", server_default=text("'text'"))
    status: Mapped[str] = mapped_column(String(24), default="completed", server_default=text("'completed'"))
    sequence_number: Mapped[int] = mapped_column(Integer)
    # The user message an assistant reply answers (and, for a clarification answer, the question it continues).
    parent_message_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("chat_messages.id", ondelete="SET NULL"))
    client_message_id: Mapped[str | None] = mapped_column(String(64))
    stage: Mapped[str | None] = mapped_column(String(32))
    failure_category: Mapped[str | None] = mapped_column(String(40))
    # One id for every module's records and logs of this turn (the modules' request_id).
    correlation_id: Mapped[uuid.UUID | None] = mapped_column()
    # Display metadata only: clarification state, follow-up classification, interpreted question, actions.
    details: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict, server_default=text("'{}'::jsonb"))
    cancel_requested_at: Mapped[datetime | None] = mapped_column(default=None)
    completed_at: Mapped[datetime | None] = mapped_column(default=None)

    def __repr__(self) -> str:
        return f"ChatMessage(id={self.id!s}, role={self.role!r}, status={self.status!r})"


class ChatMessageArtifact(UUIDPrimaryKeyMixin, Base):
    __tablename__ = "chat_message_artifacts"
    __table_args__ = (
        CheckConstraint(_in("artifact_type", ARTIFACT_TYPES), name="artifact_type_valid"),
        CheckConstraint("jsonb_typeof(metadata) = 'object'", name="metadata_is_object"),
        UniqueConstraint("message_id", "artifact_type", "artifact_reference_id",
                         name="uq_chat_message_artifacts_reference"),
        # Answer regeneration and retention look artifacts up by the referenced record.
        Index("ix_chat_message_artifacts_reference", "artifact_type", "artifact_reference_id"),
        {"comment": "References from assistant messages to pipeline records (ids and display metadata only)."},
    )

    message_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("chat_messages.id", ondelete="CASCADE"))
    artifact_type: Mapped[str] = mapped_column(String(32))
    artifact_reference_id: Mapped[uuid.UUID] = mapped_column()
    metadata_: Mapped[dict[str, Any]] = mapped_column("metadata", JSONB, default=dict,
                                                      server_default=text("'{}'::jsonb"))
    created_at: Mapped[datetime] = mapped_column(server_default=func.now())


class ChatMessageEvent(UUIDPrimaryKeyMixin, Base):
    __tablename__ = "chat_message_events"
    __table_args__ = (
        CheckConstraint(_in("event_type", PIPELINE_STAGES), name="event_type_valid"),
        CheckConstraint("sequence >= 1", name="sequence_positive"),
        CheckConstraint("jsonb_typeof(payload) = 'object'", name="payload_is_object"),
        UniqueConstraint("message_id", "sequence", name="uq_chat_message_events_message_sequence"),
        {"comment": "Ordered status events of an assistant message, replayed by the status stream."},
    )

    message_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("chat_messages.id", ondelete="CASCADE"))
    sequence: Mapped[int] = mapped_column(Integer)
    event_type: Mapped[str] = mapped_column(String(32))
    payload: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict, server_default=text("'{}'::jsonb"))
    created_at: Mapped[datetime] = mapped_column(server_default=func.now())


class ChatEvent(UUIDPrimaryKeyMixin, Base):
    __tablename__ = "chat_events"
    __table_args__ = (
        CheckConstraint(_in("event_type", CHAT_EVENT_TYPES), name="event_type_valid"),
        CheckConstraint(f"failure_category IS NULL OR {_in('failure_category', FAILURE_CATEGORIES)}",
                        name="failure_category_valid"),
        CheckConstraint("jsonb_typeof(details) = 'object'", name="details_is_object"),
        Index("ix_chat_events_created_at", "created_at"),
        Index("ix_chat_events_user_created", "user_id", "created_at"),
        Index("ix_chat_events_session", "session_id"),
        {"comment": "Append-only conversation audit log: ids, stage, duration, outcome. No text, SQL or rows."},
    )

    event_type: Mapped[str] = mapped_column(String(32))
    # Plain ids (no foreign keys): audit rows outlive purged conversations.
    session_id: Mapped[uuid.UUID | None]
    message_id: Mapped[uuid.UUID | None]
    user_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    stage: Mapped[str | None] = mapped_column(String(32))
    status: Mapped[str | None] = mapped_column(String(24))
    failure_category: Mapped[str | None] = mapped_column(String(40))
    duration_ms: Mapped[int | None] = mapped_column(Integer)
    correlation_id: Mapped[uuid.UUID | None]
    # Pipeline ids (intent, generation, validation, approval, execution, answer), counts and flags.
    details: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict, server_default=text("'{}'::jsonb"))
    created_at: Mapped[datetime] = mapped_column(server_default=func.now())

    def __repr__(self) -> str:
        return f"ChatEvent(event_type={self.event_type!r})"
