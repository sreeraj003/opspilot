"""``VisualizationService``: actual result in, validated chart configurations out (Module 15).

The only data source is an execution id and the authenticated user. Flow
(``generate_visualizations``):

1. Load the execution: unknown or another user's is "not found".
2. Only a ``succeeded`` execution has a result to chart.
3. Read the result through Module 12 (``QueryExecutionService.result``), which
   re-authorizes delivery with the user's *current* permissions. Withheld or
   expired results are refused. Columns the approved query did not select were
   already removed; a configuration can only reference delivered columns.
4. Check integrity against the stored metadata (Module 13 ``check_integrity``).
5. Load the originating business intent and the latest answer, when they exist.
6. Classify the columns, recommend chart types deterministically, build the
   configurations and validate each one against the result.

Saved visualizations (conversation artifacts) store the configuration and the
result's hash, never rows. Every read re-checks access; a save or update
rebuilds the server-owned parts and validates the configuration against the
result again. Drill-downs build a new, re-authorized business intent that must
go through SQL generation, the security guard and a fresh approval.
"""

import logging
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from pydantic import ValidationError
from sqlalchemy import func, select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession

from app.ai.answers.services.formatting_service import FormattingPreferencesService
from app.ai.answers.services.result_context import (
    ResultIntegrityError,
    build_table,
    check_integrity,
    classify_columns,
)
from app.ai.query_execution.schemas.result import Delivery
from app.ai.query_execution.services.execution_service import ExecutionNotFoundError, QueryExecutionService
from app.ai.sql_generation.context.builder import intent_references
from app.ai.understanding.normalizers.time_resolver import TimeResolver
from app.ai.understanding.schemas.intent import AggregationType, BusinessIntent
from app.ai.understanding.services.permission_view import PermissionView, authorize_references
from app.ai.understanding.services.terminology_service import TerminologyService
from app.ai.understanding.services.timezone_service import BusinessTimezoneService
from app.ai.understanding.validators.safety import executable_content_problem
from app.ai.visualizations.generators.config_generator import ChartSwitchError, VisualizationGenerator
from app.ai.visualizations.policies.limits import VisualizationLimits
from app.ai.visualizations.schemas.api import (
    BreakdownOption,
    DrillDownOptions,
    DrillDownRequest,
    DrillDownSelection,
    DrillDownView,
    SaveVisualizationRequest,
    SavedVisualizationSummary,
    SavedVisualizationView,
    UpdateVisualizationRequest,
    VisualizationList,
    VisualizationSet,
)
from app.ai.visualizations.schemas.config import ChartType, VisualizationConfig, parse_config
from app.ai.visualizations.services import drilldown as drill
from app.ai.visualizations.services.context import VisualizationContext
from app.ai.visualizations.validators.config_validator import VisualizationConfigError, validate_config
from app.authorization.engine import AuthorizationEngine
from app.core.config import Settings
from app.core.exceptions import ConflictError, InvalidInputError, NotFoundError, PermissionDeniedError
from app.core.logging import get_request_id
from app.database.transaction import transaction
from app.models.ai_answer import AIAnswerRecord
from app.models.ai_visualization import AIVisualization, AIVisualizationEvent
from app.models.sql_execution import SQLExecutionRecord
from app.models.sql_generation import BusinessIntentRecord, SQLGenerationRecord
from app.models.user import User

logger = logging.getLogger("app.ai.visualizations")

DATA_NOTICE = ("Drawn from the stored result of the original query. It does not update with newer business data; run "
               "the question again for current figures.")
_WITHHELD_MESSAGE = ("This chart is not shown because your data permissions or the query's context changed after it was "
                     "saved, or its result is no longer kept. Run the query again to chart current data.")


class VisualizationExecutionNotFoundError(NotFoundError):
    code = "VISUALIZATION_EXECUTION_NOT_FOUND"
    message = "The execution was not found."


class VisualizationNotFoundError(NotFoundError):
    code = "VISUALIZATION_NOT_FOUND"
    message = "The visualization was not found."


