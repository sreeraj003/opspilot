"""``ConversationOrchestrator``: one conversational turn through the existing pipeline.

For each user message it coordinates, in order and without skipping any step:

1. the conversation session and the user (live, owner of the session);
2. the user's **current** system permissions for every step it will run;
3. the selected schema source (active, current version);
4. a pending clarification (answered, expired or set aside);
5. the limited conversation context (follow-up detection, valid earlier turns);
6. Module 09 question understanding (a new ``BusinessIntent`` for every turn);
7. Module 10 SQL generation from that intent (untrusted candidate SQL);
8. Module 11 security validation (a **new** single-use approval, or a stop);
9. Module 12 execution of that approval (never re-run when the outcome is unknown);
10. Module 13 answer generation from the delivered result;
11. Module 15 chart recommendation (optional, deterministic);
12. the final assistant message, its status and its artifact references.

Any stage that does not succeed ends the turn with a controlled, user-facing
message; nothing after it runs. Approvals, executions and authorizations of
earlier turns are never reused: there is no code path that takes one from the
conversation. Route handlers never call the modules directly.

Transactions: each module commits its own records (as on its own pages); the
message's status and events are committed as each stage starts, so a stream or
a poll always sees the current stage, and a crash leaves an accurate record for
the stale-message sweep instead of a message stuck in ``processing``.
"""

import logging
import time
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import inspect as sa_inspect
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession

from app.ai.exceptions.errors import ProviderError, ProviderErrorCategory
from app.ai.query_execution.policies.failures import ExecutionErrorCategory, ExecutionStatus
from app.ai.sql_generation.schemas.result import FailureCategory, GenerationStatus
from app.ai.sql_security.schemas.result import ValidationStatus
from app.ai.understanding.schemas.api import UnderstandRequest
from app.ai.understanding.schemas.intent import CLARIFICATION_KEY_PATTERN, MAX_QUESTION_CHARS, BusinessIntent
from app.conversations.context.context_builder import BuiltContext, ConversationContextBuilder, PendingClarification
from app.conversations.context.follow_up import FollowUpDecision
from app.conversations.orchestrators.services import PipelineServices
from app.conversations.policies.limits import ChatLimits
from app.conversations.policies.plain_reasons import plain_reason
from app.conversations.policies.pipeline import (
    CANCELLABLE_STAGES,
    RETRYABLE_FAILURES,
    STAGE_ACTIVITY,
    STAGE_PERMISSIONS,
    Failure,
    Stage,
    safe_message,
)
from app.conversations.repositories.chat_repository import ChatRepository
from app.conversations.services.events import ChatNotifier, EventRecorder
from app.core.authorization import Permission
from app.core.exceptions import AppError, NotFoundError, TooManyRequestsError
from app.core.logging import reset_request_id, set_request_id
from app.database.transaction import transaction
from app.models.chat import ChatMessage, ChatSession
from app.models.schema_registry import SchemaSource
from app.models.user import User

logger = logging.getLogger("app.conversations")

RATE_WINDOW_SECONDS = 60
_CLARIFICATION_KEY = __import__("re").compile(CLARIFICATION_KEY_PATTERN)


class _Stop(Exception):
    """Ends the turn with a controlled outcome (never an unhandled error)."""

    def __init__(self, failure: Failure, message: str | None = None, *, activity: str | None = None,
                 regenerate_answer: bool = False) -> None:
        self.failure = failure
        self.message = message or safe_message(failure, activity=activity)
        self.regenerate_answer = regenerate_answer
        super().__init__(failure.value)


_PROVIDER_MESSAGES: dict[ProviderErrorCategory, str] = {
    ProviderErrorCategory.MALFORMED_RESPONSE: "I had trouble putting that answer together. Please try again; if it "
                                              "keeps happening, ask your administrator to check the AI settings.",
    ProviderErrorCategory.INVALID_REQUEST: "The AI service turned this request down. Ask your administrator to check "
                                           "the AI settings.",
    ProviderErrorCategory.CONFIGURATION: "The AI service isn't set up correctly yet. Ask your administrator to "
                                         "check the AI settings.",
    ProviderErrorCategory.AUTHENTICATION: "The AI service couldn't sign in. Ask your administrator to check the AI "
                                          "settings.",
    ProviderErrorCategory.RATE_LIMITED: "The AI service is busy right now. Wait a minute and try again.",
}


def _provider_stop(exc: ProviderError) -> "_Stop":
    """A provider failure, with a message that says what kind (not every failure is an outage)."""
    return _Stop(Failure.PROVIDER_UNAVAILABLE, _PROVIDER_MESSAGES.get(exc.category))


