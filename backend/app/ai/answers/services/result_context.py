"""The actual query result, as the answer layer sees it (Module 13).

``ResultTable`` is built only from a Module 12 ``QueryExecutionResult`` that the
server itself delivered to its requesting user (``delivery == "delivered"``),
never from client data. ``check_integrity`` refuses results whose rows and
metadata disagree; ``classify_columns`` decides each column's role
(measure, time, category, identifier, unsupported) and how its values are
formatted, using the column's normalised type, its name and the originating
business intent.
"""

import hashlib
import json
import re
from dataclasses import dataclass, field
from decimal import Decimal
from enum import StrEnum
from typing import Any

from app.ai.answers.formatters.values import FormattingType
from app.ai.answers.services.calculations import to_decimal
from app.ai.query_execution.schemas.result import QueryExecutionResult
from app.ai.understanding.schemas.intent import AggregationType, BusinessIntent


class ColumnRole(StrEnum):
    MEASURE = "measure"
    TIME = "time"
    CATEGORY = "category"
    IDENTIFIER = "identifier"
    UNSUPPORTED = "unsupported"


NUMERIC_TYPES = frozenset({"integer", "decimal", "float"})
UNSUPPORTED_TYPES = frozenset({"json", "unknown"})

_TIME_NAMES = frozenset({"date", "day", "week", "month", "quarter", "year", "period", "time", "datetime", "timestamp",
                         "month_start", "week_start", "order_date", "created_at", "placed_at"})
_TIME_SUFFIXES = ("_date", "_day", "_week", "_month", "_quarter", "_year", "_period", "_at")
# Period labels: 2026, 2026-10, 2026-10-01, 2026-Q3, 2026-W07, 2026/10.
_PERIOD_RE = re.compile(r"^\d{4}([-/](0[1-9]|1[0-2])([-/](0[1-9]|[12]\d|3[01]))?|-?[Qq][1-4]|-?W(0[1-9]|[1-4]\d|5[0-3]))?$")
_DATE_PREFIX_RE = re.compile(r"^\d{4}-\d{2}-\d{2}")
_CURRENCY_WORDS = ("revenue", "sales", "amount", "price", "cost", "profit", "income", "spend", "expense", "salary",
                   "payment", "gmv", "turnover", "earnings", "invoice", "billing", "fee")
_COUNT_WORDS = ("count", "number_of", "num_", "quantity", "qty", "orders", "customers", "units")


def norm(text: str | None) -> str:
    return re.sub(r"[^a-z0-9]+", "_", (text or "").lower()).strip("_")


def humanize(name: str) -> str:
    text = re.sub(r"[_\s]+", " ", name).strip()
    return text[:1].upper() + text[1:] if text else name


class ResultIntegrityError(Exception):
    """The delivered result is internally inconsistent; it cannot be used as a data source."""

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


@dataclass(slots=True)
class ResultColumn:
    name: str
    data_type: str
    nullable: bool
    role: ColumnRole = ColumnRole.CATEGORY
    formatting: FormattingType = FormattingType.TEXT
    display_name: str = ""
    # The intent metric this column answers, when it can be matched.
    metric_name: str | None = None
    aggregation: AggregationType | None = None
    is_currency: bool = False


@dataclass(slots=True)
class ResultTable:
    execution_id: Any
    columns: list[ResultColumn]
    rows: list[dict[str, Any]]
    row_count: int
    rows_received: int | None
    truncated: bool
    truncation_reasons: list[str]
    limit_reached: bool
    query_row_limit: int | None
    withheld_columns: list[str] = field(default_factory=list)
    _numbers: dict[str, list[Decimal | None]] = field(default_factory=dict)

    @property
    def complete(self) -> bool:
        """True when the result holds every row the query produced (no truncation, query limit not reached)."""
        return not self.truncated and not self.limit_reached

    def column(self, name: str) -> ResultColumn | None:
        return next((c for c in self.columns if c.name == name), None)

    def by_role(self, role: ColumnRole) -> list[ResultColumn]:
        return [c for c in self.columns if c.role == role]

    def numbers(self, name: str) -> list[Decimal | None]:
        if name not in self._numbers:
            self._numbers[name] = [to_decimal(row.get(name)) for row in self.rows]
        return self._numbers[name]

    def labels(self, name: str) -> list[str]:
        return [label_text(row.get(name)) for row in self.rows]

    def content_hash(self) -> str:
        """SHA-256 of the columns and rows the answer was generated from (stored instead of the rows)."""
        body = json.dumps({"columns": [[c.name, c.data_type] for c in self.columns], "rows": self.rows},
                          sort_keys=True, separators=(",", ":"), ensure_ascii=False, default=str)
        return hashlib.sha256(body.encode("utf-8")).hexdigest()


def label_text(value: Any) -> str:
    if value is None:
        return "(no value)"
    if isinstance(value, bool):
        return "true" if value else "false"
    text = str(value)
    return text if len(text) <= 120 else text[:117] + "..."


def check_integrity(result: QueryExecutionResult, *, metadata_row_count: int | None,
                    metadata_columns: list[dict[str, Any]] | None) -> None:
    """Rows, columns and counts must agree with the stored metadata; otherwise the result is not trusted."""
    if result.status.value != "succeeded":
        raise ResultIntegrityError("execution_not_succeeded")
    if metadata_columns is None or metadata_row_count is None:
        raise ResultIntegrityError("metadata_missing")
    names = [c.name for c in result.columns]
    if len(set(names)) != len(names):
        raise ResultIntegrityError("duplicate_columns")
    if names != [str(c.get("name")) for c in metadata_columns]:
        raise ResultIntegrityError("columns_mismatch")
    if len(result.rows) != metadata_row_count or result.row_count != len(result.rows):
        raise ResultIntegrityError("row_count_mismatch")
    if result.rows_returned is not None and result.rows_returned != len(result.rows):
        raise ResultIntegrityError("row_count_mismatch")
    expected = set(names)
    for row in result.rows:
        if not isinstance(row, dict) or set(row) != expected:
            raise ResultIntegrityError("row_shape_mismatch")
    for column in result.columns:
        if column.data_type in NUMERIC_TYPES:
            for row in result.rows:
                value = row[column.name]
                if value is not None and to_decimal(value) is None:
                    raise ResultIntegrityError("value_type_mismatch")
        if not column.nullable and any(row[column.name] is None for row in result.rows):
            raise ResultIntegrityError("nullability_mismatch")


