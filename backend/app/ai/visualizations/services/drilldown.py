"""Drill-down: a chart selection becomes a new, validated business intent (Module 15).

A click on a chart point is never a database request. It is turned into a new
``BusinessIntent`` that the user then sends through the whole pipeline again:
SQL generation (Module 10), the SQL security guard and a fresh approval
(Module 11), execution (Module 12). Nothing from the earlier execution's
approval is reused.

The new intent is built deterministically from the stored intent of the source
execution:

* the selected value must be a non-null value of a time or category column of
  the delivered result, and the column must correspond to one of the intent's
  dimensions;
* a period (``2026-11``, ``2026-Q3``, ``2026``, a date, an ISO week) becomes the
  intent's time range on that dimension's date column, resolved in the
  business timezone; a category becomes an ``equals`` filter on the
  dimension's registered column;
* an optional breakdown is one of the registered, permitted, non-sensitive
  text columns of the intent's tables (or tables related to them);
* the whole intent is re-validated by its strict model and re-authorized with
  the user's *current* permissions before it is stored.
"""

import re
import uuid
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal
from typing import Any

from app.ai.answers.services.result_context import ColumnRole, ResultColumn, humanize, norm
from app.ai.understanding.normalizers.time_resolver import TimeResolutionError, TimeResolver
from app.ai.understanding.schemas.intent import (
    AggregationSpec,
    BusinessIntent,
    DimensionRequest,
    FieldReference,
    FilterOperator,
    FilterValueType,
    IntentFilter,
    IntentType,
    PermissionContext,
    SortDirection,
    SortSpec,
    TablePermission,
    TimeContext,
    TimeExpressionKind,
    TimeGranularity,
    TimeRange,
)
from app.ai.understanding.services.permission_view import PermissionView
from app.ai.understanding.services.schema_context import SchemaContext
from app.ai.understanding.validators.safety import executable_content_problem

MAX_BREAKDOWNS = 25
NOTICE = ("A drill-down is a new question. Its SQL is generated, checked by the security guard and approved again "
          "before it runs; nothing from the earlier query's approval is reused.")


class DrillDownError(ValueError):
    """``code`` is one of ``invalid_selection``, ``not_supported``; the message is safe to show."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


@dataclass(frozen=True, slots=True)
class Selection:
    column: ResultColumn
    value: Any
    text: str
    kind: str  # "time" or "category"
    dimension: DimensionRequest | None
    label: str
    period: tuple[TimeExpressionKind, dict[str, Any]] | None = None


@dataclass(frozen=True, slots=True)
class Breakdown:
    id: str
    label: str
    ref: FieldReference


# --- the selection ------------------------------------------------------------------------------------------


def _same(cell: Any, value: Any) -> bool:
    if cell is None or isinstance(cell, bool) != isinstance(value, bool):
        return False
    if isinstance(cell, bool):
        return cell is value
    try:
        if isinstance(value, (int, float)) or isinstance(cell, (int, float)):
            return Decimal(str(cell)) == Decimal(str(value))
    except ArithmeticError:
        return False
    return str(cell) == str(value)


def select(intent: BusinessIntent, column: ResultColumn | None, cells: list[Any], value: Any,
           resolver: TimeResolver) -> Selection:
    if column is None:
        raise DrillDownError("invalid_selection", "The selected column is not in this result.")
    if column.role not in (ColumnRole.TIME, ColumnRole.CATEGORY):
        raise DrillDownError("invalid_selection", "Only a category or a period of the chart can be drilled into.")
    match = next((cell for cell in cells if _same(cell, value)), None)
    if match is None:
        raise DrillDownError("invalid_selection", "The selected value does not occur in this result.")
    text = "true" if match is True else "false" if match is False else str(match)
    problem = executable_content_problem(text)
    if problem is not None or len(text) > 200:
        raise DrillDownError("invalid_selection", "The selected value cannot be used in a question.")
    dimension = _dimension(intent, column)
    if column.role == ColumnRole.TIME:
        period = _period(match, dimension.time_granularity if dimension else intent.time.time_granularity)
        if period is None or (dimension is None and intent.time.date_column is None):
            raise DrillDownError("not_supported", "This period cannot be turned into a date range.")
        try:
            resolved = resolver.resolve(period[0], **period[1])
        except TimeResolutionError:
            raise DrillDownError("not_supported", "This period cannot be turned into a date range.") from None
        return Selection(column, match, text, "time", dimension, resolved.period.label, period)
    if dimension is None:
        raise DrillDownError("not_supported", "The selected column does not match a grouping of the original question.")
    return Selection(column, match, text, "category", dimension, f"{dimension.name} {text}")


def _dimension(intent: BusinessIntent, column: ResultColumn) -> DimensionRequest | None:
    n = norm(column.name)
    for dimension in intent.requested_dimensions:
        if n in {norm(dimension.name), norm(dimension.column.column)}:
            return dimension
    wanted_time = column.role == ColumnRole.TIME
    candidates = [d for d in intent.requested_dimensions if (d.time_granularity is not None) == wanted_time]
    return candidates[0] if len(candidates) == 1 else None


_MONTH_RE = re.compile(r"^(\d{4})[-/](0[1-9]|1[0-2])$")
_QUARTER_RE = re.compile(r"^(\d{4})-?[Qq]([1-4])$")
_WEEK_RE = re.compile(r"^(\d{4})-?W(0[1-9]|[1-4]\d|5[0-3])$")
_YEAR_RE = re.compile(r"^(\d{4})$")
_DATE_RE = re.compile(r"^(\d{4}-\d{2}-\d{2})")


def _period(value: Any, granularity: TimeGranularity | None) -> tuple[TimeExpressionKind, dict[str, Any]] | None:
    k = TimeExpressionKind
    if isinstance(value, int) and not isinstance(value, bool) and 1900 <= value <= 2200:
        return k.CALENDAR_YEAR, {"year": value}
    text = str(value).strip()
    if m := _MONTH_RE.match(text):
        return k.CALENDAR_MONTH, {"year": int(m.group(1)), "month": int(m.group(2))}
    if m := _QUARTER_RE.match(text):
        return k.CALENDAR_QUARTER, {"year": int(m.group(1)), "quarter": int(m.group(2))}
    if m := _WEEK_RE.match(text):
        start = date.fromisocalendar(int(m.group(1)), int(m.group(2)), 1)
        return k.EXPLICIT_RANGE, {"start_date": start, "end_date": start + timedelta(days=6)}
    if m := _YEAR_RE.match(text):
        return k.CALENDAR_YEAR, {"year": int(m.group(1))}
    if m := _DATE_RE.match(text):
        try:
            day = date.fromisoformat(m.group(1))
        except ValueError:
            return None
        if granularity == TimeGranularity.MONTH:
            return k.CALENDAR_MONTH, {"year": day.year, "month": day.month}
        if granularity == TimeGranularity.QUARTER:
            return k.CALENDAR_QUARTER, {"year": day.year, "quarter": (day.month - 1) // 3 + 1}
        if granularity == TimeGranularity.YEAR:
            return k.CALENDAR_YEAR, {"year": day.year}
        if granularity == TimeGranularity.WEEK:
            start = day - timedelta(days=day.weekday())
            return k.EXPLICIT_RANGE, {"start_date": start, "end_date": start + timedelta(days=6)}
        return k.EXPLICIT_RANGE, {"start_date": day, "end_date": day}
    return None


def intent_tables(intent: BusinessIntent) -> list[str]:
    """The intent's candidate tables plus the tables its metrics, dimensions, filters and date column use."""
    refs = [m.column for m in intent.requested_metrics if m.column] + [d.column for d in intent.requested_dimensions]
    refs += [c for m in intent.requested_metrics for c in m.source_columns]
    refs += [f.field for f in intent.filters] + [a.column for a in intent.requested_attributes]
    if intent.time.date_column is not None:
        refs.append(intent.time.date_column)
    return list(dict.fromkeys([*intent.candidate_tables, *(r.table for r in refs)]))