class _Reply(Exception):
    """Ends the turn with a plain reply to a message that is not a data question (nothing is queried)."""

    def __init__(self, text: str) -> None:
        self.text = text
        super().__init__("reply")


class _Clarify(Exception):
    """Ends the turn with a clarification question."""

    def __init__(self, question: str, key: str | None) -> None:
        self.question = question
        self.key = key
        super().__init__("clarification")


@dataclass
class _Turn:
    message: ChatMessage
    user_message: ChatMessage
    chat: ChatSession
    user: User
    started: float
    # Plain ids: after a rollback the loaded rows are expired and are read again from these.
    message_id: uuid.UUID = field(default_factory=uuid.uuid4)
    chat_id: uuid.UUID = field(default_factory=uuid.uuid4)
    user_id: uuid.UUID = field(default_factory=uuid.uuid4)
    user_message_id: uuid.UUID = field(default_factory=uuid.uuid4)
    held: frozenset[Permission] = frozenset()
    question: str = ""
    original_question: str = ""
    schema_version: int = 0
    pending: PendingClarification | None = None
    context: BuiltContext | None = None
    intent: BusinessIntent | None = None
    ids: dict[str, str] = field(default_factory=dict)
    details: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class TurnOutcome:
    message_id: uuid.UUID
    status: str
    message_type: str
    failure_category: str | None


