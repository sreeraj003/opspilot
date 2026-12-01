"""Builders for Module 15 unit tests: real result structures with deterministic values, no database."""

from datetime import UTC, datetime
from typing import Any

from app.ai.answers.formatters.values import FormattingPreferences
from app.ai.answers.services.result_context import build_table, classify_columns
from app.ai.query_execution.schemas.result import QueryExecutionResult
from app.ai.understanding.schemas.intent import BusinessIntent
from app.ai.visualizations.generators.config_generator import VisualizationGenerator
from app.ai.visualizations.policies.limits import VisualizationLimits
from app.ai.visualizations.schemas.config import VisualizationConfig
from app.ai.visualizations.services.context import VisualizationContext
from tests.answers.helpers import intent, result  # noqa: F401  (re-exported builders)

PREFS = FormattingPreferences(locale="en-US", currency="USD", timezone="UTC")
LIMITS = VisualizationLimits()
NOW = datetime(2026, 11, 30, 12, 0, tzinfo=UTC)

REGION = [{"name": "region", "column": {"table": "sales.customers", "column": "region"}}]
MONTH = [{"name": "month", "column": {"table": "sales.orders", "column": "placed_at"}, "time_granularity": "month"}]

MONTHLY_ROWS = [{"month": "2026-08", "revenue": "118000"}, {"month": "2026-09", "revenue": "121500.50"},
                {"month": "2026-10", "revenue": "125000.10"}, {"month": "2026-11", "revenue": "142000"}]
REGION_ROWS = [{"region": "Kerala", "revenue": "125000.5"}, {"region": "Goa", "revenue": "42000"},
               {"region": "Delhi", "revenue": "18000"}]


def context(res: QueryExecutionResult, business_intent: BusinessIntent | None = None,
            prefs: FormattingPreferences = PREFS) -> VisualizationContext:
    table = build_table(res)
    classify_columns(table, business_intent)
    return VisualizationContext(table=table, prefs=prefs, intent=business_intent)


def monthly(rows: list[dict[str, Any]] | None = None, **kwargs: Any) -> VisualizationContext:
    return context(result([("month", "string"), ("revenue", "decimal")], rows or MONTHLY_ROWS, **kwargs), intent())


def regional(rows: list[dict[str, Any]] | None = None, intent_type: str = "ranking", **kwargs: Any) -> VisualizationContext:
    return context(result([("region", "string"), ("revenue", "decimal")], rows or REGION_ROWS, **kwargs),
                   intent(intent_type, dimensions=REGION, question="Revenue by region"))


def generate(ctx: VisualizationContext, limits: VisualizationLimits = LIMITS) -> list[VisualizationConfig]:
    return VisualizationGenerator(ctx, limits, now=NOW).generate()


def generator(ctx: VisualizationContext, limits: VisualizationLimits = LIMITS) -> VisualizationGenerator:
    return VisualizationGenerator(ctx, limits, now=NOW)
