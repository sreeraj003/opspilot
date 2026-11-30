"""``AnswerGenerationService``: actual result in, verified business answer out (Module 13).

The only input is an execution id and the authenticated user. Flow
(``generate_answer``):

1.  Load the execution: unknown or another user's is "not found".
2.  Only a ``succeeded`` execution can be explained; failed, rejected, timed out,
    uncertain or cancelled executions are refused.
3.  Read the result through Module 12 (``QueryExecutionService.result``), which
    re-authorizes delivery with the user's *current* permissions (Module 11
    guard re-evaluation). Withheld or expired results are refused.
4.  Check integrity: rows, columns, counts and types must agree with the
    stored metadata, and the result's hash is recorded with the answer.
5.  Load the originating business intent (Module 09 record, owned by the user).
6.  Load the company's formatting preferences and the relevant business terms.
7.  Classify columns, assess sufficiency and limitations, and compute the
    deterministic facts and insights (no model involved).
8.  Empty or unanswerable result: a deterministic answer, no model call.
9.  Otherwise prompt the model (Module 08 ``LLMService``) with a constrained
    context; parse strictly; validate every claim independently
    (``FactualClaimValidator``); regenerate once with backend-written
    feedback when claims were rejected; correct or omit what still fails;
    fall back to deterministic text when nothing usable remains or the
    provider fails.
10. Persist the answer (``ai_answer_records``) and an audit event, and log.
"""

import json
import logging
import time
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

from pydantic import ValidationError
from sqlalchemy import func, select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession

from app.ai.answers.formatters.values import FormattingPreferences
from app.ai.answers.insights.engine import InsightBundle, build_insights
from app.ai.answers.prompts.answer_prompt import build_messages, build_payload, feedback_messages
from app.ai.answers.schemas.answer import (
    PROMPT_VERSION,
    AnswerStatus,
    BusinessAnswer,
    Confidence,
    DataLimitation,
    FormattingView,
    LimitationCode,
    ValidationStatus,
    ValidationSummary,
)
from app.ai.answers.schemas.api import AnswerList, AnswerSource, AnswerSummary, AnswerView
from app.ai.answers.schemas.llm_output import MAX_OUTPUT_CHARS, LLMAnswerOutput
from app.ai.answers.services.fallback import answer_status, compose
from app.ai.answers.services.formatting_service import FormattingPreferencesService
from app.ai.answers.services.result_context import (
    ResultIntegrityError,
    ResultTable,
    build_table,
    check_integrity,
    classify_columns,
)
from app.ai.answers.services.terms import TermDefinition, relevant_terms
from app.ai.answers.validators.claims import FEEDBACK, ClaimIssue, FactualClaimValidator, ValidatedAnswer
from app.ai.answers.validators.sufficiency import Assessment, assess
from app.ai.exceptions.errors import ProviderError
from app.ai.query_execution.schemas.result import Delivery
from app.ai.query_execution.services.execution_service import ExecutionNotFoundError, QueryExecutionService
from app.ai.services.llm_service import LLMRequestValidationError, LLMService
from app.ai.understanding.normalizers.json_output import MalformedOutputError
from app.ai.understanding.schemas.intent import BusinessIntent
from app.ai.understanding.services.terminology_service import TerminologyService
from app.core.config import Settings
from app.core.exceptions import ConflictError, NotFoundError
from app.core.logging import get_request_id
from app.database.transaction import transaction
from app.models.ai_answer import AIAnswerEvent, AIAnswerRecord
from app.models.sql_execution import SQLExecutionRecord
from app.models.sql_generation import BusinessIntentRecord, SQLGenerationRecord
from app.models.user import User

logger = logging.getLogger("app.ai.answers")

GENERATION_TEMPERATURE = 0.0
# A user message may hold at most 32,000 characters (Module 08); stay below it.
MAX_CONTEXT_CHARS = 30_000
MAX_FACTS_IN_CONTEXT = 80

_WITHHELD_MESSAGE = ("This answer is not shown because your data permissions or the query's context changed after it "
                     "was generated. Run the query again to get a new answer.")


class AnswerExecutionNotFoundError(NotFoundError):
    code = "ANSWER_EXECUTION_NOT_FOUND"
    message = "The execution was not found."


class AnswerNotFoundError(NotFoundError):
    code = "ANSWER_NOT_FOUND"
    message = "The answer was not found."