class VisualizationAnswerNotFoundError(NotFoundError):
    code = "VISUALIZATION_ANSWER_NOT_FOUND"
    message = "The answer was not found for this execution."


class VisualizationExecutionNotSucceededError(ConflictError):
    code = "VISUALIZATION_EXECUTION_NOT_SUCCEEDED"
    message = "Only a query that ran successfully has a result to chart."


class VisualizationResultUnavailableError(ConflictError):
    code = "VISUALIZATION_RESULT_UNAVAILABLE"
    message = "The result of this execution is not available. Run the query again to chart it."


class VisualizationResultIntegrityError(ConflictError):
    code = "VISUALIZATION_RESULT_INTEGRITY"
    message = "The stored result could not be verified, so it was not charted. Run the query again."


class VisualizationConfigInvalidError(InvalidInputError):
    code = "VISUALIZATION_CONFIG_INVALID"
    message = "The visualization does not fit the result."


class VisualizationSaveLimitError(ConflictError):
    code = "VISUALIZATION_SAVE_LIMIT"
    message = "This execution already has as many saved visualizations as allowed. Delete one first."


class DrillDownContextUnavailableError(ConflictError):
    code = "DRILLDOWN_CONTEXT_UNAVAILABLE"
    message = "The original question or schema is no longer available, so this chart cannot be drilled into."


class DrillDownSelectionInvalidError(InvalidInputError):
    code = "DRILLDOWN_SELECTION_INVALID"
    message = "The selection cannot be drilled into."


class DrillDownNotSupportedError(ConflictError):
    code = "DRILLDOWN_NOT_SUPPORTED"
    message = "This selection cannot be turned into a follow-up question."


class DrillDownNotPermittedError(PermissionDeniedError):
    code = "DRILLDOWN_NOT_PERMITTED"
    message = "The follow-up question needs data you are not permitted to query."


@dataclass(slots=True)
class _Loaded:
    record: SQLExecutionRecord
    ctx: VisualizationContext
    result_hash: str