def _is_time_name(name: str) -> bool:
    n = norm(name)
    return n in _TIME_NAMES or n.endswith(_TIME_SUFFIXES)


def _values_are_periods(values: list[Any]) -> bool:
    present = [v for v in values if v is not None]
    if not present:
        return False
    return all(isinstance(v, str) and (bool(_PERIOD_RE.match(v.strip())) or bool(_DATE_PREFIX_RE.match(v)))
               for v in present)


def period_key(value: Any) -> tuple[int, ...]:
    """A sort key for a period label (numbers in order of appearance: 2026-10 -> (2026, 10))."""
    if value is None:
        return (10**9,)
    if isinstance(value, int) and not isinstance(value, bool):
        return (value,)
    return tuple(int(part) for part in re.findall(r"\d+", str(value))[:6]) or (10**9,)


def build_table(result: QueryExecutionResult, *, withheld_columns: list[str] | None = None) -> ResultTable:
    columns = [ResultColumn(name=c.name, data_type=c.data_type, nullable=c.nullable) for c in result.columns]
    return ResultTable(
        execution_id=result.execution_id, columns=columns, rows=[dict(r) for r in result.rows],
        row_count=len(result.rows), rows_received=result.rows_received, truncated=result.truncated,
        truncation_reasons=list(result.truncation_reasons), limit_reached=result.limit_reached,
        query_row_limit=result.query_row_limit, withheld_columns=list(withheld_columns or []),
    )


def classify_columns(table: ResultTable, intent: BusinessIntent | None) -> None:
    """Assign roles, formatting and intent metric names in place."""
    time_dimension_names: set[str] = set()
    dimension_names: set[str] = set()
    if intent is not None:
        for dimension in intent.requested_dimensions:
            names = {norm(dimension.name), norm(dimension.column.column)}
            dimension_names |= names
            if dimension.time_granularity is not None:
                time_dimension_names |= names
        if intent.time.date_column is not None:
            time_dimension_names.add(norm(intent.time.date_column.column))

    for column in table.columns:
        n = norm(column.name)
        values = [row.get(column.name) for row in table.rows]
        column.display_name = humanize(column.name)
        if column.data_type in UNSUPPORTED_TYPES:
            column.role = ColumnRole.UNSUPPORTED
        elif column.data_type in ("date", "datetime"):
            column.role = ColumnRole.TIME
            column.formatting = FormattingType.DATE if column.data_type == "date" else FormattingType.DATETIME
        elif column.data_type in NUMERIC_TYPES:
            if n in time_dimension_names or (n in {"year", "month", "quarter", "week", "day"}):
                column.role = ColumnRole.TIME
                column.formatting = FormattingType.TEXT
            elif n == "id" or n.endswith("_id") or (n in dimension_names and n not in time_dimension_names):
                column.role = ColumnRole.IDENTIFIER if (n == "id" or n.endswith("_id")) else ColumnRole.CATEGORY
                column.formatting = FormattingType.TEXT
            else:
                column.role = ColumnRole.MEASURE
                column.formatting = FormattingType.INTEGER if column.data_type == "integer" else FormattingType.DECIMAL
        elif column.data_type == "string" and (
            n in time_dimension_names or (_is_time_name(column.name) and _values_are_periods(values))
            or (n in dimension_names and _values_are_periods(values) and _is_time_name(column.name))
        ):
            column.role = ColumnRole.TIME
            column.formatting = FormattingType.TEXT
        elif column.data_type == "null":
            column.role = ColumnRole.UNSUPPORTED
        else:
            column.role = ColumnRole.CATEGORY
            column.formatting = FormattingType.TEXT

    _match_metrics(table, intent)

    for column in table.by_role(ColumnRole.MEASURE):
        n = norm(column.name)
        names = n + "_" + norm(column.metric_name)
        if column.aggregation in (AggregationType.COUNT, AggregationType.COUNT_DISTINCT) or (
            column.data_type == "integer" and any(word in names for word in _COUNT_WORDS)
        ):
            column.formatting = FormattingType.COUNT
        elif any(word in names for word in _CURRENCY_WORDS):
            column.formatting = FormattingType.CURRENCY
            column.is_currency = True


def _match_metrics(table: ResultTable, intent: BusinessIntent | None) -> None:
    if intent is None:
        return
    measures = table.by_role(ColumnRole.MEASURE)
    unmatched = list(intent.requested_metrics)
    for column in measures:
        n = norm(column.name)
        for metric in list(unmatched):
            candidates = {norm(metric.name), norm(metric.term_name)}
            if metric.column is not None:
                candidates.add(norm(metric.column.column))
            if n in candidates - {""}:
                column.metric_name, column.aggregation = metric.name, metric.aggregation
                unmatched.remove(metric)
                break
    remaining = [c for c in measures if c.metric_name is None]
    if remaining and unmatched and len(remaining) == len(unmatched):
        for column, metric in zip(remaining, unmatched, strict=True):
            column.metric_name, column.aggregation = metric.name, metric.aggregation
