"""Loading and authorizing what an export contains (Module 16).

``ExportSourceLoader.load`` is the only way content reaches a generator. Its
inputs are ids from the server's own records and the authenticated user:

1. The execution must be the user's own (another user's is "not found") and
   ``succeeded``.
2. Delivery is re-authorized with Module 12/11 under the user's *current*
   permissions: the guard must approve the same query with the same permission
   fingerprint. A change withholds the result (nothing is exported). The data
   permission must also allow export (``allow_export`` on every referenced
   column), which is separate from being allowed to view it.
3. Rows come from Module 12's delivered result: only the approved projection's
   columns (columns the user may not see were never selected, and extra columns
   the company API returned were removed), with row-level restrictions already
   applied by the guard's rewrite. The result's integrity is checked against its
   stored metadata, and each row is reduced to exactly the delivered columns.
4. An answer is the stored, validated Module 13 answer (never generated here);
   charts are Module 15 configurations, re-validated against the result.

Nothing here accepts SQL, rows or chart data from a client.
"""

import uuid
from dataclasses import dataclass, field
from datetime import UTC, datetime

from pydantic import ValidationError
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.ai.answers.formatters.values import FormattingPreferences
from app.ai.answers.schemas.answer import BusinessAnswer
from app.ai.answers.services.formatting_service import FormattingPreferencesService
from app.ai.answers.services.result_context import (
    ResultIntegrityError,
    build_table,
    check_integrity,
    classify_columns,
)
from app.ai.query_execution.schemas.result import Delivery
from app.ai.query_execution.services.execution_service import ExecutionNotFoundError, QueryExecutionService
from app.ai.understanding.schemas.intent import BusinessIntent
from app.ai.visualizations.generators.config_generator import VisualizationGenerator
from app.ai.visualizations.policies.limits import VisualizationLimits
from app.ai.visualizations.schemas.config import ChartType, VisualizationConfig, parse_config
from app.ai.visualizations.services.context import VisualizationContext
from app.ai.visualizations.validators.config_validator import VisualizationConfigError, validate_config
from app.core.config import Settings
from app.exports.document import ExportContent, TableContent
from app.exports.errors import (
    ExportDataNotPermittedError,
    ExportFormatNotSupportedError,
    ExportIntegrityError,
    ExportPermissionDeniedError,
    ExportResultExpiredError,
    ExportSourceNotFoundError,
    ExportSourceUnavailableError,
    ExportSourceWithheldError,
)
from app.exports.schemas import CreateExportRequest, ReportOptions
from app.models.ai_answer import AIAnswerRecord
from app.models.ai_visualization import AIVisualization
from app.models.sql_execution import SQLExecutionRecord
from app.models.sql_generation import BusinessIntentRecord, SQLGenerationRecord
from app.models.user import User

_TITLES = {"query_result": "Query result", "answer": "Business answer", "visualization": "Chart",
           "report": "Report"}


@dataclass(frozen=True, slots=True)
class Capabilities:
    """System permissions the user holds now (checked by the service before loading)."""

    answers: bool = False
    visualizations: bool = False


@dataclass(frozen=True, slots=True)
class ExportTarget:
    """A validated export request, as stored on the job (ids and choices only)."""

    source_type: str
    export_format: str
    execution_id: uuid.UUID | None = None
    answer_id: uuid.UUID | None = None
    visualization_id: uuid.UUID | None = None
    chart_type: str | None = None
    visualization_ids: tuple[uuid.UUID, ...] = ()
    report: ReportOptions = field(default_factory=ReportOptions)

    @classmethod
    def from_request(cls, request: CreateExportRequest) -> "ExportTarget":
        return cls(source_type=request.source_type, export_format=request.format, execution_id=request.execution_id,
                   answer_id=request.answer_id, visualization_id=request.visualization_id,
                   chart_type=request.chart_type.value if request.chart_type else None,
                   visualization_ids=tuple(request.visualization_ids), report=request.report)

    def options(self) -> dict[str, object]:
        return {"chart_type": self.chart_type, "visualization_ids": [str(v) for v in self.visualization_ids],
                "report": self.report.model_dump()}

    @classmethod
    def from_job(cls, source_type: str, export_format: str, execution_id: uuid.UUID, answer_id: uuid.UUID | None,
                 visualization_id: uuid.UUID | None, options: dict[str, object]) -> "ExportTarget":
        ids = options.get("visualization_ids") or []
        return cls(source_type=source_type, export_format=export_format, execution_id=execution_id,
                   answer_id=answer_id, visualization_id=visualization_id,
                   chart_type=options.get("chart_type") if isinstance(options.get("chart_type"), str) else None,  # type: ignore[arg-type]
                   visualization_ids=tuple(uuid.UUID(str(v)) for v in ids if isinstance(v, str)),  # type: ignore[union-attr]
                   report=ReportOptions.model_validate(options.get("report") or {}))

    @property
    def needs_rows(self) -> bool:
        return self.source_type in ("query_result", "visualization") or (
            self.source_type == "report" and (self.report.include_table or self.report.include_charts))


