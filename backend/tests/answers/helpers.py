"""Builders for Module 13 unit tests: results, intents and model replies without a database or provider."""

import json
import uuid
from datetime import UTC, datetime
from typing import Any

from app.ai.answers.formatters.values import FormattingPreferences
from app.ai.answers.insights.engine import InsightBundle, build_insights
from app.ai.answers.schemas.llm_output import LLMAnswerOutput
from app.ai.answers.services.result_context import ResultTable, build_table, classify_columns
from app.ai.answers.validators.claims import FactualClaimValidator, ValidatedAnswer
from app.ai.answers.validators.sufficiency import Assessment, assess
from app.ai.query_execution.policies.failures import ExecutionStatus
from app.ai.query_execution.schemas.result import Delivery, QueryExecutionResult, ResultColumnView
from app.ai.understanding.schemas.intent import BusinessIntent

PREFS = FormattingPreferences(locale="en-US", currency="USD", timezone="UTC")


def result(columns: list[tuple[str, str]], rows: list[dict[str, Any]], *, truncated: bool = False,
           limit_reached: bool = False, rows_received: int | None = None, nullable: bool = True) -> QueryExecutionResult:
    return QueryExecutionResult(
        execution_id=uuid.uuid4(), approval_id=uuid.uuid4(), generation_id=uuid.uuid4(),
        status=ExecutionStatus.SUCCEEDED, outcome_known=True, created_at=datetime.now(UTC), rows_returned=len(rows),
        truncated=truncated, delivery=Delivery.DELIVERED,
        columns=[ResultColumnView(name=n, data_type=t, nullable=nullable) for n, t in columns],  # type: ignore[arg-type]
        rows=rows, row_count=len(rows), rows_received=rows_received if rows_received is not None else len(rows),
        truncation_reasons=["row_limit"] if truncated else [], limit_reached=limit_reached,
        query_row_limit=len(rows) if limit_reached else None,
    )


def intent(intent_type: str = "trend_analysis", *, metrics: list[dict[str, Any]] | None = None,
           dimensions: list[dict[str, Any]] | None = None, comparison: bool = False,
           question: str = "How did revenue change by month?") -> BusinessIntent:
    body: dict[str, Any] = {
        "intent_id": str(uuid.uuid4()), "original_question": question, "normalized_question": question.lower(),
        "intent_type": intent_type, "confidence": 0.9, "requires_clarification": False,
        "schema_source_id": str(uuid.uuid4()), "schema_version": 1,
        "requested_metrics": metrics if metrics is not None else [
            {"name": "revenue", "column": {"table": "sales.orders", "column": "total_amount"}, "aggregation": "sum",
             "definition_source": "schema_column"}],
        "requested_dimensions": dimensions if dimensions is not None else [
            {"name": "month", "column": {"table": "sales.orders", "column": "placed_at"}, "time_granularity": "month"}],
        "permission_context": {"status": "allowed", "policy_revision": 1},
    }
    if comparison:
        body["time"] = {"comparison_period": {
            "label": "previous month", "start_date": "2026-10-01", "end_date": "2026-11-01",
            "start_at": "2026-10-01T00:00:00+00:00", "end_at": "2026-11-01T00:00:00+00:00", "kind": "previous_period"}}
    return BusinessIntent.model_validate(body)


def analyse(res: QueryExecutionResult, business_intent: BusinessIntent | None = None,
            prefs: FormattingPreferences = PREFS) -> tuple[ResultTable, Assessment, InsightBundle]:
    table = build_table(res)
    classify_columns(table, business_intent)
    assessment = assess(table, business_intent)
    return table, assessment, build_insights(table, assessment, prefs, business_intent)


def validator(res: QueryExecutionResult, business_intent: BusinessIntent | None = None,
              prefs: FormattingPreferences = PREFS, withheld: list[str] | None = None
              ) -> tuple[FactualClaimValidator, InsightBundle]:
    table, assessment, bundle = analyse(res, business_intent, prefs)
    table.withheld_columns = withheld or []
    limitations = {item.code for item in [*assessment.limitations, *bundle.limitations]}
    names = [m.name for m in business_intent.requested_metrics] if business_intent else []
    return FactualClaimValidator(table, assessment, bundle, prefs, metric_names=names,
                                 limitation_codes=limitations), bundle


def output(direct: str, summary: str | None = None, findings: list[dict[str, Any]] | None = None,
           caveats: list[str] | None = None) -> LLMAnswerOutput:
    return LLMAnswerOutput.model_validate({
        "direct_answer": direct, "summary": summary or direct, "key_findings": findings or [], "caveats": caveats or []})


def check(res: QueryExecutionResult, direct: str, business_intent: BusinessIntent | None = None, **kwargs: Any
          ) -> ValidatedAnswer:
    v, _ = validator(res, business_intent)
    return v.validate(output(direct, **kwargs))


def reply_json(direct: str, summary: str | None = None, findings: list[dict[str, Any]] | None = None,
               caveats: list[str] | None = None, status: str = "answered") -> str:
    return json.dumps({"status": status, "direct_answer": direct, "summary": summary or direct,
                       "key_findings": findings or [], "caveats": caveats or []})


MONTHLY = [("month", "string"), ("revenue", "decimal")]
