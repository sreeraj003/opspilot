"""Business answers and their audit trail (Module 13).

* ``AIAnswerRecord`` is one verified ``BusinessAnswer`` for one successful
  execution (Module 12), owned by the user who ran the query. It keeps the
  structured answer (``answer_content``), the validation outcome and the
  SHA-256 of the result rows it was generated from (``result_hash``), never
  the rows themselves, the prompt, the model's raw reply or credentials.
  Records are immutable once written (migration 0011): a regeneration is a new
  record pointing at the one it replaces.
* ``AIAnswerEvent`` is the append-only answer audit log: ids, provider, model,
  latency, validation status, counts of validated findings and rejected claims,
  and error categories.
"""

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import CheckConstraint, ForeignKey, Index, Integer, SmallInteger, String, func, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.database.base import Base
from app.models.base_model import UUIDPrimaryKeyMixin

ANSWER_STATUSES = ("answered", "no_data", "insufficient_data")
ANSWER_VALIDATION_STATUSES = ("verified", "corrected", "deterministic")
ANSWER_CONFIDENCE = ("high", "medium", "low")
ANSWER_EVENT_TYPES = ("answer_generated", "answer_regenerated", "answer_rejected", "answer_withheld")
ANSWER_ERROR_CATEGORIES = (
    "execution_not_found",
    "execution_not_succeeded",
    "result_unavailable",
    "result_withheld",
    "integrity_failed",
    "intent_unavailable",
    "regeneration_limit",
    "provider_error",
    "malformed_output",
    "validation_failed",
    "internal_error",
)


def _in(column: str, values: tuple[str, ...]) -> str:
    return f"{column} IN (" + ", ".join(f"'{v}'" for v in values) + ")"


class AIAnswerRecord(UUIDPrimaryKeyMixin, Base):
    __tablename__ = "ai_answer_records"
    __table_args__ = (
        CheckConstraint(_in("answer_status", ANSWER_STATUSES), name="answer_status_valid"),
        CheckConstraint(_in("validation_status", ANSWER_VALIDATION_STATUSES), name="validation_status_valid"),
        CheckConstraint(_in("confidence", ANSWER_CONFIDENCE), name="confidence_valid"),
        CheckConstraint(f"error_category IS NULL OR {_in('error_category', ANSWER_ERROR_CATEGORIES)}",
                        name="error_category_valid"),
        CheckConstraint("jsonb_typeof(answer_content) = 'object'", name="answer_content_is_object"),
        CheckConstraint("jsonb_typeof(validation_issues) = 'array'", name="validation_issues_is_array"),
        CheckConstraint("char_length(result_hash) = 64", name="result_hash_length"),
        CheckConstraint("query_hash IS NULL OR char_length(query_hash) = 64", name="query_hash_length"),
        CheckConstraint("row_count >= 0", name="row_count_non_negative"),
        CheckConstraint("latency_ms >= 0", name="latency_non_negative"),
        CheckConstraint("generation_attempts >= 0", name="attempts_non_negative"),
        CheckConstraint("validated_findings >= 0 AND rejected_claims >= 0 AND corrected_claims >= 0",
                        name="validation_counts_non_negative"),
        Index("ix_ai_answer_records_execution_created", "execution_id", "created_at"),
        Index("ix_ai_answer_records_user_created", "user_id", "created_at"),
        {"comment": "Verified business answers for executions. No result rows, prompts or raw model replies."},
    )

    execution_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("sql_execution_records.id", ondelete="CASCADE"))
    # The originating query (Module 10 generation) and intent, kept for traceability.
    generation_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("sql_generations.id", ondelete="SET NULL"))
    intent_id: Mapped[uuid.UUID | None] = mapped_column()
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    regenerated_from_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("ai_answer_records.id", ondelete="SET NULL"))
    answer_status: Mapped[str] = mapped_column(String(20))
    validation_status: Mapped[str] = mapped_column(String(20))
    confidence: Mapped[str] = mapped_column(String(10))
    # ``BusinessAnswer.model_dump(mode="json")``: validated text and backend-computed values only.
    answer_content: Mapped[dict[str, Any]] = mapped_column(JSONB)
    # SHA-256 of the columns and rows the answer was generated from (the rows themselves are not stored here).
    result_hash: Mapped[str] = mapped_column(String(64))
    # SHA-256 of the executed SQL (the execution's query_hash).
    query_hash: Mapped[str | None] = mapped_column(String(64))
    row_count: Mapped[int] = mapped_column(Integer)
    truncated: Mapped[bool] = mapped_column(default=False, server_default=text("false"))
    provider: Mapped[str | None] = mapped_column(String(64))
    model_name: Mapped[str | None] = mapped_column(String(200))
    prompt_version: Mapped[str] = mapped_column(String(40))
    generation_attempts: Mapped[int] = mapped_column(SmallInteger, default=0)
    latency_ms: Mapped[int] = mapped_column(Integer, default=0)
    validated_findings: Mapped[int] = mapped_column(Integer, default=0)
    rejected_claims: Mapped[int] = mapped_column(Integer, default=0)
    corrected_claims: Mapped[int] = mapped_column(Integer, default=0)
    # [{"code": ..., "location": ..., "action": ...}]: factual validation outcome (codes only, no model text).
    validation_issues: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, default=list,
                                                                   server_default=text("'[]'::jsonb"))
    # Set when the model could not be used and the answer is deterministic (for example provider_error).
    error_category: Mapped[str | None] = mapped_column(String(40))
    request_id: Mapped[str | None] = mapped_column(String(128))
    created_at: Mapped[datetime] = mapped_column(server_default=func.now())

    def __repr__(self) -> str:
        return f"AIAnswerRecord(id={self.id!s}, status={self.answer_status!r})"


class AIAnswerEvent(UUIDPrimaryKeyMixin, Base):
    __tablename__ = "ai_answer_events"
    __table_args__ = (
        CheckConstraint(_in("event_type", ANSWER_EVENT_TYPES), name="event_type_valid"),
        CheckConstraint(f"error_category IS NULL OR {_in('error_category', ANSWER_ERROR_CATEGORIES)}",
                        name="error_category_valid"),
        CheckConstraint("jsonb_typeof(details) = 'object'", name="details_is_object"),
        Index("ix_ai_answer_events_execution", "execution_id"),
        Index("ix_ai_answer_events_user_created", "user_id", "created_at"),
        Index("ix_ai_answer_events_created_at", "created_at"),
        {"comment": "Append-only answer audit log: ids, outcome and validation counts. No prompts, rows or secrets."},
    )

    event_type: Mapped[str] = mapped_column(String(32))
    answer_id: Mapped[uuid.UUID | None]
    execution_id: Mapped[uuid.UUID | None]
    user_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    provider: Mapped[str | None] = mapped_column(String(64))
    model: Mapped[str | None] = mapped_column(String(200))
    latency_ms: Mapped[int | None] = mapped_column(Integer)
    validation_status: Mapped[str | None] = mapped_column(String(20))
    validated_findings: Mapped[int | None] = mapped_column(Integer)
    rejected_claims: Mapped[int | None] = mapped_column(Integer)
    error_category: Mapped[str | None] = mapped_column(String(40))
    request_id: Mapped[str | None] = mapped_column(String(128))
    details: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict, server_default=text("'{}'::jsonb"))
    created_at: Mapped[datetime] = mapped_column(server_default=func.now())

    def __repr__(self) -> str:
        return f"AIAnswerEvent(event_type={self.event_type!r})"
