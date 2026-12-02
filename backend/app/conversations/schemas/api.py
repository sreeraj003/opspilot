"""Request and response contracts for ``/api/v1/chat``.

Requests are strict (unknown fields are refused) and take only text, ids and
filters: never SQL, rows, intents or approvals. Responses carry display data;
artifacts are references that the server resolves with the viewer's current
permissions on every read.
"""

import uuid
from datetime import datetime
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, field_validator

from app.models.chat import MAX_TITLE_CHARS

SessionStatus = Literal["active", "archived", "deleted"]
MessageRole = Literal["user", "assistant", "system"]
MessageType = Literal["text", "clarification", "business_answer", "execution_status", "error"]
MessageStatus = Literal["pending", "processing", "awaiting_clarification", "completed", "failed", "cancelled"]
ArtifactType = Literal["business_intent", "sql_generation", "security_validation", "query_execution",
                       "business_answer", "chart_data"]

_CONTROL = {chr(c) for c in range(32)} - {"\n", "\t"} | {"\x7f"}
ClientMessageId = Annotated[str, StringConstraints(pattern=r"^[A-Za-z0-9_-]{8,64}$")]
Title = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=MAX_TITLE_CHARS)]


def _clean_title(value: str) -> str:
    if any(ch in _CONTROL or ch == "\n" for ch in value):
        raise ValueError("The title must be one line of text.")
    return value


class CreateSessionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)

    title: Title | None = None
    schema_source_id: uuid.UUID

    @field_validator("title")
    @classmethod
    def _title(cls, value: str | None) -> str | None:
        return None if value is None else _clean_title(value)


class UpdateSessionRequest(BaseModel):
    """Rename, archive (``status: archived``) or restore (``status: active``)."""

    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)

    title: Title | None = None
    status: Literal["active", "archived"] | None = None

    @field_validator("title")
    @classmethod
    def _title(cls, value: str | None) -> str | None:
        return None if value is None else _clean_title(value)


class SendMessageRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)

    # Length is checked against the effective limit by the service (CHAT_MAX_MESSAGE_CHARS).
    message: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=4000)]
    # Idempotency: resending with the same id returns the stored messages instead of asking twice.
    client_message_id: ClientMessageId | None = None
    # None: answer a pending clarification if there is one. False: treat the message as a new question.
    reply_to_clarification: bool | None = None


class SessionView(BaseModel):
    id: uuid.UUID
    title: str
    schema_source_id: uuid.UUID | None
    schema_name: str | None = None
    status: SessionStatus
    message_count: int
    created_at: datetime
    updated_at: datetime
    last_message_at: datetime
    archived_at: datetime | None = None
    # A reply is being prepared (one question at a time per conversation).
    processing: bool = False
    # The latest assistant message asks a clarification question.
    awaiting_clarification: bool = False


class SessionPage(BaseModel):
    items: list[SessionView]
    total: int
    offset: int
    limit: int


class ClarificationView(BaseModel):
    question: str
    round: int
    original_question: str
    expires_at: datetime | None = None
    # Choices only when the backend provides valid ones (never invented by the interface).
    options: list[str] = []


class MessageActions(BaseModel):
    """What the user may do next with this message (the server re-checks every action)."""

    can_cancel: bool = False
    can_retry: bool = False
    can_regenerate_answer: bool = False


class MessageView(BaseModel):
    id: uuid.UUID
    session_id: uuid.UUID
    role: MessageRole
    content: str
    message_type: MessageType
    status: MessageStatus
    sequence_number: int
    parent_message_id: uuid.UUID | None = None
    stage: str | None = None
    failure_category: str | None = None
    correlation_id: uuid.UUID | None = None
    created_at: datetime
    updated_at: datetime
    completed_at: datetime | None = None
    clarification: ClarificationView | None = None
    # The question as the assistant understood it (the user's own words, restated).
    interpreted_question: str | None = None
    follow_up: bool = False
    # Pipeline references for the interface (resolved, permission-checked views: GET .../artifacts).
    execution_id: uuid.UUID | None = None
    answer_id: uuid.UUID | None = None
    # The answer text is withheld when the viewer's data permissions no longer allow its result.
    withheld: bool = False
    actions: MessageActions = Field(default_factory=MessageActions)


class MessagePage(BaseModel):
    items: list[MessageView]
    has_more: bool


class SendMessageResponse(BaseModel):
    user_message: MessageView
    assistant_message: MessageView
    # True when this request repeated an earlier one (same client_message_id): nothing new was started.
    replayed: bool = False


class ArtifactView(BaseModel):
    id: uuid.UUID
    artifact_type: ArtifactType
    reference_id: uuid.UUID
    created_at: datetime
    # False when the record is gone, expired, or the viewer may no longer see it.
    available: bool
    unavailable_reason: Literal["not_found", "not_permitted", "withheld", "expired"] | None = None
    # A safe, permission-checked view of the record (never internal security reasons or hidden columns).
    view: dict[str, Any] | None = None


class ArtifactList(BaseModel):
    message_id: uuid.UUID
    items: list[ArtifactView]


class StreamEvent(BaseModel):
    id: str
    message_id: uuid.UUID
    sequence: int
    event_type: str
    created_at: datetime
    payload: dict[str, Any] = {}


class SearchHit(BaseModel):
    session_id: uuid.UUID
    session_title: str
    session_status: SessionStatus
    message_id: uuid.UUID
    role: MessageRole
    message_type: MessageType
    status: MessageStatus
    snippet: str
    created_at: datetime


class SearchPage(BaseModel):
    items: list[SearchHit]
    total: int
    offset: int
    limit: int


class ChatOptions(BaseModel):
    max_message_chars: int
    clarification_ttl_minutes: int
    sources: list[dict[str, Any]]