class ExecutionNotAnswerableError(ConflictError):
    code = "ANSWER_EXECUTION_NOT_SUCCEEDED"
    message = "Only a query that ran successfully can be explained. Failed, rejected or uncertain executions have no result."


class AnswerResultUnavailableError(ConflictError):
    code = "ANSWER_RESULT_UNAVAILABLE"
    message = "The result of this execution is not available. Run the query again to get an answer."


class AnswerResultIntegrityError(ConflictError):
    code = "ANSWER_RESULT_INTEGRITY"
    message = "The stored result could not be verified, so it was not used. Run the query again."


class AnswerContextUnavailableError(ConflictError):
    code = "ANSWER_CONTEXT_UNAVAILABLE"
    message = "The question this query answered is no longer available. Ask the question again."


class AnswerRegenerationLimitError(ConflictError):
    code = "ANSWER_REGENERATION_LIMIT"
    message = "This answer has been regenerated as often as allowed. Run the query again for a new answer."


@dataclass
class _Run:
    answer_id: uuid.UUID
    started: float
    record: SQLExecutionRecord
    regenerated_from: uuid.UUID | None = None
    provider: str | None = None
    model: str | None = None
    attempts: int = 0
    error_category: str | None = None
    issues: list[ClaimIssue] = field(default_factory=list)
    regenerated: bool = False


def _elapsed(run: _Run) -> int:
    return max(0, int((time.perf_counter() - run.started) * 1000))


