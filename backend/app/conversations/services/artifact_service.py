"""Resolves a message's artifact references into safe, permission-checked views.

Nothing is copied into the conversation: each reference is read through the
module that owns it, with the viewer's **current** permissions, every time.

==================  =================================  =============================================
Artifact            Read through                       Shown
==================  =================================  =============================================
business_intent     ``business_intents`` (owner only)  the interpreted question, measure and grouping
                                                       names, period label, assumptions
sql_generation      Module 10 ``get``                  status, dialect; SQL only with SQL view
security_validation Module 11 ``get_validation``       status, approved, user-facing summary and
                                                       messages; never internal reasons or rules
query_execution     Module 12 ``metadata``             status, rows, truncation, timing, reference;
                                                       rows are read through Module 12's own endpoint
business_answer     Module 13 ``get``                  delivered or withheld (the answer itself is
                                                       read through Module 13's own endpoint)
chart_data          Module 12 delivery decision        recommended chart types (drawn by Module 15)
==================  =================================  =============================================

Each needs the system permission of the module's own pages (``ai.question.understand``,
``ai.sql.generate``, ``ai.sql.validate``, ``ai.sql.execute``, ``ai.answer.generate``,
``ai.visualization.use``); without it the artifact is listed as not permitted.
"""

import uuid
from collections.abc import Sequence
from typing import Any

from pydantic import ValidationError
from sqlalchemy.ext.asyncio import AsyncSession

from app.ai.understanding.schemas.intent import BusinessIntent
from app.conversations.orchestrators.services import PipelineServices
from app.conversations.policies.plain_reasons import APPROVED_SUMMARY, plain_reason
from app.conversations.repositories.chat_repository import ChatRepository
from app.conversations.schemas.api import ArtifactList, ArtifactView
from app.core.authorization import Permission
from app.core.exceptions import AppError
from app.models.chat import ChatMessageArtifact
from app.models.sql_generation import BusinessIntentRecord
from app.models.user import User

ARTIFACT_PERMISSIONS: dict[str, Permission] = {
    "business_intent": Permission.AI_QUESTION_UNDERSTAND,
    "sql_generation": Permission.AI_SQL_GENERATE,
    "security_validation": Permission.AI_SQL_VALIDATE,
    "query_execution": Permission.AI_SQL_EXECUTE,
    "business_answer": Permission.AI_ANSWER_GENERATE,
    "chart_data": Permission.AI_VISUALIZATION_USE,
}


class ArtifactResolver:
    def __init__(self, session: AsyncSession, services: PipelineServices) -> None:
        self._session = session
        self._services = services

    async def list_artifacts(self, user: User, message_id: uuid.UUID) -> ArtifactList:
        rows = await ChatRepository(self._session).artifacts([message_id])
        held = await self._services.policy.permissions_for(user)
        return ArtifactList(message_id=message_id, items=[await self._resolve(user, held, r) for r in rows])

    async def _resolve(self, user: User, held: frozenset[Permission], row: ChatMessageArtifact) -> ArtifactView:
        base: dict[str, Any] = {"id": row.id, "artifact_type": row.artifact_type,
                                "reference_id": row.artifact_reference_id, "created_at": row.created_at}
        needed = ARTIFACT_PERMISSIONS[row.artifact_type]
        if needed not in held or Permission.AI_CHAT_USE not in held:
            return ArtifactView(**base, available=False, unavailable_reason="not_permitted")
        try:
            view = await getattr(self, f"_{row.artifact_type}")(user, row)
        except AppError:
            return ArtifactView(**base, available=False, unavailable_reason="not_found")
        if isinstance(view, str):
            return ArtifactView(**base, available=False, unavailable_reason=view)  # type: ignore[arg-type]
        return ArtifactView(**base, available=True, view=view)

    async def _business_intent(self, user: User, row: ChatMessageArtifact) -> dict[str, Any] | str:
        record = await self._session.get(BusinessIntentRecord, row.artifact_reference_id)
        if record is None or record.user_id != user.id:
            return "not_found"
        try:
            intent = BusinessIntent.model_validate(record.intent)
        except ValidationError:
            return "not_found"
        # Names the user's question used, not schema identifiers: nothing about restricted columns is revealed.
        return {
            "status": record.status,
            "original_question": intent.original_question,
            "normalized_question": intent.normalized_question,
            "intent_type": intent.intent_type.value,
            "metrics": [m.name for m in intent.requested_metrics],
            "dimensions": [d.name for d in intent.requested_dimensions],
            "time_range": intent.time.time_range.label if intent.time.time_range else None,
            "comparison_period": intent.time.comparison_period.label if intent.time.comparison_period else None,
            "limit": intent.aggregation.limit,
            "assumptions": list(intent.assumptions)[:10],
            "confidence": intent.confidence,
        }

    async def _sql_generation(self, user: User, row: ChatMessageArtifact) -> dict[str, Any] | str:
        view = await self._services.generation.get(user, row.artifact_reference_id)
        return {
            "status": view.status.value,
            "dialect": view.dialect_name,
            # Only when the data permissions allow viewing SQL (re-checked by Module 10 on this read).
            "sql": view.sql if view.sql_visible else None,
            "sql_visible": view.sql_visible,
            "explanation": view.explanation,
            "assumptions": list(view.assumptions)[:10],
            # Generated SQL is a candidate: only Module 11's approved SQL is ever executed.
            "is_executable": False,
        }

    async def _security_validation(self, user: User, row: ChatMessageArtifact) -> dict[str, Any] | str:
        view = await self._services.validation.get_validation(user, row.artifact_reference_id, auditor=False)
        # Plain words for the person asking; the guard's technical messages stay on the admin pages.
        return {
            "status": view.status.value,
            "approved": view.approved,
            "summary": APPROVED_SUMMARY if view.approved else plain_reason(view.rejection_category),
            "messages": [],
            "warnings": list(view.warnings)[:10],
            "row_restrictions_applied": bool(view.applied_row_restrictions),
            "validated_at": view.validated_at.isoformat(),
        }

    async def _query_execution(self, user: User, row: ChatMessageArtifact) -> dict[str, Any] | str:
        view = await self._services.executions.metadata(user, row.artifact_reference_id)
        return {
            "status": view.status.value,
            "row_count": view.row_count,
            "truncated": view.truncated,
            "duration_ms": view.duration_ms,
            "result_available": view.result_available,
            "result_expires_at": view.result_expires_at.isoformat() if view.result_expires_at else None,
            "correlation_id": str(view.correlation_id) if view.correlation_id else None,
        }

    async def _business_answer(self, user: User, row: ChatMessageArtifact) -> dict[str, Any] | str:
        view = await self._services.answers.get(user, row.artifact_reference_id)
        if view.delivery != "delivered":
            return "withheld"
        return {"answer_id": str(view.answer_id), "execution_id": str(view.execution_id), "delivery": view.delivery,
                "regenerations_left": view.regenerations_left}

    async def _chart_data(self, user: User, row: ChatMessageArtifact) -> dict[str, Any] | str:
        decision = await self._services.executions.authorize_access(user, row.artifact_reference_id)
        if not decision.allowed:
            return "withheld"
        metadata = row.metadata_ or {}
        return {"execution_id": str(row.artifact_reference_id), "status": metadata.get("status"),
                "chart_types": [str(c) for c in metadata.get("chart_types", [])][:10]}


def artifact_types(rows: Sequence[ChatMessageArtifact]) -> list[str]:
    return [r.artifact_type for r in rows]
