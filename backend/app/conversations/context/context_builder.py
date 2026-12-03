"""Builds the limited conversation context for one new message.

What is used, and only when still valid:

* the most recent turns of **this** conversation that interpreted a question
  (younger than ``context_max_age_minutes``): the newest ``context_max_turns``
  with the validated Module 09 intent each produced, and up to
  ``EARLIER_QUESTIONS`` older ones as one line each (the rolling summary);
* each intent is loaded from ``business_intents`` only if it belongs to the
  same user, the same schema source and the **current** schema version;
* the names the newest answer ranked, as the user was shown them, so "the
  second one" can be resolved (never figures);
* a pending clarification (the question being clarified, what was asked, and
  the earlier rounds' answers).

When to send it: a message the word patterns call a follow-up always gets it.
Any other message gets it too while the newest turn is recent
(``IMPLICIT_WINDOW``), marked as probably new, so the model can resolve
follow-ups no pattern foresaw; the model reports whether it used it.

What is never used: other users' conversations, earlier result tables, SQL,
approvals, executions, system messages, credentials or prompts. Module 09
further reduces the earlier interpretations to the fields the user may query
now (``conversation_payload``), and every new question then goes through the
complete pipeline: nothing authorized earlier is reused.
"""

import uuid
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any

from pydantic import ValidationError
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.ai.understanding.schemas.conversation import (
    AnswerGist,
    ClarificationExchange,
    ConversationContext,
    PriorTurn,
)
from app.ai.understanding.schemas.intent import BusinessIntent
from app.conversations.context.follow_up import FollowUpDecision, classify_follow_up
from app.conversations.policies.limits import ChatLimits
from app.conversations.repositories.chat_repository import ChatRepository
from app.models.ai_answer import AIAnswerRecord
from app.models.chat import ChatMessage, ChatMessageArtifact
from app.models.sql_generation import BusinessIntentRecord


# Older questions kept as one line each, beyond the ``context_max_turns`` sent with their interpretation.
EARLIER_QUESTIONS = 6
# A message with no follow-up wording still gets the conversation (marked "probably new") within this window.
IMPLICIT_WINDOW = timedelta(minutes=60)


@dataclass(slots=True)
class _Turns:
    detailed: list[PriorTurn] = field(default_factory=list)
    earlier: list[str] = field(default_factory=list)
    intent_ids: list[uuid.UUID] = field(default_factory=list)
    answer_ids: list[uuid.UUID] = field(default_factory=list)
    latest_answer_id: uuid.UUID | None = None
    latest_at: datetime | None = None


@dataclass(slots=True)
class PendingClarification:
    """The open clarification a new user message answers."""

    message: ChatMessage
    original_question: str
    question: str
    round: int
    answered_keys: list[str]
    exchanges: list[ClarificationExchange]
    root_user_message_id: uuid.UUID | None


@dataclass(slots=True)
class BuiltContext:
    follow_up: FollowUpDecision
    context: ConversationContext | None
    previous_answer_ids: list[uuid.UUID] = field(default_factory=list)
    previous_intent_ids: list[uuid.UUID] = field(default_factory=list)
    dropped: list[str] = field(default_factory=list)

    @property
    def implicit(self) -> bool:
        """Context given to a message without follow-up wording: the model decides whether it is one."""
        return self.context is not None and not self.context.likely_follow_up

    def describe(self) -> dict[str, Any]:
        """Safe metadata for the message details and the audit row (ids and reasons only)."""
        return {
            "is_follow_up": self.follow_up.is_follow_up,
            "context_offered": self.context is not None,
            "reasons": list(self.follow_up.reasons),
            "turns_used": len(self.context.turns) if self.context else 0,
            "previous_intent_ids": [str(i) for i in self.previous_intent_ids],
            "previous_answer_ids": [str(i) for i in self.previous_answer_ids],
            "dropped": self.dropped,
        }