# --- breakdowns ---------------------------------------------------------------------------------------------


def breakdown_options(intent: BusinessIntent, schema: SchemaContext, permissions: PermissionView,
                      selection: Selection) -> list[Breakdown]:
    """Registered, permitted, non-sensitive text columns of the intent's tables and their related tables."""
    tables = [t for t in intent_tables(intent) if schema.table(t) is not None]
    names = list(dict.fromkeys([*(schema.table(t).qualified for t in tables),  # type: ignore[union-attr]
                                *sorted(schema.related_tables(tables))]))
    used = {(d.column.table.lower(), d.column.column.lower()) for d in intent.requested_dimensions}
    used |= {(f.field.table.lower(), f.field.column.lower()) for f in intent.filters}
    if selection.dimension is not None:
        used.add((selection.dimension.column.table.lower(), selection.dimension.column.column.lower()))
    options: list[Breakdown] = []
    multiple = len(names) > 1
    for qualified in names:
        table = schema.table(qualified)
        if table is None or not permissions.table_allowed(table.qualified):
            continue
        for column in permissions.visible_columns(table):
            if column.category not in ("string", "boolean") or column.is_sensitive or column.is_primary_key \
                    or column.is_foreign_key or (table.qualified.lower(), column.name.lower()) in used:
                continue
            label = humanize(column.name) + (f" ({humanize(table.table_name).lower()})" if multiple else "")
            options.append(Breakdown(f"{table.qualified}.{column.name}", label,
                                     FieldReference(table=table.qualified, column=column.name)))
            if len(options) >= MAX_BREAKDOWNS:
                return options
    return options


# --- the new intent -----------------------------------------------------------------------------------------


def question_for(intent: BusinessIntent, selection: Selection, breakdown: Breakdown | None) -> str:
    metrics = ", ".join(m.name for m in intent.requested_metrics) or "the records"
    by = f" by {breakdown.label.split(' (')[0].lower()}" if breakdown else ""
    return f"Show {metrics}{by} for {selection.label}"


