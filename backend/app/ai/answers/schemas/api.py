"""API contracts for answer generation (Module 13).

The only input is an execution id. The request model forbids every other
field, so result rows, values or SQL sent by a client are rejected, not
ignored: the backend always loads the actual result itself.
"""

import uuid
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict

from app.ai.answers.schemas.answer import AnswerStatus, BusinessAnswer, Confidence, ValidationStatus


class GenerateAnswerRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    execution_id: uuid.UUID


class AnswerSource(BaseModel):
    execution_id: uuid.UUID
    generation_id: uuid.UUID | None = None
    query_hash: str | None = None
    # True when the user's current data permissions allow viewing the executed SQL (shown via the execution API).
    sql_visible: bool = False


class AnswerView(BaseModel):
    answer_id: uuid.UUID
    execution_id: uuid.UUID
    created_at: datetime
    # "withheld": the user's data permissions or the query's context changed; the answer is not shown.
    delivery: Literal["delivered", "withheld"]
    delivery_message: str | None = None
    answer: BusinessAnswer | None = None
    source: AnswerSource
    regenerated_from_id: uuid.UUID | None = None
    regenerations_left: int = 0


class AnswerSummary(BaseModel):
    """One answer in an execution's history (no answer text or values)."""

    answer_id: uuid.UUID
    execution_id: uuid.UUID
    created_at: datetime
    answer_status: AnswerStatus
    validation_status: ValidationStatus
    confidence: Confidence
    provider: str | None = None
    model: str | None = None
    regenerated_from_id: uuid.UUID | None = None


class AnswerList(BaseModel):
    execution_id: uuid.UUID
    items: list[AnswerSummary]
    regenerations_left: int = 0