class ConversationOrchestrator:
    def __init__(
        self,
        session: AsyncSession,
        services: PipelineServices,
        *,
        limits: ChatLimits,
        notifier: ChatNotifier | None = None,
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        self._session = session
        self._services = services
        self._limits = limits
        self._repo = ChatRepository(session)
        self._events = EventRecorder(session, notifier)
        self._context = ConversationContextBuilder(session, limits)
        self._clock = clock or (lambda: datetime.now(UTC))

    # =========================================================================================
    # entry points
    # =========================================================================================

    async def process_message(self, session_id: uuid.UUID, user_id: uuid.UUID, message: str) -> Any:
        """Persist ``message`` in the user's session and answer it in this call (tests and synchronous callers).

        The HTTP API persists the message the same way and runs ``run_turn`` in the background instead.
        """
        from app.conversations.schemas.api import SendMessageRequest
        from app.conversations.services.message_service import ChatMessageService

        user = await self._session.get(User, user_id)
        if user is None:
            raise NotFoundError()
        service = ChatMessageService(self._session, limits=self._limits, clock=self._clock)
        sent = await service.submit(user, session_id, SendMessageRequest(message=message))
        if not sent.replayed:
            await self.run_turn(sent.assistant_message.id)
        return await service.reload(user, sent)

    async def run_turn(self, assistant_message_id: uuid.UUID) -> TurnOutcome | None:
        """Answer one persisted assistant message that is still ``pending``. Never raises for a pipeline outcome."""
        message = await self._repo.get_message(assistant_message_id)
        if message is None or message.role != "assistant" or message.status != "pending":
            return None  # already handled (a duplicate submit, a restart) or gone
        token = set_request_id(str(message.correlation_id or message.id))
        try:
            return await self._run(message)
        finally:
            reset_request_id(token)

    async def regenerate_answer(self, assistant_message_id: uuid.UUID) -> TurnOutcome | None:
        """Write the answer again from the stored execution result. The query is never executed again."""
        message = await self._repo.get_message(assistant_message_id)
        if message is None or message.status != "pending" or not (message.details or {}).get("regenerating_answer"):
            return None
        token = set_request_id(str(message.correlation_id or message.id))
        try:
            turn = await self._load_turn(message)
            if turn is None:
                return None
            execution_id = uuid.UUID(str(message.details["execution_id"]))
            await self._mark_processing(turn)
            try:
                await self._require(turn, Stage.GENERATING_ANSWER)
                await self._events.emit(turn.message, Stage.GENERATING_ANSWER.value)
                await self._answer(turn, execution_id, regeneration=True)
            except _Stop as stop:
                return await self._fail(turn, stop)
            except Exception as exc:  # noqa: BLE001 - recorded as a controlled failure, never re-executed
                return await self._crash(turn, exc)
            return await self._complete_answer(turn)
        finally:
            reset_request_id(token)

    # =========================================================================================
    # the turn
    # =========================================================================================

    async def _load_turn(self, message: ChatMessage) -> _Turn | None:
        chat = await self._repo.get_session(message.session_id)
        user_message = await self._repo.get_message(message.parent_message_id) if message.parent_message_id else None
        user = await self._session.get(User, chat.user_id) if chat is not None else None
        if chat is None or user_message is None or user is None:
            return None
        return _Turn(message=message, user_message=user_message, chat=chat, user=user, started=time.perf_counter(),
                     details=dict(message.details or {}), message_id=message.id, chat_id=chat.id, user_id=user.id,
                     user_message_id=user_message.id)

    async def _mark_processing(self, turn: _Turn) -> None:
        async with transaction(self._session):
            turn.message.status = "processing"
        await self._events.emit(turn.message, Stage.MESSAGE_RECEIVED.value, {"status": "processing"})

    async def _run(self, message: ChatMessage) -> TurnOutcome | None:
        turn = await self._load_turn(message)
        if turn is None:
            return None
        await self._mark_processing(turn)
        try:
            await self._pipeline(turn)
        except _Clarify as clarify:
            return await self._ask(turn, clarify)
        except _Reply as reply:
            return await self._finish(turn, status="completed", message_type="text", content=reply.text,
                                      stage=Stage.COMPLETED, failure=None, audit_event="message_completed",
                                      event_payload={"general_message": True})
        except _Stop as stop:
            return await self._fail(turn, stop)
        except Exception as exc:  # noqa: BLE001 - every outcome is recorded; nothing is retried automatically
            return await self._crash(turn, exc)
        return await self._complete_answer(turn)

    async def _pipeline(self, turn: _Turn) -> None:
        # 1-2. the user and their current permissions (nothing from an earlier turn is trusted)
        if not turn.user.is_active or turn.user.deleted_at is not None:
            raise _Stop(Failure.PERMISSION_DENIED, activity="use conversations")
        turn.held = await self._services.policy.permissions_for(turn.user)
        if Permission.AI_CHAT_USE not in turn.held:
            raise _Stop(Failure.PERMISSION_DENIED, activity="use conversations")

        # 3. the selected schema source
        source = await self._session.get(SchemaSource, turn.chat.schema_source_id) if turn.chat.schema_source_id else None
        if source is None or not source.is_active or getattr(source, "deleted_at", None) is not None:
            raise _Stop(Failure.SCHEMA_UNAVAILABLE)
        turn.schema_version = source.schema_version

        # 4. a pending clarification, then 5. the context
        await self._resolve_clarification(turn)
        turn.context = await self._context.build(
            session_id=turn.chat.id, user_id=turn.user.id, schema_source_id=source.id,
            schema_version=source.schema_version, message=turn.user_message.content,
            before_sequence=turn.message.sequence_number, now=self._clock(),
            clarification=turn.pending, user_answer=turn.user_message.content if turn.pending else None,
        )
        turn.details["follow_up"] = turn.context.describe()
        turn.details["question_text"] = turn.question

        # 6. understanding (Module 09)
        intent = await self._understand(turn, source.id)
        turn.intent = intent
        turn.details["interpreted_question"] = intent.normalized_question
        worked_out = _worked_out(intent)
        if worked_out:
            turn.details["worked_out"] = worked_out

        # 7. SQL generation (Module 10)
        generation_id = await self._generate(turn, intent, source.id)

        # 8. security validation (Module 11): a new approval for this query only
        approval_id = await self._validate(turn, generation_id)

        # 9. execution (Module 12)
        execution_id = await self._execute(turn, approval_id)
        turn.details["execution_id"] = str(execution_id)

        # 10. the answer (Module 13), unless the user may only see results
        if Permission.AI_ANSWER_GENERATE not in turn.held:
            turn.details["answer_not_permitted"] = True
            return
        await self._require(turn, Stage.GENERATING_ANSWER)
        await self._events.emit(turn.message, Stage.GENERATING_ANSWER.value)
        await self._answer(turn, execution_id)

    # --- 4. clarification ----------------------------------------------------------------------------

    async def _resolve_clarification(self, turn: _Turn) -> None:
        reply_flag = (turn.user_message.details or {}).get("reply_to_clarification")
        pending = await self._context.pending_clarification(turn.chat.id, self._clock())
        turn.question = turn.user_message.content
        turn.original_question = turn.user_message.content
        if pending is None:
            return
        if not pending.question:  # expired: close it, and treat this message as a new question
            await self._close_clarification(pending.message, "cancelled", Failure.CLARIFICATION_EXPIRED, turn)
            turn.details["clarification_expired"] = True
            return
        if reply_flag is False:  # the user chose to ask something else
            await self._close_clarification(pending.message, "cancelled", None, turn)
            turn.details["clarification_dismissed"] = True
            return
        answers = [e.user_answer for e in pending.exchanges] + [turn.user_message.content]
        combined = pending.original_question.rstrip(" ?.!") + " — " + " — ".join(answers)
        if len(combined) > MAX_QUESTION_CHARS:
            await self._close_clarification(pending.message, "completed", None, turn)
            raise _Stop(Failure.INTENT_REJECTED, "That conversation got a bit long for me to follow. Could you ask "
                                                 "the whole question again in one message?")
        await self._close_clarification(pending.message, "completed", None, turn)
        turn.pending = pending
        turn.question = combined
        turn.original_question = pending.original_question
        turn.details["clarification_of"] = str(pending.message.id)
        turn.details["clarification_round"] = pending.round

    async def _close_clarification(self, message: ChatMessage, status: str, failure: Failure | None,
                                   turn: _Turn) -> None:
        async with transaction(self._session):
            details = dict(message.details or {})
            state = dict(details.get("clarification") or {})
            state["resolved_by"] = str(turn.user_message.id)
            details["clarification"] = state
            message.details = details
            message.status = status
            message.failure_category = failure.value if failure else None
            message.completed_at = self._clock()

    # --- 6. understanding ------------------------------------------------------------------------------

    async def _understand(self, turn: _Turn, schema_source_id: uuid.UUID) -> BusinessIntent:
        await self._require(turn, Stage.UNDERSTANDING)
        self._rate_limit(turn, "ai-understand", "ai_understand_rate_limit_per_user")
        await self._events.emit(turn.message, Stage.UNDERSTANDING.value,
                                {"follow_up": bool(turn.context and turn.context.follow_up.is_follow_up)})
        answered = [k for k in (turn.pending.answered_keys if turn.pending else []) if _CLARIFICATION_KEY.match(k)][:10]
        request = UnderstandRequest(question=turn.question, schema_source_id=schema_source_id,
                                    answered_clarifications=answered)
        conversation = turn.context.context if turn.context else None
        try:
            if getattr(self._services.settings, "chat_direct_questions", False):
                response = await self._services.understanding.direct(turn.user, request, conversation=conversation)
            else:
                response = await self._services.understanding.understand(turn.user, request, conversation=conversation)
        except ProviderError as exc:
            raise _provider_stop(exc) from exc
        except NotFoundError as exc:
            raise _Stop(Failure.SCHEMA_UNAVAILABLE) from exc
        except AppError as exc:  # invalid question (SQL text, empty), schema inactive
            failure = Failure.SCHEMA_UNAVAILABLE if exc.code == "SCHEMA_NOT_AVAILABLE" else Failure.INTENT_REJECTED
            raise _Stop(failure, exc.message if failure == Failure.INTENT_REJECTED else None) from exc
        turn.ids["intent_id"] = str(response.intent_id)
        if turn.context is not None and turn.context.implicit and response.used_conversation:
            # No follow-up wording, but the model resolved the message with the conversation ("why is Kerala so low?").
            turn.context.follow_up = FollowUpDecision(True, (*turn.context.follow_up.reasons, "model_used_conversation"))
            turn.details["follow_up"] = turn.context.describe()
        if response.intent is not None:
            await self._artifact(turn, "business_intent", response.intent_id,
                                 {"status": response.status, "intent_type": response.intent.intent_type.value})
        if response.status == "conversation" and response.reply:
            raise _Reply(response.reply)
        if response.status == "access_denied":
            raise _Stop(Failure.ACCESS_DENIED, response.explanation)
        if response.status == "rejected" or response.intent is None:
            raise _Stop(Failure.INTENT_REJECTED, response.explanation)
        if response.status == "needs_clarification":
            question = response.clarification.clarification_question
            if not question:
                raise _Stop(Failure.CLARIFICATION_UNRESOLVED)
            raise _Clarify(question, response.clarification.key)
        return response.intent

    # --- 7. generation ---------------------------------------------------------------------------------

    async def _generate(self, turn: _Turn, intent: BusinessIntent, schema_source_id: uuid.UUID) -> uuid.UUID:
        await self._require(turn, Stage.GENERATING_SQL)
        self._rate_limit(turn, "ai-sql", "ai_sql_rate_limit_per_user")
        await self._events.emit(turn.message, Stage.GENERATING_SQL.value)
        try:
            result = await self._services.generation.generate_sql(intent, turn.user.id, schema_source_id)
        except ProviderError as exc:
            raise _provider_stop(exc) from exc
        except AppError as exc:
            raise _Stop(Failure.SQL_GENERATION_FAILED) from exc
        turn.ids["generation_id"] = str(result.generation_id)
        await self._artifact(turn, "sql_generation", result.generation_id,
                             {"status": result.status.value, "sql_visible": result.sql_visible})
        if result.status == GenerationStatus.CLARIFICATION_REQUIRED and result.clarification_question:
            raise _Clarify(result.clarification_question, None)
        if result.status != GenerationStatus.GENERATED:
            if result.failure_category == FailureCategory.PERMISSION_DENIED:
                raise _Stop(Failure.ACCESS_DENIED)
            if result.failure_category == FailureCategory.PROVIDER_ERROR:
                raise _Stop(Failure.PROVIDER_UNAVAILABLE)
            raise _Stop(Failure.SQL_GENERATION_FAILED)
        return result.generation_id

    # --- 8. validation ---------------------------------------------------------------------------------

    async def _validate(self, turn: _Turn, generation_id: uuid.UUID) -> uuid.UUID:
        await self._require(turn, Stage.VALIDATING_SQL)
        self._rate_limit(turn, "ai-sql-validate", "ai_sql_validation_rate_limit_per_user")
        await self._events.emit(turn.message, Stage.VALIDATING_SQL.value)
        view = await self._services.validation.validate(turn.user, generation_id)
        turn.ids["validation_id"] = str(view.validation_id)
        await self._artifact(turn, "security_validation", view.validation_id,
                             {"status": view.status.value, "approved": view.approved})
        approval = view.approval
        if view.approved and approval is not None and approval.is_usable:
            turn.ids["approval_id"] = str(approval.approval_id)
            return approval.approval_id
        if view.status == ValidationStatus.APPROVAL_EXPIRED or (view.approved and approval is not None):
            raise _Stop(Failure.APPROVAL_EXPIRED)
        category = view.rejection_category or ""
        if category == "connector_unavailable":
            raise _Stop(Failure.CONNECTOR_UNAVAILABLE)
        if category in ("schema_unavailable", "schema_changed"):
            raise _Stop(Failure.SCHEMA_UNAVAILABLE)
        # A plain-language reason by category; it never names internal rules, tables or columns.
        raise _Stop(Failure.SQL_REJECTED, plain_reason(category))

    async def _enter_execution(self, turn: _Turn) -> None:
        """The last point a cancellation is honoured: after this the company API may be called.

        The message row is locked while the cancel flag is checked and the stage moves to ``executing_query``;
        the cancel endpoint takes the same lock, so a cancellation is either honoured here or refused there.
        """
        async with transaction(self._session):
            current = await self._repo.get_message(turn.message.id, for_update=True)
            if current is None or current.cancel_requested_at is not None:
                raise _Stop(Failure.CANCELLED)
            turn.message = current
            await self._events.emit(current, Stage.EXECUTING_QUERY.value, commit=False)
        self._events_notify(turn)

    # --- 9. execution ----------------------------------------------------------------------------------

    async def _execute(self, turn: _Turn, approval_id: uuid.UUID) -> uuid.UUID:
        await self._require(turn, Stage.EXECUTING_QUERY)
        self._rate_limit(turn, "ai-sql-execute", "ai_sql_exec_rate_limit_per_user")
        await self._enter_execution(turn)
        try:
            result = await self._services.executions.execute_approved_query(approval_id, turn.user.id)
        except AppError as exc:
            if exc.status_code == 429:
                raise _Stop(Failure.RATE_LIMITED) from exc
            raise _Stop(Failure.EXECUTION_FAILED) from exc
        turn.ids["execution_id"] = str(result.execution_id)
        await self._artifact(turn, "query_execution", result.execution_id,
                             {"status": result.status.value, "row_count": result.row_count,
                              "outcome_known": result.outcome_known})
        status = result.status
        if status == ExecutionStatus.SUCCEEDED:
            turn.details["row_count"] = result.row_count
            return result.execution_id
        category = result.error.category if result.error else None
        module_message = result.error.message if result.error else None
        turn.details["execution_id"] = str(result.execution_id)
        if status in (ExecutionStatus.TIMED_OUT, ExecutionStatus.OUTCOME_UNKNOWN):
            reference = f" Reference: {result.correlation_id}." if result.correlation_id else ""
            raise _Stop(Failure.EXECUTION_OUTCOME_UNKNOWN,
                        safe_message(Failure.EXECUTION_OUTCOME_UNKNOWN) + reference)
        if category == ExecutionErrorCategory.APPROVAL_EXPIRED:
            raise _Stop(Failure.APPROVAL_EXPIRED)
        if category in (ExecutionErrorCategory.CONNECTOR_INACTIVE, ExecutionErrorCategory.CONNECTOR_MISCONFIGURED,
                        ExecutionErrorCategory.CONNECTOR_AUTH_FAILED, ExecutionErrorCategory.DESTINATION_REJECTED,
                        ExecutionErrorCategory.EXTERNAL_API_UNAVAILABLE):
            raise _Stop(Failure.CONNECTOR_UNAVAILABLE, module_message)
        if category == ExecutionErrorCategory.CONCURRENCY_LIMIT:
            raise _Stop(Failure.RATE_LIMITED, module_message)
        raise _Stop(Failure.EXECUTION_FAILED, module_message)

    # --- 10. answer ------------------------------------------------------------------------------------

    async def _answer(self, turn: _Turn, execution_id: uuid.UUID, *, regeneration: bool = False) -> None:
        self._rate_limit(turn, "ai-answer", "ai_answer_rate_limit_per_user")
        previous_answer = turn.details.get("answer_id") if regeneration else None
        try:
            if previous_answer:
                # Module 13's regeneration (its per-result limit applies); the stored result is re-read, never re-run.
                view = await self._services.answers.regenerate(turn.user, uuid.UUID(str(previous_answer)))
                if view.answer is None:
                    raise _Stop(Failure.RESULT_UNAVAILABLE, view.delivery_message)
                answer = view.answer
            else:
                answer = await self._services.answers.generate_answer(execution_id, turn.user.id)
        except ProviderError as exc:
            raise _Stop(Failure.ANSWER_GENERATION_FAILED, regenerate_answer=True) from exc
        except _Stop:
            raise
        except AppError as exc:
            if exc.code in ("ANSWER_RESULT_UNAVAILABLE", "ANSWER_RESULT_INTEGRITY"):
                raise _Stop(Failure.RESULT_UNAVAILABLE, exc.message) from exc
            if exc.code == "ANSWER_REGENERATION_LIMIT":
                raise _Stop(Failure.ANSWER_GENERATION_FAILED, exc.message) from exc
            raise _Stop(Failure.ANSWER_GENERATION_FAILED, regenerate_answer=True) from exc
        except SQLAlchemyError:
            raise
        except Exception as exc:  # noqa: BLE001 - the execution result is kept; the answer can be regenerated
            # The rollback expires every loaded row: read them again before the failure is recorded, or the
            # first attribute access fails and the whole turn ends as "something went wrong".
            await self._session.rollback()
            await self._reload(turn)
            logger.warning("Answer generation failed in a conversation", extra={
                "event": "chat.answer_failed", "message_id": str(turn.message_id),
                "error_type": type(exc).__name__})
            raise _Stop(Failure.ANSWER_GENERATION_FAILED, regenerate_answer=True) from exc
        turn.ids["answer_id"] = str(answer.answer_id)
        turn.details["answer_id"] = str(answer.answer_id)
        turn.details["answer_text"] = answer.direct_answer
        await self._artifact(turn, "business_answer", answer.answer_id,
                             {"answer_status": answer.answer_status.value, "regenerated": regeneration})
        await self._charts(turn, execution_id)

    async def _charts(self, turn: _Turn, execution_id: uuid.UUID) -> None:
        """Module 15's deterministic recommendation, when the user may use charts. Never fails the turn."""
        if self._services.visualizations is None or Permission.AI_VISUALIZATION_USE not in turn.held:
            return
        try:
            charts = await self._services.visualizations.generate(turn.user, execution_id)
        except Exception as exc:  # noqa: BLE001 - charts are optional; the answer stands without them
            await self._session.rollback()
            await self._reload(turn)
            logger.info("Chart recommendation skipped", extra={"event": "chat.charts_skipped",
                                                               "error_type": type(exc).__name__})
            return
        await self._artifact(turn, "chart_data", execution_id, {
            "status": charts.status, "chart_types": [c.chart_type.value for c in charts.visualizations][:10]})

    # =========================================================================================
    # helpers
    # =========================================================================================

    async def _ensure_loaded(self, turn: _Turn) -> None:
        """A module that recovered from a failed step rolled the shared session back: read our rows again."""
        rows = (turn.message, turn.chat, turn.user, turn.user_message)
        if any(sa_inspect(row).expired_attributes for row in rows):
            await self._reload(turn)

    async def _require(self, turn: _Turn, stage: Stage) -> None:
        """Re-read the user's permissions now and stop if this stage is not allowed."""
        await self._ensure_loaded(turn)
        turn.held = await self._services.policy.permissions_for(turn.user)
        needed = (Permission.AI_CHAT_USE, *STAGE_PERMISSIONS.get(stage, ()))
        if not all(p in turn.held for p in needed):
            activity = STAGE_ACTIVITY.get(stage, "use conversations") if Permission.AI_CHAT_USE in turn.held \
                else "use conversations"
            raise _Stop(Failure.PERMISSION_DENIED, activity=activity)

    def _rate_limit(self, turn: _Turn, prefix: str, setting: str) -> None:
        """The modules' own per-user limits apply to conversations too (one budget per user)."""
        limiter = self._services.limiter
        if limiter is None:
            return
        result = limiter.hit(f"{prefix}:{turn.user.id}", limit=getattr(self._services.settings, setting),
                             window_seconds=RATE_WINDOW_SECONDS)
        if not result.allowed:
            raise _Stop(Failure.RATE_LIMITED)

    async def _artifact(self, turn: _Turn, artifact_type: str, reference_id: uuid.UUID,
                        metadata: dict[str, Any]) -> None:
        await self._ensure_loaded(turn)
        async with transaction(self._session):
            await self._repo.add_artifact(turn.message_id, artifact_type, reference_id, metadata)

    async def _reload(self, turn: _Turn) -> None:
        """After a rollback every loaded object is expired: read the rows again (by the ids kept on the turn)."""
        message = await self._repo.get_message(turn.message_id)
        chat = await self._repo.get_session(turn.chat_id)
        user = await self._session.get(User, turn.user_id, populate_existing=True)
        user_message = await self._repo.get_message(turn.user_message_id)
        if message is not None:
            turn.message = message
        if chat is not None:
            turn.chat = chat
        if user is not None:
            turn.user = user
        if user_message is not None:
            turn.user_message = user_message

    async def _finish(self, turn: _Turn, *, status: str, message_type: str, content: str, stage: Stage,
                      failure: Failure | None, audit_event: str, event_payload: dict[str, Any]) -> TurnOutcome:
        await self._ensure_loaded(turn)
        now = self._clock()
        duration_ms = max(0, round((time.perf_counter() - turn.started) * 1000))
        async with transaction(self._session):
            message = turn.message
            message.status = status
            message.message_type = message_type
            message.content = content[:20_000]
            message.failure_category = failure.value if failure else None
            message.completed_at = now if status != "awaiting_clarification" else None
            details = {**(message.details or {}), **turn.details, "pipeline": {**((message.details or {}).get("pipeline") or {}), **turn.ids},
                       "duration_ms": duration_ms}
            for transient in ("answer_text", "regenerating_answer"):
                details.pop(transient, None)
            message.details = details
            turn.chat.last_message_at = now
            self._repo.audit(
                audit_event, session_id=turn.chat.id, message_id=message.id, user_id=turn.user.id,
                stage=stage.value, status=status, failure_category=failure.value if failure else None,
                duration_ms=duration_ms, correlation_id=message.correlation_id,
                details={**turn.ids, "follow_up": bool(turn.context and turn.context.follow_up.is_follow_up),
                         "clarification_round": turn.details.get("clarification_round")},
            )
            await self._events.emit(message, stage.value, {"status": status, **event_payload}, commit=False)
        self._events_notify(turn)
        logger.info("Conversation turn finished", extra={
            "event": "chat.message.finished", "session_id": str(turn.chat.id), "message_id": str(turn.message.id),
            "status": status, "stage": stage.value, "failure_category": failure.value if failure else None,
            "duration_ms": duration_ms, **turn.ids})
        return TurnOutcome(turn.message.id, status, message_type, failure.value if failure else None)

    def _events_notify(self, turn: _Turn) -> None:
        notifier = getattr(self._events, "_notifier", None)
        if notifier is not None:
            notifier.notify(turn.message.id)

    async def _complete_answer(self, turn: _Turn) -> TurnOutcome:
        if turn.details.get("answer_id"):
            return await self._finish(
                turn, status="completed", message_type="business_answer",
                content=_with_notes(str(turn.details.pop("answer_text", "") or "The answer is ready."),
                                   turn.details.get("worked_out")),
                stage=Stage.COMPLETED,
                failure=None, audit_event="message_completed" if not turn.details.get("regenerating_answer")
                else "answer_regenerated", event_payload={"answer_id": turn.details["answer_id"]})
        rows = turn.details.get("row_count")
        text = (f"I found {rows} {'record' if rows == 1 else 'records'}. " if rows is not None else "") + \
            "You don't have permission to get written answers, so here is the data on its own."
        return await self._finish(turn, status="completed", message_type="execution_status", content=text,
                                  stage=Stage.COMPLETED, failure=None, audit_event="message_completed",
                                  event_payload={})

    async def _ask(self, turn: _Turn, clarify: _Clarify) -> TurnOutcome:
        pending = turn.pending
        round_number = (pending.round + 1) if pending else 1
        if round_number > self._limits.max_clarification_rounds:
            return await self._fail(turn, _Stop(Failure.CLARIFICATION_UNRESOLVED))
        answered = list(pending.answered_keys) if pending else []
        if clarify.key and clarify.key not in answered:
            answered.append(clarify.key)
        exchanges = [
            {"original_question": e.original_question, "assistant_question": e.assistant_question,
             "user_answer": e.user_answer} for e in (pending.exchanges if pending else [])]
        if pending is not None:
            exchanges.append({"original_question": pending.original_question, "assistant_question": pending.question,
                              "user_answer": turn.user_message.content})
        expires_at = self._clock() + timedelta(minutes=self._limits.clarification_ttl_minutes)
        turn.details["clarification"] = {
            "question": clarify.question, "key": clarify.key, "round": round_number,
            "original_question": turn.original_question,
            "root_user_message_id": str(pending.root_user_message_id if pending and pending.root_user_message_id
                                        else turn.user_message.id),
            "answered_keys": answered, "exchanges": exchanges, "expires_at": expires_at.isoformat(), "options": [],
        }
        return await self._finish(turn, status="awaiting_clarification", message_type="clarification",
                                  content=clarify.question, stage=Stage.CLARIFICATION, failure=None,
                                  audit_event="clarification_requested", event_payload={"round": round_number})

    async def _fail(self, turn: _Turn, stop: _Stop) -> TurnOutcome:
        await self._session.rollback()
        await self._reload(turn)
        if stop.regenerate_answer:
            turn.details["can_regenerate_answer"] = True
        turn.details["retryable"] = stop.failure in RETRYABLE_FAILURES
        cancelled = stop.failure == Failure.CANCELLED
        return await self._finish(
            turn, status="cancelled" if cancelled else "failed", message_type="error", content=stop.message,
            stage=Stage.CANCELLED if cancelled else Stage.FAILED, failure=stop.failure,
            audit_event="message_cancelled" if cancelled else "message_failed",
            event_payload={"failure_category": stop.failure.value})

    async def _crash(self, turn: _Turn, exc: Exception) -> TurnOutcome:
        try:
            await self._session.rollback()
            await self._reload(turn)
            stage = turn.message.stage
        except Exception:  # noqa: BLE001 - the database is unusable: the sweep marks the message failed later
            logger.exception("Conversation failure could not be recorded", extra={"event": "chat.record_failed"})
            return TurnOutcome(turn.message_id, "processing", "text", Failure.INTERNAL_ERROR.value)
        logger.error("Conversation turn failed unexpectedly", extra={
            "event": "chat.message.crashed", "message_id": str(turn.message_id), "stage": stage,
            "error_type": type(exc).__name__})
        failure = Failure.EXECUTION_OUTCOME_UNKNOWN if stage == Stage.EXECUTING_QUERY.value else Failure.INTERNAL_ERROR
        try:
            return await self._fail(turn, _Stop(failure))
        except Exception:  # noqa: BLE001 - the sweep marks the message failed later
            logger.exception("Conversation failure could not be recorded", extra={"event": "chat.record_failed"})
            return TurnOutcome(turn.message_id, "processing", "text", failure.value)


def _worked_out(intent: BusinessIntent) -> list[str]:
    """Plain notes on everyday concepts with no business definition that were worked out from the data."""
    notes = []
    for m in intent.requested_metrics:
        if m.definition_source == "inferred" and m.definition:
            text = m.definition.strip().rstrip(".")
            if text[:1].isupper() and text[1:2].islower():
                text = text[:1].lower() + text[1:]
            notes.append(f"{m.name[:1].upper()}{m.name[1:]} is {text}.")
    return notes


def _with_notes(answer: str, notes: Any) -> str:
    """The answer, followed by how any worked-out concept was calculated, so the user can see the assumption."""
    if not isinstance(notes, list) or not notes:
        return answer
    return answer.rstrip() + "\n\nHow I worked this out: " + " ".join(str(n) for n in notes)


def cancellable(message: ChatMessage) -> bool:
    return message.status in ("pending", "processing") and (message.stage in {s.value for s in CANCELLABLE_STAGES}
                                                          or message.stage is None)


__all__ = ["ConversationOrchestrator", "TooManyRequestsError", "TurnOutcome", "cancellable"]