def _aware(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    return value if value.tzinfo else value.replace(tzinfo=UTC)


class VisualizationService:
    def __init__(
        self,
        session: AsyncSession,
        *,
        settings: Settings,
        executions: QueryExecutionService,
        terminology: TerminologyService,
        engine: AuthorizationEngine,
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        self._session = session
        self._settings = settings
        self._executions = executions
        self._terminology = terminology
        self._engine = engine
        self._formatting = FormattingPreferencesService(session, settings)
        self._timezone = BusinessTimezoneService(session, settings)
        self._limits = VisualizationLimits.from_settings(settings)
        self._clock = clock or (lambda: datetime.now(UTC))

    @property
    def limits(self) -> VisualizationLimits:
        return self._limits

    # =========================================================================================
    # generation
    # =========================================================================================

    async def generate_visualizations(self, execution_id: uuid.UUID, user_id: uuid.UUID) -> list[VisualizationConfig]:
        """Validated configurations for one of the user's delivered results, primary first (empty: no rows)."""
        user = await self._user(user_id)
        loaded = await self._load(user, execution_id)
        return self._generate(loaded)

    async def generate(self, user: User, execution_id: uuid.UUID) -> VisualizationSet:
        loaded = await self._load(user, execution_id)
        configs = self._generate(loaded)
        ctx = loaded.ctx
        if ctx.row_count == 0:
            status, message = "empty", "The query returned no rows, so there is nothing to chart. That is not zero."
        elif all(c.chart_type == ChartType.TABLE for c in configs):
            status, message = "table_only", configs[0].metadata.reason if configs else None
        else:
            status, message = "ready", None
        await self._event("visualizations_generated", user, execution_id, details={
            "chart_types": [c.chart_type.value for c in configs], "row_count": ctx.row_count,
            "complete": ctx.complete, "status": status})
        logger.info("Visualizations generated", extra={
            "event": "ai.visualizations.generated", "execution_id": str(execution_id),
            "chart_types": [c.chart_type.value for c in configs], "row_count": ctx.row_count})
        return VisualizationSet(
            execution_id=execution_id, answer_id=ctx.answer_id, status=status, message=message,  # type: ignore[arg-type]
            visualizations=configs, row_count=ctx.row_count, result_complete=ctx.complete,
            truncation_notice=ctx.truncation_notice(), export_allowed=ctx.export_allowed, generated_at=self._clock(),
        )

    def _generate(self, loaded: _Loaded) -> list[VisualizationConfig]:
        generator = VisualizationGenerator(loaded.ctx, self._limits, now=self._clock())
        valid: list[VisualizationConfig] = []
        for config in generator.generate():
            try:
                validate_config(config, loaded.ctx, self._limits)
            except VisualizationConfigError as exc:  # defensive: never return a configuration that fails
                logger.warning("Generated visualization failed validation", extra={
                    "event": "ai.visualizations.generated_invalid", "code": exc.issue.code,
                    "chart_type": config.chart_type.value})
                continue
            valid.append(config)
        return valid

    # =========================================================================================
    # saved visualizations (artifacts)
    # =========================================================================================

    async def save(self, user: User, request: SaveVisualizationRequest) -> SavedVisualizationView:
        if request.config.execution_id != request.execution_id:  # checked before anything about either is read
            await self._reject(user, request.execution_id, "invalid_config")
            raise VisualizationConfigInvalidError("The configuration belongs to a different execution.")
        loaded = await self._load(user, request.execution_id)
        answer_id = await self._answer_for(user, request.execution_id, request.answer_id)
        count = await self._session.execute(
            select(func.count()).select_from(AIVisualization)
            .where(AIVisualization.execution_id == request.execution_id, AIVisualization.user_id == user.id))
        if int(count.scalar_one()) >= self._limits.max_saved_per_execution:
            await self._reject(user, request.execution_id, "saved_limit")
            raise VisualizationSaveLimitError()
        visualization_id = uuid.uuid4()
        config = await self._checked(user, loaded, request.config, visualization_id=visualization_id, answer_id=answer_id)
        record = AIVisualization(
            id=visualization_id, execution_id=request.execution_id, answer_id=answer_id, user_id=user.id,
            chart_type=config.chart_type.value, title=config.title, config=config.model_dump(mode="json"),
            config_version=config.config_version, result_hash=loaded.result_hash,
            query_hash=loaded.record.query_hash, row_count=loaded.ctx.row_count, truncated=not loaded.ctx.complete,
        )
        async with transaction(self._session):
            self._session.add(record)
            await self._session.flush()
            self._session.add(self._event_row("visualization_saved", user, request.execution_id,
                                              visualization_id=visualization_id,
                                              details={"chart_type": config.chart_type.value}))
        await self._session.refresh(record)
        return self._view(record, config)

    async def get(self, user: User, visualization_id: uuid.UUID) -> SavedVisualizationView:
        record = await self._own(user, visualization_id)
        decision = await self._executions.authorize_access(user, record.execution_id)
        if not decision.allowed:
            await self._event("visualization_withheld", user, record.execution_id, visualization_id=record.id,
                              details={"reason": (decision.reason or "unknown")[:120]})
            return self._view(record, None)
        try:
            config = parse_config(record.config)
        except ValidationError:
            return self._view(record, None)
        return self._view(record, config)

    async def list_for_execution(self, user: User, execution_id: uuid.UUID) -> VisualizationList:
        await self._own_execution(user, execution_id)
        rows = await self._session.execute(
            select(AIVisualization).where(AIVisualization.execution_id == execution_id,
                                          AIVisualization.user_id == user.id)
            .order_by(AIVisualization.created_at.desc(), AIVisualization.id).limit(200))
        return VisualizationList(execution_id=execution_id, items=[self._summary(r) for r in rows.scalars().all()],
                                 max_saved=self._limits.max_saved_per_execution)

    async def update(self, user: User, visualization_id: uuid.UUID,
                     changes: UpdateVisualizationRequest) -> SavedVisualizationView:
        record = await self._own(user, visualization_id)
        loaded = await self._load(user, record.execution_id)
        try:
            current = parse_config(record.config)
        except ValidationError:
            raise VisualizationConfigInvalidError("The saved visualization can no longer be read. Delete it.") from None
        generator = VisualizationGenerator(loaded.ctx, self._limits, now=self._clock())
        if changes.chart_type is not None and changes.chart_type != current.chart_type:
            if changes.chart_type not in current.metadata.alternatives:
                await self._reject(user, record.execution_id, "invalid_config", visualization_id=record.id)
                raise VisualizationConfigInvalidError("These columns cannot be shown as that chart type.")
            try:
                current = generator.switch(current, changes.chart_type)
            except ChartSwitchError as exc:
                await self._reject(user, record.execution_id, "invalid_config", visualization_id=record.id)
                raise VisualizationConfigInvalidError(str(exc)) from None
        body = current.model_dump(mode="json")
        if changes.title is not None:
            body["title"] = changes.title
        if changes.description is not None:
            body["description"] = changes.description
        if changes.clear_sorting:
            body["sorting"] = None
        elif changes.sorting is not None:
            body["sorting"] = changes.sorting.model_dump(mode="json")
        if changes.filters is not None:
            body["filters"] = [f.model_dump(mode="json") for f in changes.filters]
        if changes.legend is not None:
            body["legend"] = changes.legend.model_dump(mode="json")
        if changes.hidden_series is not None:
            hidden = set(changes.hidden_series)
            for series in body.get("series", []):
                series["hidden"] = series["column"] in hidden
        try:
            edited = parse_config(body)
        except ValidationError:
            await self._reject(user, record.execution_id, "invalid_config", visualization_id=record.id)
            raise VisualizationConfigInvalidError() from None
        config = await self._checked(user, loaded, edited, visualization_id=record.id, answer_id=record.answer_id,
                                     existing=record.id)
        async with transaction(self._session):
            record.config = config.model_dump(mode="json")
            record.chart_type = config.chart_type.value
            record.title = config.title
            record.row_count = loaded.ctx.row_count
            record.truncated = not loaded.ctx.complete
            self._session.add(self._event_row("visualization_updated", user, record.execution_id,
                                              visualization_id=record.id,
                                              details={"chart_type": config.chart_type.value}))
        await self._session.refresh(record)
        return self._view(record, config)

    async def delete(self, user: User, visualization_id: uuid.UUID) -> None:
        record = await self._own(user, visualization_id)
        async with transaction(self._session):
            await self._session.delete(record)
            self._session.add(self._event_row("visualization_deleted", user, record.execution_id,
                                              visualization_id=record.id, details={"chart_type": record.chart_type}))

    async def _checked(self, user: User, loaded: _Loaded, config: VisualizationConfig, *,
                       visualization_id: uuid.UUID, answer_id: uuid.UUID | None,
                       existing: uuid.UUID | None = None) -> VisualizationConfig:
        """Server-owned parts rebuilt from the actual result, then the whole configuration validated against it."""
        problem: VisualizationConfigInvalidError | None = None
        if config.execution_id != loaded.ctx.execution_id:
            problem = VisualizationConfigInvalidError("The configuration belongs to a different execution.")
        else:
            generator = VisualizationGenerator(loaded.ctx, self._limits, now=self._clock())
            try:
                canonical = generator.canonical(config, visualization_id=visualization_id, answer_id=answer_id)
                validate_config(canonical, loaded.ctx, self._limits)
                return canonical
            except VisualizationConfigError as exc:
                problem = VisualizationConfigInvalidError(exc.issue.message, details={"code": exc.issue.code})
            except (ChartSwitchError, ValidationError):
                problem = VisualizationConfigInvalidError(
                    "The configuration refers to columns or values that are not in this result.")
        await self._reject(user, loaded.ctx.execution_id, "invalid_config", visualization_id=existing)
        raise problem

    # =========================================================================================
    # drill-down
    # =========================================================================================

    async def drilldown_options(self, user: User, request: DrillDownRequest) -> DrillDownOptions:
        loaded, intent, schema, permissions, resolver = await self._drill_context(user, request.execution_id)
        selection = self._selection(loaded, intent, request, resolver)
        options = drill.breakdown_options(intent, schema, permissions, selection)
        return DrillDownOptions(
            execution_id=request.execution_id, selection=self._selection_view(selection),
            breakdowns=[BreakdownOption(id=o.id, label=o.label) for o in options],
            suggested_question=drill.question_for(intent, selection, None), notice=drill.NOTICE,
        )

    async def drilldown(self, user: User, request: DrillDownRequest) -> DrillDownView:
        loaded, intent, schema, permissions, resolver = await self._drill_context(user, request.execution_id)
        selection = self._selection(loaded, intent, request, resolver)
        breakdown = None
        if request.breakdown is not None:
            options = {o.id.lower(): o for o in drill.breakdown_options(intent, schema, permissions, selection)}
            breakdown = options.get(request.breakdown.lower())
            if breakdown is None:
                await self._reject(user, request.execution_id, "invalid_selection", event="drilldown_rejected")
                raise DrillDownSelectionInvalidError("That grouping is not available for this follow-up question.")
        new_id = uuid.uuid4()
        try:
            new_intent = drill.build_intent(intent, selection, breakdown, schema=schema, permissions=permissions,
                                                resolver=resolver, intent_id=new_id)
        except drill.DrillDownError as exc:
            await self._reject(user, request.execution_id, exc.code, event="drilldown_rejected")
            raise DrillDownNotSupportedError(str(exc)) from None
        except ValidationError:
            await self._reject(user, request.execution_id, "invalid_selection", event="drilldown_rejected")
            raise DrillDownSelectionInvalidError("The selected value cannot be used in a question.") from None
        if executable_content_problem(new_intent.original_question) is not None:
            await self._reject(user, request.execution_id, "invalid_selection", event="drilldown_rejected")
            raise DrillDownSelectionInvalidError("The selected value cannot be used in a question.")

        # Independent authorization of everything the new question needs, with current permissions.
        terms = await self._terminology.active_terms(schema.source_id)
        needed = _registry_spelling(intent_references(new_intent, terms), schema)
        operation = "aggregate" if any(m.aggregation != AggregationType.NONE for m in new_intent.requested_metrics) \
            else "read"
        if any(not permissions.column_allowed(t, c) for t, cols in needed.items() for c in cols) or \
                await authorize_references(self._engine, user.id, permissions, needed, operation) is None:
            await self._reject(user, request.execution_id, "not_permitted", event="drilldown_rejected")
            raise DrillDownNotPermittedError()

        async with transaction(self._session):
            self._session.add(BusinessIntentRecord(
                id=new_id, user_id=user.id, schema_source_id=new_intent.schema_source_id,
                schema_version=new_intent.schema_version, status="understood",
                policy_revision=new_intent.permission_context.policy_revision,
                intent=new_intent.model_dump(mode="json"),
            ))
            self._session.add(self._event_row("drilldown_created", user, request.execution_id, details={
                "intent_id": str(new_id), "kind": selection.kind, "breakdown": breakdown is not None,
                "intent_type": new_intent.intent_type.value}))
        logger.info("Drill-down intent created", extra={
            "event": "ai.visualizations.drilldown", "execution_id": str(request.execution_id),
            "intent_id": str(new_id), "kind": selection.kind})
        explanation = f"Understood as {new_intent.intent_type.value.replace('_', ' ')}"
        if new_intent.requested_metrics:
            explanation += " of " + ", ".join(m.name for m in new_intent.requested_metrics)
        if new_intent.requested_dimensions:
            explanation += " by " + ", ".join(d.name for d in new_intent.requested_dimensions)
        explanation += f", limited to {selection.label}."
        return DrillDownView(
            intent_id=new_id, schema_source_id=new_intent.schema_source_id, source_execution_id=request.execution_id,
            question=new_intent.original_question, explanation=explanation,
            selection=self._selection_view(selection),
            breakdown=BreakdownOption(id=breakdown.id, label=breakdown.label) if breakdown else None,
            notice=drill.NOTICE,
        )

    async def _drill_context(self, user: User, execution_id: uuid.UUID) -> tuple[
            _Loaded, BusinessIntent, Any, PermissionView, TimeResolver]:
        loaded = await self._load(user, execution_id)
        intent = loaded.ctx.intent
        if intent is None:
            await self._reject(user, execution_id, "context_unavailable", event="drilldown_rejected")
            raise DrillDownContextUnavailableError()
        schema = await self._terminology.schema_context(intent.schema_source_id)
        if not schema.is_active or schema.schema_version != intent.schema_version:
            await self._reject(user, execution_id, "context_unavailable", event="drilldown_rejected")
            raise DrillDownContextUnavailableError()
        permissions = PermissionView(await self._engine.ai_authorization_context(user), schema)
        if not permissions.has_any_data_access:
            await self._reject(user, execution_id, "not_permitted", event="drilldown_rejected")
            raise DrillDownNotPermittedError()
        tz = await self._timezone.current()
        return loaded, intent, schema, permissions, TimeResolver(tz.name, self._clock())

    def _selection(self, loaded: _Loaded, intent: BusinessIntent, request: DrillDownRequest,
                   resolver: TimeResolver) -> drill.Selection:
        column = loaded.ctx.column(request.column)
        try:
            return drill.select(intent, column, loaded.ctx.values(request.column) if column else [], request.value,
                                    resolver)
        except drill.DrillDownError as exc:
            if exc.code == "invalid_selection":
                raise DrillDownSelectionInvalidError(str(exc)) from None
            raise DrillDownNotSupportedError(str(exc)) from None

    @staticmethod
    def _selection_view(selection: drill.Selection) -> DrillDownSelection:
        return DrillDownSelection(column=selection.column.name, value=selection.text, label=selection.label,
                                  kind=selection.kind)  # type: ignore[arg-type]

    # =========================================================================================
    # loading and access
    # =========================================================================================

    async def _user(self, user_id: uuid.UUID) -> User:
        user = await self._session.get(User, user_id)
        if user is None or not user.is_active or user.deleted_at is not None:
            raise VisualizationExecutionNotFoundError()
        return user

    async def _own_execution(self, user: User, execution_id: uuid.UUID) -> SQLExecutionRecord:
        try:
            return await self._executions.own_record(user, execution_id)
        except ExecutionNotFoundError:
            await self._reject(user, execution_id, "execution_not_found")
            raise VisualizationExecutionNotFoundError() from None

    async def _load(self, user: User, execution_id: uuid.UUID) -> _Loaded:
        record = await self._own_execution(user, execution_id)
        if record.execution_status != "succeeded":
            await self._reject(user, execution_id, "execution_not_succeeded")
            raise VisualizationExecutionNotSucceededError()
        result = await self._executions.result(user, execution_id)
        if result.delivery != Delivery.DELIVERED:
            category = "result_withheld" if result.delivery == Delivery.WITHHELD else "result_unavailable"
            await self._reject(user, execution_id, category)
            raise VisualizationResultUnavailableError(result.delivery_message or None)
        metadata = await self._executions.stored_metadata(execution_id)
        try:
            check_integrity(result, metadata_row_count=metadata.row_count if metadata else None,
                            metadata_columns=metadata.columns if metadata else None)
        except ResultIntegrityError as exc:
            await self._reject(user, execution_id, "integrity_failed")
            logger.warning("Result integrity check failed", extra={"event": "ai.visualizations.integrity_failed",
                                                                    "execution_id": str(execution_id),
                                                                    "reason": exc.reason})
            raise VisualizationResultIntegrityError() from None
        intent = await self._intent(user, record)
        table = build_table(result, withheld_columns=list(metadata.withheld_columns) if metadata else [])
        classify_columns(table, intent)
        ctx = VisualizationContext(
            table=table, prefs=await self._formatting.current(), intent=intent,
            answer_id=await self._latest_answer(user, execution_id),
            data_as_of=_aware(record.completed_at) or _aware(record.created_at), export_allowed=result.can_export,
        )
        return _Loaded(record=record, ctx=ctx, result_hash=table.content_hash())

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

    async def _latest_answer(self, user: User, execution_id: uuid.UUID) -> uuid.UUID | None:
        result = await self._session.execute(
            select(AIAnswerRecord.id).where(AIAnswerRecord.execution_id == execution_id,
                                            AIAnswerRecord.user_id == user.id)
            .order_by(AIAnswerRecord.created_at.desc(), AIAnswerRecord.id).limit(1))
        return result.scalar_one_or_none()

    async def _answer_for(self, user: User, execution_id: uuid.UUID, answer_id: uuid.UUID | None) -> uuid.UUID | None:
        if answer_id is None:
            return None
        answer = await self._session.get(AIAnswerRecord, answer_id)
        if answer is None or answer.user_id != user.id or answer.execution_id != execution_id:
            await self._reject(user, execution_id, "answer_not_found")
            raise VisualizationAnswerNotFoundError()
        return answer.id

    async def _own(self, user: User, visualization_id: uuid.UUID) -> AIVisualization:
        record = await self._session.get(AIVisualization, visualization_id, populate_existing=True)
        if record is None or record.user_id != user.id:
            raise VisualizationNotFoundError()
        return record

    # =========================================================================================
    # views and audit
    # =========================================================================================

    def _summary(self, record: AIVisualization) -> SavedVisualizationSummary:
        return SavedVisualizationSummary(
            visualization_id=record.id, execution_id=record.execution_id, answer_id=record.answer_id,
            chart_type=ChartType(record.chart_type), title=record.title,
            created_at=_aware(record.created_at),  # type: ignore[arg-type]
            updated_at=_aware(record.updated_at),  # type: ignore[arg-type]
        )

    def _view(self, record: AIVisualization, config: VisualizationConfig | None) -> SavedVisualizationView:
        summary = self._summary(record)
        if config is None:
            return SavedVisualizationView(**summary.model_dump(), delivery="withheld", delivery_message=_WITHHELD_MESSAGE,
                                          data_notice=DATA_NOTICE)
        return SavedVisualizationView(**summary.model_dump(), delivery="delivered", config=config,  # type: ignore[arg-type]
                                      data_notice=DATA_NOTICE, data_as_of=config.metadata.data_as_of)

    def _event_row(self, event_type: str, user: User, execution_id: uuid.UUID | None, *,
                   visualization_id: uuid.UUID | None = None, error_category: str | None = None,
                   details: dict[str, Any] | None = None) -> AIVisualizationEvent:
        return AIVisualizationEvent(event_type=event_type, user_id=user.id, execution_id=execution_id,
                                    visualization_id=visualization_id, error_category=error_category,
                                    request_id=get_request_id(), details=details or {})

    async def _event(self, event_type: str, user: User, execution_id: uuid.UUID | None, **fields: Any) -> None:
        """Audit rows are written in their own transaction; a storage failure is logged, never raised."""
        try:
            async with transaction(self._session):
                self._session.add(self._event_row(event_type, user, execution_id, **fields))
        except SQLAlchemyError as exc:
            await self._session.rollback()
            logger.error("Visualization audit could not be stored", extra={
                "event": "ai.visualizations.audit_failed", "error_type": type(exc).__name__})

    async def _reject(self, user: User, execution_id: uuid.UUID | None, category: str, *,
                      visualization_id: uuid.UUID | None = None, event: str = "visualization_rejected") -> None:
        await self._event(event, user, execution_id, visualization_id=visualization_id, error_category=category)
        logger.info("Visualization request refused", extra={
            "event": "ai.visualizations.refused", "execution_id": str(execution_id), "error_category": category})


def _registry_spelling(needed: dict[str, set[str]], schema: Any) -> dict[str, set[str]]:
    result: dict[str, set[str]] = {}
    for key, columns in needed.items():
        table = schema.table(key)
        if table is None:
            continue
        result[table.qualified] = {table.column(c).name if table.column(c) else c for c in columns}
    return result