def build_intent(intent: BusinessIntent, selection: Selection, breakdown: Breakdown | None, *,
                 schema: SchemaContext, permissions: PermissionView, resolver: TimeResolver,
                 intent_id: uuid.UUID) -> BusinessIntent:
    """The drill-down intent (validated by the strict model; authorization is checked by the caller)."""
    dimensions = [d for d in intent.requested_dimensions if d is not selection.dimension]
    filters = list(intent.filters)
    time = intent.time.model_copy(deep=True)
    column_names = set(intent.candidate_columns)
    tables = intent_tables(intent)

    if selection.kind == "time":
        assert selection.period is not None
        kind, parts = selection.period
        resolved = resolver.resolve(kind, **parts)
        period = resolved.period
        date_column = selection.dimension.column if selection.dimension else intent.time.date_column
        time = TimeContext(
            time_range=TimeRange(
                expression=period.label, kind=kind, quantity=None, timezone=resolver.timezone,
                is_rolling=False, is_partial=resolved.is_partial, label=period.label, start_date=period.start,
                end_date=period.end, start_at=resolver.instant(period.start), end_at=resolver.instant(period.end),
            ),
            comparison_period=None, time_granularity=None, date_column=date_column,
        )
        if date_column is not None:
            column_names.add(date_column.qualified)
    else:
        assert selection.dimension is not None
        field = selection.dimension.column
        info = schema.column(field.table, field.column)
        if info is None:
            raise DrillDownError("not_supported", "The grouping column is no longer registered.")
        value, value_type = _filter_value(selection.value, info.category)
        filters = [f for f in filters if f.field != field]
        filters.append(IntentFilter(field=field, operator=FilterOperator.EQUALS, value=value, value_type=value_type))
        column_names.add(field.qualified)

    if breakdown is not None:
        dimensions.append(DimensionRequest(name=breakdown.label.split(" (")[0], column=breakdown.ref))
        column_names.add(breakdown.ref.qualified)
        if breakdown.ref.table not in tables:
            tables.append(breakdown.ref.table)

    if any(d.time_granularity is not None for d in dimensions):
        intent_type = IntentType.TREND_ANALYSIS
    elif dimensions:
        intent_type = intent.intent_type if intent.intent_type in (IntentType.RANKING, IntentType.DISTRIBUTION) \
            else IntentType.AGGREGATION
    else:
        intent_type = IntentType.METRIC_LOOKUP if intent.requested_metrics else IntentType.FILTERING
    metric_names = {m.name.lower() for m in intent.requested_metrics}
    sorting = [s for s in intent.aggregation.sorting if s.target.lower() in metric_names] if dimensions else []
    if dimensions and not sorting and intent.requested_metrics and intent_type != IntentType.TREND_ANALYSIS:
        sorting = [SortSpec(target=intent.requested_metrics[0].name, direction=SortDirection.DESC)]

    question = question_for(intent, selection, breakdown)
    table_permissions = [
        TablePermission(table=t, operations=permissions.operations(t), row_filter=permissions.row_filter(t),
                        allow_export=permissions.export_allowed(t))
        for t in tables
    ]
    body = intent.model_dump(mode="json")
    body.update({
        "intent_id": str(intent_id),
        "original_question": question,
        "normalized_question": question.lower(),
        "intent_type": intent_type.value,
        "requires_clarification": False,
        "schema_version": schema.schema_version,
        "requested_dimensions": [d.model_dump(mode="json") for d in dimensions],
        "candidate_tables": tables,
        "candidate_columns": sorted(column_names, key=str.lower),
        "filters": [f.model_dump(mode="json") for f in filters],
        "time": time.model_dump(mode="json"),
        "aggregation": AggregationSpec(
            aggregation_type=intent.aggregation.aggregation_type,
            grouping_dimensions=[d.name for d in dimensions],
            sorting=sorting,
            limit=intent.aggregation.limit if dimensions else None,
        ).model_dump(mode="json"),
        "assumptions": [*intent.assumptions[:5], "Follow-up from a chart selection on an earlier result."],
        "ambiguities": [],
        "clarification_question": None,
        "permission_context": PermissionContext(
            status="allowed", policy_revision=permissions.policy_revision, tables=table_permissions,
            export_allowed=bool(table_permissions) and all(t.allow_export for t in table_permissions),
            row_level_restrictions=any(t.row_filter is not None for t in table_permissions),
        ).model_dump(mode="json"),
    })
    return BusinessIntent.model_validate(body)


def _filter_value(value: Any, category: str) -> tuple[Any, FilterValueType]:
    if category == "boolean":
        if isinstance(value, bool):
            return value, FilterValueType.BOOLEAN
        raise DrillDownError("not_supported", "The selected value does not fit the grouping column.")
    if category == "number":
        try:
            number = Decimal(str(value))
        except ArithmeticError:
            raise DrillDownError("not_supported", "The selected value does not fit the grouping column.") from None
        return (int(number) if number == number.to_integral_value() else float(number)), FilterValueType.NUMBER
    if category in ("date", "datetime"):
        raise DrillDownError("not_supported", "Dates are drilled into as periods, not single values.")
    return str(value), FilterValueType.STRING