class AnswerGenerationService:
    def __init__(
        self,
        session: AsyncSession,
        *,
        settings: Settings,
        llm: LLMService,
        executions: QueryExecutionService,
        terminology: TerminologyService,
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        self._session = session
        self._settings = settings
        self._llm = llm
        self._executions = executions
        self._terminology = terminology
        self._formatting = FormattingPreferencesService(session, settings)
        self._clock = clock or (lambda: datetime.now(UTC))

    # =========================================================================================
    # API entry points
    # =========================================================================================

    async def generate(self, user: User, execution_id: uuid.UUID) -> AnswerView:
        answer = await self.generate_answer(execution_id, user.id, _user=user)
        return await self.get(user, answer.answer_id, _answer=answer)

    async def regenerate(self, user: User, answer_id: uuid.UUID) -> AnswerView:
        previous = await self._own_answer(user, answer_id)
        if await self._regenerations_used(previous.execution_id) >= self._settings.ai_answer_max_manual_regenerations:
            await self._reject(user, previous.execution_id, "regeneration_limit", answer_id=answer_id)
            raise AnswerRegenerationLimitError()
        answer = await self.generate_answer(previous.execution_id, user.id, _user=user, regenerated_from=previous.id)
        return await self.get(user, answer.answer_id, _answer=answer)

    async def get(self, user: User, answer_id: uuid.UUID, *, _answer: BusinessAnswer | None = None) -> AnswerView:
        record = await self._own_answer(user, answer_id)
        decision = await self._executions.authorize_access(user, record.execution_id)
        left = max(0, self._settings.ai_answer_max_manual_regenerations - await self._regenerations_used(record.execution_id))
        source = AnswerSource(execution_id=record.execution_id, generation_id=record.generation_id,
                              query_hash=record.query_hash, sql_visible=bool(decision.allowed and decision.sql_visible))
        base = {"answer_id": record.id, "execution_id": record.execution_id, "created_at": _aware(record.created_at),
                "source": source, "regenerated_from_id": record.regenerated_from_id}
        if not decision.allowed:
            await self._event("answer_withheld", user_id=user.id, answer_id=record.id, execution_id=record.execution_id,
                              details={"reason": (decision.reason or "unknown")[:120]})
            logger.warning("Business answer withheld", extra={"event": "ai.answers.withheld", "answer_id": str(record.id),
                                                               "reason": decision.reason})
            return AnswerView(**base, delivery="withheld", delivery_message=_WITHHELD_MESSAGE)
        answer = _answer or BusinessAnswer.model_validate(record.answer_content)
        return AnswerView(**base, delivery="delivered", answer=answer, regenerations_left=left)

    async def list_for_execution(self, user: User, execution_id: uuid.UUID) -> AnswerList:
        await self._own_execution(user, execution_id)
        result = await self._session.execute(
            select(AIAnswerRecord).where(AIAnswerRecord.execution_id == execution_id, AIAnswerRecord.user_id == user.id)
            .order_by(AIAnswerRecord.created_at.desc(), AIAnswerRecord.id).limit(50)
        )
        items = [AnswerSummary(
            answer_id=r.id, execution_id=r.execution_id, created_at=_aware(r.created_at),  # type: ignore[arg-type]
            answer_status=AnswerStatus(r.answer_status), validation_status=ValidationStatus(r.validation_status),
            confidence=Confidence(r.confidence), provider=r.provider, model=r.model_name,
            regenerated_from_id=r.regenerated_from_id,
        ) for r in result.scalars().all()]
        left = max(0, self._settings.ai_answer_max_manual_regenerations - await self._regenerations_used(execution_id))
        return AnswerList(execution_id=execution_id, items=items, regenerations_left=left)

    # =========================================================================================
    # the core
    # =========================================================================================

    async def generate_answer(
        self, execution_id: uuid.UUID, requesting_user_id: uuid.UUID, *, _user: User | None = None,
        regenerated_from: uuid.UUID | None = None,
    ) -> BusinessAnswer:
        """Explain one of the user's successful executions from its actual, delivered result."""
        user = _user or await self._session.get(User, requesting_user_id)
        if user is None or user.id != requesting_user_id or not user.is_active or user.deleted_at is not None:
            raise AnswerExecutionNotFoundError()
        record = await self._own_execution(user, execution_id)
        if record.execution_status != "succeeded":
            await self._reject(user, execution_id, "execution_not_succeeded",
                               details={"execution_status": record.execution_status})
            raise ExecutionNotAnswerableError()

        result = await self._executions.result(user, execution_id)
        if result.delivery != Delivery.DELIVERED:
            category = "result_withheld" if result.delivery == Delivery.WITHHELD else "result_unavailable"
            await self._reject(user, execution_id, category, details={"delivery": result.delivery.value})
            raise AnswerResultUnavailableError(result.delivery_message or None)
        metadata = await self._executions.stored_metadata(execution_id)
        try:
            check_integrity(result, metadata_row_count=metadata.row_count if metadata else None,
                            metadata_columns=metadata.columns if metadata else None)
        except ResultIntegrityError as exc:
            await self._reject(user, execution_id, "integrity_failed", details={"reason": exc.reason})
            logger.warning("Result integrity check failed", extra={"event": "ai.answers.integrity_failed",
                                                                    "execution_id": str(execution_id),
                                                                    "reason": exc.reason})
            raise AnswerResultIntegrityError() from None

        intent = await self._intent(user, record)
        if intent is None:
            await self._reject(user, execution_id, "intent_unavailable")
            raise AnswerContextUnavailableError()

        run = _Run(answer_id=uuid.uuid4(), started=time.perf_counter(), record=record,
                   regenerated_from=regenerated_from)
        prefs = await self._formatting.current()
        table = build_table(result, withheld_columns=list(metadata.withheld_columns) if metadata else [])
        classify_columns(table, intent)
        assessment = assess(table, intent)
        bundle = build_insights(table, assessment, prefs, intent)
        terms: list[TermDefinition] = []
        if record.schema_source_id is not None:
            terms = relevant_terms(await self._terminology.active_terms(record.schema_source_id), intent, table)

        answer = await self._compose(user, run, intent, table, assessment, bundle, terms, prefs)
        await self._persist(user, run, answer, table)
        return answer

    async def _compose(self, user: User, run: _Run, intent: BusinessIntent, table: ResultTable, assessment: Assessment,
                       bundle: InsightBundle, terms: list[TermDefinition], prefs: FormattingPreferences) -> BusinessAnswer:
        limitations: list[DataLimitation] = [*assessment.limitations, *bundle.limitations]
        status = answer_status(assessment)
        fallback = compose(assessment, bundle, table.row_count)
        validated: ValidatedAnswer | None = None
        if status == AnswerStatus.ANSWERED:
            validated = await self._ask_model(user, run, intent, table, assessment, bundle, terms, prefs, limitations)
            if run.error_category == "provider_error":
                limitations.append(DataLimitation(
                    code=LimitationCode.MODEL_UNAVAILABLE, severity="info",
                    message="The AI explanation was unavailable, so this answer was written directly from the data."))

        if validated is None:
            direct, summary, findings, model_caveats = fallback.direct_answer, fallback.summary, fallback.findings, []
            validation_status = ValidationStatus.DETERMINISTIC
        else:
            direct = validated.direct_answer or fallback.direct_answer
            summary = validated.summary or fallback.summary
            findings = validated.findings or fallback.findings
            model_caveats = validated.caveats
            corrected = bool(run.issues) or not validated.direct_answer or not validated.summary
            validation_status = ValidationStatus.CORRECTED if corrected else ValidationStatus.VERIFIED

        caveats = list(dict.fromkeys([item.message for item in limitations if item.severity == "warning"]
                                     + [item.message for item in limitations if item.severity == "info"
                                        and item.code != LimitationCode.WITHHELD_COLUMNS]
                                     + model_caveats))[:20]
        rejected = sum(1 for issue in run.issues if issue.action == "rejected")
        corrected_count = sum(1 for issue in run.issues if issue.action in ("corrected", "added"))
        summary_view = ValidationSummary(
            status=validation_status, validated_findings=len([f for f in findings if f.source == "model"]),
            rejected_claims=rejected, corrected_claims=corrected_count, regenerated=run.regenerated,
            issues=[issue.view() for issue in run.issues[:100]],
        )
        return BusinessAnswer(
            answer_id=run.answer_id, execution_id=run.record.id, original_question=intent.original_question[:1000],
            answer_status=status, summary=summary[:2000], direct_answer=direct[:2000], key_findings=findings[:12],
            metrics=bundle.metrics[:30], comparisons=bundle.comparisons[:10], trends=bundle.trends[:5],
            rankings=bundle.rankings[:5], distributions=bundle.distributions[:5], caveats=caveats,
            data_limitations=limitations[:20], confidence=_confidence(status, validation_status, assessment, run),
            validation=summary_view, chart=bundle.chart, formatting=FormattingView(**prefs.as_dict()),
            row_count=table.row_count, truncated=not table.complete, generated_at=self._clock(),
            provider=run.provider, model=run.model, prompt_version=PROMPT_VERSION,
        )

    # --- the model ------------------------------------------------------------------------------------

    def _payload(self, intent: BusinessIntent, table: ResultTable, bundle: InsightBundle,
                 limitations: list[DataLimitation], terms: list[TermDefinition], prefs: FormattingPreferences,
                 ) -> tuple[list[dict[str, str]], int]:
        rows = min(self._settings.ai_answer_max_context_rows, table.row_count)
        facts = bundle.facts[:MAX_FACTS_IN_CONTEXT]
        context = InsightBundle(facts=facts)
        while True:
            payload = build_payload(question=intent.original_question, intent=intent, table=table, bundle=context,
                                    limitations=limitations, terms=terms, max_rows=rows, formatting=prefs.as_dict())
            messages = build_messages(payload)
            if len(messages[1]["content"]) <= MAX_CONTEXT_CHARS or rows <= 1:
                break
            rows = max(1, rows // 2)
        return messages, rows

    async def _ask_model(self, user: User, run: _Run, intent: BusinessIntent, table: ResultTable,
                         assessment: Assessment, bundle: InsightBundle, terms: list[TermDefinition],
                         prefs: FormattingPreferences, limitations: list[DataLimitation]) -> ValidatedAnswer | None:
        messages, rows_sent = self._payload(intent, table, bundle, limitations, terms, prefs)
        if rows_sent < table.row_count:
            limitations.append(DataLimitation(
                code=LimitationCode.CONTEXT_SAMPLED, severity="info",
                message=(f"The written explanation was based on the first {rows_sent} of {table.row_count} rows; every "
                         "calculation used all rows.")))
        validator = FactualClaimValidator(
            table, assessment, bundle, prefs,
            metric_names=[m.name for m in intent.requested_metrics] + [m.term_name or "" for m in intent.requested_metrics]
            + [t.name for t in terms],
            limitation_codes={item.code for item in limitations},
        )
        conversation = messages
        max_attempts = 1 + self._settings.ai_answer_max_corrections
        best: ValidatedAnswer | None = None
        while True:
            try:
                response = await self._llm.generate(
                    conversation, temperature=GENERATION_TEMPERATURE,
                    max_tokens=self._settings.ai_answer_max_output_tokens, response_format="json_object",
                    operation="answer_generation", user_id=user.id,
                    metadata={"feature": "answer_generation", "execution_id": str(run.record.id),
                              "attempt": run.attempts + 1},
                )
            except (ProviderError, LLMRequestValidationError) as exc:
                run.error_category = "provider_error"
                logger.warning("Answer model unavailable; using a deterministic answer", extra={
                    "event": "ai.answers.provider_error", "execution_id": str(run.record.id),
                    "error_type": getattr(getattr(exc, "category", None), "value", type(exc).__name__)})
                return best
            run.attempts += 1
            run.provider, run.model = response.provider, response.model
            output, problem = _parse(response.content)
            feedback: list[str]
            if output is None:
                run.issues.append(ClaimIssue("malformed_output", "reply", "rejected"))
                feedback = [problem or "The reply did not follow the JSON contract."]
            else:
                validated = validator.validate(output)
                run.issues.extend(validated.issues)
                best = validated
                if not validated.needs_regeneration:
                    run.error_category = None
                    return validated
                feedback = [FEEDBACK.get(issue.code, "A claim was not supported by the data.")
                            for issue in validated.rejected]
            if run.attempts >= max_attempts:
                if best is None:
                    run.error_category = "malformed_output"
                return best
            run.regenerated = True
            logger.info("Requesting a corrected answer", extra={
                "event": "ai.answers.regenerate", "execution_id": str(run.record.id), "attempt": run.attempts + 1,
                "issue_codes": sorted({i.code for i in run.issues})})
            conversation = feedback_messages(messages, response.content, feedback)

    # --- persistence and audit ------------------------------------------------------------------------------

    async def _persist(self, user: User, run: _Run, answer: BusinessAnswer, table: ResultTable) -> None:
        latency = _elapsed(run)
        record = AIAnswerRecord(
            id=answer.answer_id, execution_id=run.record.id, generation_id=run.record.generation_id,
            intent_id=await self._intent_id(run.record), user_id=user.id, regenerated_from_id=run.regenerated_from,
            answer_status=answer.answer_status.value, validation_status=answer.validation.status.value,
            confidence=answer.confidence.value, answer_content=answer.model_dump(mode="json"),
            result_hash=table.content_hash(), query_hash=run.record.query_hash, row_count=table.row_count,
            truncated=answer.truncated, provider=run.provider, model_name=run.model, prompt_version=PROMPT_VERSION,
            generation_attempts=run.attempts, latency_ms=latency,
            validated_findings=answer.validation.validated_findings, rejected_claims=answer.validation.rejected_claims,
            corrected_claims=answer.validation.corrected_claims,
            validation_issues=[i.model_dump() for i in answer.validation.issues], error_category=run.error_category,
            request_id=get_request_id(),
        )
        event = AIAnswerEvent(
            event_type="answer_regenerated" if run.regenerated_from else "answer_generated", answer_id=answer.answer_id,
            execution_id=run.record.id, user_id=user.id, provider=run.provider, model=run.model, latency_ms=latency,
            validation_status=answer.validation.status.value, validated_findings=answer.validation.validated_findings,
            rejected_claims=answer.validation.rejected_claims, error_category=run.error_category,
            request_id=get_request_id(),
            details={
                "answer_status": answer.answer_status.value, "confidence": answer.confidence.value,
                "attempts": run.attempts, "regenerated": run.regenerated, "corrected_claims": answer.validation.corrected_claims,
                "issue_codes": sorted({i.code for i in run.issues}), "row_count": table.row_count,
                "truncated": answer.truncated, "prompt_version": PROMPT_VERSION,
                "correlation_id": str(run.record.execution_reference) if run.record.execution_reference else None,
                **({"regenerated_from": str(run.regenerated_from)} if run.regenerated_from else {}),
            },
        )
        async with transaction(self._session):
            self._session.add(record)
            await self._session.flush()
            self._session.add(event)
        logger.info("Business answer generated", extra={
            "event": "ai.answers.generated", "answer_id": str(answer.answer_id), "execution_id": str(run.record.id),
            "provider": run.provider, "model": run.model, "latency_ms": latency,
            "validation_status": answer.validation.status.value, "validated_findings": answer.validation.validated_findings,
            "rejected_claims": answer.validation.rejected_claims, "error_category": run.error_category,
            "answer_status": answer.answer_status.value,
        })

    async def _reject(self, user: User, execution_id: uuid.UUID, category: str, *, answer_id: uuid.UUID | None = None,
                      details: dict[str, Any] | None = None) -> None:
        await self._event("answer_rejected", user_id=user.id, execution_id=execution_id, answer_id=answer_id,
                          error_category=category, details=details or {})
        logger.info("Answer generation refused", extra={"event": "ai.answers.rejected", "execution_id": str(execution_id),
                                                         "error_category": category})

    async def _event(self, event_type: str, **fields: Any) -> None:
        """Audit rows are written in their own transaction; a storage failure is logged, never raised."""
        try:
            async with transaction(self._session):
                self._session.add(AIAnswerEvent(event_type=event_type, request_id=get_request_id(), **fields))
        except SQLAlchemyError as exc:
            await self._session.rollback()
            logger.error("Answer audit could not be stored", extra={"event": "ai.answers.audit_failed",
                                                                    "error_type": type(exc).__name__})

    # --- lookups ---------------------------------------------------------------------------------------------

    async def _own_execution(self, user: User, execution_id: uuid.UUID) -> SQLExecutionRecord:
        try:
            return await self._executions.own_record(user, execution_id)
        except ExecutionNotFoundError:
            await self._reject(user, execution_id, "execution_not_found")
            raise AnswerExecutionNotFoundError() from None

    async def _own_answer(self, user: User, answer_id: uuid.UUID) -> AIAnswerRecord:
        record = await self._session.get(AIAnswerRecord, answer_id)
        if record is None or record.user_id != user.id:
            raise AnswerNotFoundError()
        return record

    async def _regenerations_used(self, execution_id: uuid.UUID) -> int:
        result = await self._session.execute(
            select(func.count()).select_from(AIAnswerRecord)
            .where(AIAnswerRecord.execution_id == execution_id, AIAnswerRecord.regenerated_from_id.is_not(None))
        )
        return int(result.scalar_one())

    async def _intent_id(self, record: SQLExecutionRecord) -> uuid.UUID | None:
        if record.generation_id is None:
            return None
        generation = await self._session.get(SQLGenerationRecord, record.generation_id)
        return generation.intent_id if generation is not None else None

    async def _intent(self, user: User, record: SQLExecutionRecord) -> BusinessIntent | None:
        """The stored intent behind the executed query, only when it belongs to the same user and schema."""
        if record.generation_id is None:
            return None
        generation = await self._session.get(SQLGenerationRecord, record.generation_id)
        if generation is None or generation.user_id != user.id:
            return None
        stored = await self._session.get(BusinessIntentRecord, generation.intent_id)
        if stored is None or stored.user_id != user.id or stored.schema_source_id != record.schema_source_id:
            return None
        try:
            return BusinessIntent.model_validate(stored.intent)
        except ValidationError:
            return None


def _parse(content: str) -> tuple[LLMAnswerOutput | None, str | None]:
    """(output, problem). The problem is our own text, never the reply's."""
    text = content.strip()
    if not text:
        return None, "The reply was empty."
    if len(text) > MAX_OUTPUT_CHARS:
        return None, "The reply was longer than allowed."
    if text.startswith("```"):
        text = text.strip("`").strip()
        if text[:4].lower() == "json":
            text = text[4:].strip()
    if not (text.startswith("{") and text.endswith("}")):
        return None, "The reply was not a single JSON object."
    try:
        json.loads(text)
    except (ValueError, MalformedOutputError):
        return None, "The reply was not valid JSON."
    try:
        return LLMAnswerOutput.model_validate_json(text), None
    except ValidationError as exc:
        fields = sorted({".".join(str(p) for p in e.get("loc", ())) or "reply"
                         for e in exc.errors(include_input=False, include_url=False)[:10]})
        return None, "These fields did not follow the contract: " + ", ".join(fields)[:400] + "."


def _confidence(status: AnswerStatus, validation: ValidationStatus, assessment: Assessment, run: _Run) -> Confidence:
    """Deterministic: how much of the question the verified answer covers, not a model's self-assessment."""
    if status != AnswerStatus.ANSWERED or assessment.missing_expected or (
            assessment.comparison_expected and not assessment.comparison_possible):
        return Confidence.LOW
    if run.error_category is not None:
        return Confidence.MEDIUM
    if validation != ValidationStatus.VERIFIED or any(item.severity == "warning" for item in assessment.limitations):
        return Confidence.MEDIUM
    return Confidence.HIGH


def _aware(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    return value if value.tzinfo else value.replace(tzinfo=UTC)