class ConversationContextBuilder:
    def __init__(self, session: AsyncSession, limits: ChatLimits) -> None:
        self._session = session
        self._limits = limits
        self._repo = ChatRepository(session)

    async def pending_clarification(self, session_id: uuid.UUID, now: datetime) -> PendingClarification | None:
        """The open clarification, unless it expired (an expired one is closed by the caller)."""
        message = await self._repo.pending_clarification(session_id)
        if message is None:
            return None
        state = (message.details or {}).get("clarification") or {}
        expires_at = state.get("expires_at")
        if expires_at and datetime.fromisoformat(expires_at) <= now:
            return PendingClarification(message, "", "", 0, [], [], None)  # signals "expired" (empty question)
        exchanges = [ClarificationExchange(e["original_question"], e["assistant_question"], e["user_answer"])
                     for e in state.get("exchanges", []) if isinstance(e, dict)]
        root = state.get("root_user_message_id")
        return PendingClarification(
            message=message, original_question=str(state.get("original_question", "")),
            question=str(state.get("question", message.content)), round=int(state.get("round", 1)),
            answered_keys=[str(k) for k in state.get("answered_keys", [])], exchanges=exchanges,
            root_user_message_id=uuid.UUID(root) if root else None,
        )

    async def build(
        self, *, session_id: uuid.UUID, user_id: uuid.UUID, schema_source_id: uuid.UUID, schema_version: int,
        message: str, before_sequence: int, now: datetime,
        clarification: PendingClarification | None = None, user_answer: str | None = None,
    ) -> BuiltContext:
        dropped: list[str] = []
        prior = await self._prior_turns(session_id, user_id, schema_source_id, schema_version, before_sequence, now,
                                        dropped)
        turns = prior.detailed
        exchanges: tuple[ClarificationExchange, ...] = ()
        answered: tuple[str, ...] = ()
        if clarification is not None and user_answer is not None:
            exchanges = (*clarification.exchanges, ClarificationExchange(
                clarification.original_question, clarification.question, user_answer))
            answered = tuple(clarification.answered_keys)
        follow_up = classify_follow_up(message, has_previous_turn=bool(turns))
        if clarification is not None:
            # A clarification answer always continues the clarified question; earlier turns are used only when the
            # clarified question itself was a follow-up.
            use_turns = tuple(turns) if (clarification.message.details or {}).get("follow_up", {}).get(
                "is_follow_up") else ()
            context = ConversationContext(turns=use_turns, clarifications=exchanges,
                                          max_chars=self._limits.context_max_chars, answered_keys=answered,
                                          earlier_questions=tuple(prior.earlier) if use_turns else ())
            return BuiltContext(follow_up, context, prior.answer_ids if use_turns else [],
                                prior.intent_ids if use_turns else [], dropped)
        if not turns:
            return BuiltContext(follow_up, None, [], [], dropped)
        implicit = not follow_up.is_follow_up
        if implicit and (prior.latest_at is None or now - prior.latest_at > IMPLICIT_WINDOW):
            return BuiltContext(follow_up, None, [], [], dropped)
        context = ConversationContext(
            turns=tuple(turns), max_chars=self._limits.context_max_chars, likely_follow_up=not implicit,
            earlier_questions=tuple(prior.earlier), latest_answer=await self._answer_gist(prior.latest_answer_id, user_id),
        )
        return BuiltContext(follow_up, context, prior.answer_ids, prior.intent_ids, dropped)

    async def _answer_gist(self, answer_id: uuid.UUID | None, user_id: uuid.UUID) -> AnswerGist | None:
        """The names the newest answer ranked, if it is this user's and was answered."""
        if answer_id is None:
            return None
        record = await self._session.get(AIAnswerRecord, answer_id)
        if record is None or record.user_id != user_id or record.answer_status != "answered":
            return None
        content = record.answer_content or {}
        labels: list[str] = []
        for ranking in (content.get("rankings") or [])[:1]:
            for item in (ranking.get("top") or [])[:5]:
                label = str(item.get("label") or "").strip()
                if label and label not in labels:
                    labels.append(label[:80])
        return AnswerGist(ranked_labels=tuple(labels)) if labels else None

    async def _prior_turns(
        self, session_id: uuid.UUID, user_id: uuid.UUID, schema_source_id: uuid.UUID, schema_version: int,
        before_sequence: int, now: datetime, dropped: list[str],
    ) -> _Turns:
        result = _Turns()
        if self._limits.context_max_turns <= 0:
            return result
        since = now - timedelta(minutes=self._limits.context_max_age_minutes)
        replies = await self._repo.recent_turns(session_id, before_sequence=before_sequence, since=since,
                                                limit=self._limits.context_max_turns + EARLIER_QUESTIONS)
        if not replies:
            return result
        artifacts = await self._repo.artifacts([r.id for r in replies])
        by_message: dict[uuid.UUID, dict[str, uuid.UUID]] = {}
        for artifact in artifacts:
            by_message.setdefault(artifact.message_id, {})[artifact.artifact_type] = artifact.artifact_reference_id
        intent_ids = [refs["business_intent"] for refs in by_message.values() if "business_intent" in refs]
        records = {
            r.id: r for r in (await self._session.execute(
                select(BusinessIntentRecord).where(BusinessIntentRecord.id.in_(intent_ids),
                                                   BusinessIntentRecord.user_id == user_id)
            )).scalars().all()
        } if intent_ids else {}
        valid: list[tuple[ChatMessage, PriorTurn, uuid.UUID, uuid.UUID | None]] = []
        for reply in replies:  # newest first
            refs = by_message.get(reply.id, {})
            record = records.get(refs.get("business_intent")) if refs.get("business_intent") else None
            if record is None:
                dropped.append("intent_unavailable")
                continue
            if record.schema_source_id != schema_source_id or record.schema_version != schema_version:
                dropped.append("schema_changed")  # the schema changed since: the old interpretation is not reused
                continue
            try:
                intent = BusinessIntent.model_validate(record.intent)
            except ValidationError:
                dropped.append("intent_invalid")
                continue
            question = str((reply.details or {}).get("question_text") or intent.original_question)
            valid.append((reply, PriorTurn(question=question, intent=intent), record.id, refs.get("business_answer")))
        if not valid:
            return result
        detailed, older = valid[:self._limits.context_max_turns], valid[self._limits.context_max_turns:]
        result.latest_at = _aware(detailed[0][0].created_at, now)
        result.latest_answer_id = detailed[0][3]
        for _, turn, intent_id, answer_id in reversed(detailed):  # oldest first
            result.detailed.append(turn)
            result.intent_ids.append(intent_id)
            if answer_id is not None:
                result.answer_ids.append(answer_id)
        # The summary of older turns: what was asked, one line each (the interpretation's standalone wording).
        result.earlier = [t.intent.normalized_question if t.intent else t.question for _, t, _, _ in reversed(older)]
        return result


def _aware(value: datetime, like: datetime) -> datetime:
    """Compares a stored timestamp with ``now`` whether or not either carries a time zone."""
    if (value.tzinfo is None) == (like.tzinfo is None):
        return value
    return value.replace(tzinfo=like.tzinfo) if value.tzinfo is None else value.replace(tzinfo=None)


async def artifact_refs(session: AsyncSession, message_id: uuid.UUID) -> dict[str, uuid.UUID]:
    rows = (await session.execute(
        select(ChatMessageArtifact).where(ChatMessageArtifact.message_id == message_id)
    )).scalars().all()
    return {r.artifact_type: r.artifact_reference_id for r in rows}