class ExportSourceLoader:
    def __init__(self, session: AsyncSession, *, settings: Settings, executions: QueryExecutionService,
                 clock: object | None = None) -> None:
        self._session = session
        self._executions = executions
        self._formatting = FormattingPreferencesService(session, settings)
        self._viz_limits = VisualizationLimits.from_settings(settings)

    # ---------------------------------------------------------------------------------------------
    # resolution: which execution an export belongs to (ownership checked here)
    # ---------------------------------------------------------------------------------------------

    async def resolve_execution(self, user: User, target: ExportTarget) -> uuid.UUID:
        if target.source_type == "answer":
            answer = await self._own_answer(user, target.answer_id)
            return answer.execution_id
        if target.visualization_id is not None:
            saved = await self._own_visualization(user, target.visualization_id)
            return saved.execution_id
        assert target.execution_id is not None
        return target.execution_id

    # ---------------------------------------------------------------------------------------------
    # loading
    # ---------------------------------------------------------------------------------------------

    async def load(self, user: User, target: ExportTarget, execution_id: uuid.UUID, caps: Capabilities,
                   *, now: datetime) -> tuple[ExportContent, SQLExecutionRecord]:
        record = await self._own_execution(user, execution_id)
        if record.execution_status != "succeeded":
            raise ExportSourceUnavailableError()
        prefs = await self._formatting.current()
        intent = await self._intent(user, record)
        table = None
        ctx: VisualizationContext | None = None
        if target.needs_rows:
            ctx = await self._delivered(user, record, prefs, intent)
            table = TableContent(
                columns=ctx.table.columns,
                rows=[{c.name: row.get(c.name) for c in ctx.table.columns} for row in ctx.table.rows],
                rows_received=ctx.table.rows_received, truncated=ctx.table.truncated,
                limit_reached=ctx.table.limit_reached, query_row_limit=ctx.table.query_row_limit,
                withheld_columns_count=len(ctx.table.withheld_columns),
            )
        else:
            decision = await self._executions.authorize_access(user, record.id)
            if not decision.allowed:
                raise ExportSourceWithheldError()
            if not decision.export_allowed:
                raise ExportDataNotPermittedError()

        content = ExportContent(
            source_type=target.source_type, export_format=target.export_format, execution_id=record.id,
            title=_TITLES[target.source_type], prefs=prefs, generated_at=now, generated_by=user.full_name,
            executed_at=_aware(record.completed_at) or _aware(record.created_at),
            question=intent.original_question if intent is not None else None, query_hash=record.query_hash,
        )
        kind = target.source_type
        if kind == "query_result":
            content.table = table
        elif kind == "answer":
            answer = await self._own_answer(user, target.answer_id)
            content.answer = _answer(answer)
            content.question = content.answer.original_question or content.question
        elif kind == "visualization":
            assert ctx is not None and table is not None
            content.table = table  # rows for drawing; a chart export prints no result table
            content.chart_rows = table.rows
            content.charts = [await self._chart(user, ctx, target)]
            content.title = content.charts[0].title
            if target.export_format == "png" and content.charts[0].chart_type == ChartType.TABLE:
                raise ExportFormatNotSupportedError("A table view cannot be exported as an image. Use PDF.")
        else:  # report
            await self._report(user, target, content, ctx, table, caps)
        if content.table is not None and kind != "visualization":
            notice = content.table.partial_notice()
            if notice:
                content.notices.append("Partial result. " + notice)
        if content.answer is not None and content.answer.truncated and kind == "answer":
            content.notices.append("Partial result. This answer describes only the rows the query returned.")
        return content, record

    async def _report(self, user: User, target: ExportTarget, content: ExportContent,
                      ctx: VisualizationContext | None, table: TableContent | None, caps: Capabilities) -> None:
        options = target.report
        content.title = "Report"
        if options.include_answer and caps.answers:
            record = await self._own_answer(user, target.answer_id) if target.answer_id else \
                await self._latest_answer(user, content.execution_id)
            if record is not None:
                if record.execution_id != content.execution_id:
                    raise ExportSourceNotFoundError()
                content.answer = _answer(record)
                content.question = content.answer.original_question or content.question
        elif target.answer_id is not None:
            raise ExportPermissionDeniedError()
        if options.include_charts and caps.visualizations and ctx is not None:
            if target.visualization_ids:
                for visualization_id in target.visualization_ids:
                    content.charts.append(await self._saved_chart(user, ctx, visualization_id))
            else:
                content.charts.extend(self._recommended(ctx))
        elif target.visualization_ids:
            raise ExportPermissionDeniedError()
        if content.charts and table is not None:
            content.chart_rows = table.rows
        content.table = table if options.include_table else None
        if not options.include_table and table is not None and not table.complete:
            content.notices.append("Partial result. " + (table.partial_notice() or ""))
        if content.answer is None and not content.charts and content.table is None:
            raise ExportSourceUnavailableError("This report would be empty: include the result table, or generate an "
                                               "answer or chart first.")

    # ---------------------------------------------------------------------------------------------
    # pieces
    # ---------------------------------------------------------------------------------------------

    async def _delivered(self, user: User, record: SQLExecutionRecord, prefs: FormattingPreferences,
                         intent: BusinessIntent | None) -> VisualizationContext:
        result = await self._executions.result(user, record.id)
        if result.delivery == Delivery.EXPIRED:
            raise ExportResultExpiredError()
        if result.delivery == Delivery.WITHHELD:
            raise ExportSourceWithheldError()
        if result.delivery != Delivery.DELIVERED:
            raise ExportSourceUnavailableError()
        if not result.can_export:
            raise ExportDataNotPermittedError()
        metadata = await self._executions.stored_metadata(record.id)
        try:
            check_integrity(result, metadata_row_count=metadata.row_count if metadata else None,
                            metadata_columns=metadata.columns if metadata else None)
        except ResultIntegrityError:
            raise ExportIntegrityError() from None
        table = build_table(result, withheld_columns=list(metadata.withheld_columns) if metadata else [])
        classify_columns(table, intent)
        return VisualizationContext(table=table, prefs=prefs, intent=intent, export_allowed=True,
                                    data_as_of=_aware(record.completed_at) or _aware(record.created_at))

    async def _chart(self, user: User, ctx: VisualizationContext, target: ExportTarget) -> VisualizationConfig:
        if target.visualization_id is not None:
            return await self._saved_chart(user, ctx, target.visualization_id)
        configs = self._generated(ctx)
        if target.chart_type is not None:
            match = next((c for c in configs if c.chart_type.value == target.chart_type), None)
        else:
            match = next((c for c in configs if c.chart_type not in (ChartType.TABLE, ChartType.KPI)), None) or \
                (configs[0] if configs else None)
        if match is None:
            raise ExportSourceUnavailableError("There is no chart of that type for this result.")
        return match

    async def _saved_chart(self, user: User, ctx: VisualizationContext,
                           visualization_id: uuid.UUID) -> VisualizationConfig:
        saved = await self._own_visualization(user, visualization_id)
        if saved.execution_id != ctx.execution_id:
            raise ExportSourceNotFoundError()
        try:
            config = parse_config(saved.config)
            validate_config(config, ctx, self._viz_limits)  # still fits the current, re-authorized result
        except (ValidationError, VisualizationConfigError):
            raise ExportSourceUnavailableError("This saved chart no longer fits its result. Open and save it "
                                               "again.") from None
        return config

    def _generated(self, ctx: VisualizationContext) -> list[VisualizationConfig]:
        generator = VisualizationGenerator(ctx, self._viz_limits, now=datetime.now(UTC))
        valid = []
        for config in generator.generate():
            try:
                validate_config(config, ctx, self._viz_limits)
            except VisualizationConfigError:
                continue
            valid.append(config)
        return valid

    def _recommended(self, ctx: VisualizationContext) -> list[VisualizationConfig]:
        configs = self._generated(ctx)
        picked = [c for c in configs if c.chart_type == ChartType.KPI][:1]
        picked += [c for c in configs if c.metadata.primary and c.chart_type not in (ChartType.TABLE, ChartType.KPI)][:1]
        return picked

    async def _own_execution(self, user: User, execution_id: uuid.UUID) -> SQLExecutionRecord:
        try:
            return await self._executions.own_record(user, execution_id)
        except ExecutionNotFoundError:
            raise ExportSourceNotFoundError() from None

    async def _own_answer(self, user: User, answer_id: uuid.UUID | None) -> AIAnswerRecord:
        record = await self._session.get(AIAnswerRecord, answer_id) if answer_id else None
        if record is None or record.user_id != user.id:
            raise ExportSourceNotFoundError()
        return record

    async def _latest_answer(self, user: User, execution_id: uuid.UUID) -> AIAnswerRecord | None:
        result = await self._session.execute(
            select(AIAnswerRecord).where(AIAnswerRecord.execution_id == execution_id,
                                         AIAnswerRecord.user_id == user.id)
            .order_by(AIAnswerRecord.created_at.desc(), AIAnswerRecord.id).limit(1))
        return result.scalar_one_or_none()

    async def _own_visualization(self, user: User, visualization_id: uuid.UUID) -> AIVisualization:
        record = await self._session.get(AIVisualization, visualization_id, populate_existing=True)
        if record is None or record.user_id != user.id:
            raise ExportSourceNotFoundError()
        return record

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


def _answer(record: AIAnswerRecord) -> BusinessAnswer:
    try:
        return BusinessAnswer.model_validate(record.answer_content)
    except ValidationError:
        raise ExportSourceUnavailableError("The stored answer can no longer be read. Generate it again.") from None


def _aware(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    return value if value.tzinfo else value.replace(tzinfo=UTC)
