"""Result sufficiency and limitations (Module 13).

Before any explanation is generated, the backend decides what the result can
support and which limitations must be stated. Every message here is written
by the backend; none of it comes from the model.

* An empty result answers "no matching records" and is never read as zero.
* A truncated result, or one that reached the query's own row limit, is
  incomplete: totals, rankings and shares cover the returned rows only.
* Missing expected columns, null metric values, unsupported data types,
  incomplete comparison periods and partial periods are reported.
"""

from dataclasses import dataclass, field
from enum import StrEnum

from app.ai.answers.schemas.answer import DataLimitation, LimitationCode
from app.ai.answers.services.result_context import ColumnRole, ResultTable, norm, period_key
from app.ai.understanding.schemas.intent import BusinessIntent, IntentType


class ResultShape(StrEnum):
    EMPTY = "empty"
    SINGLE_ROW = "single_row"
    MULTIPLE_ROWS = "multiple_rows"


@dataclass(slots=True)
class Assessment:
    shape: ResultShape
    answerable: bool
    limitations: list[DataLimitation] = field(default_factory=list)
    # Columns the intent asked for that the result does not contain (display names).
    missing_expected: list[str] = field(default_factory=list)
    null_counts: dict[str, int] = field(default_factory=dict)
    comparison_expected: bool = False
    comparison_possible: bool = False

    def has(self, code: LimitationCode) -> bool:
        return any(limitation.code == code for limitation in self.limitations)


def _add(assessment: Assessment, code: LimitationCode, message: str, severity: str = "info") -> None:
    if not assessment.has(code):
        assessment.limitations.append(DataLimitation(code=code, message=message, severity=severity))  # type: ignore[arg-type]


def assess(table: ResultTable, intent: BusinessIntent | None) -> Assessment:
    if table.row_count == 0:
        shape = ResultShape.EMPTY
    elif table.row_count == 1:
        shape = ResultShape.SINGLE_ROW
    else:
        shape = ResultShape.MULTIPLE_ROWS
    assessment = Assessment(shape=shape, answerable=shape != ResultShape.EMPTY)

    if shape == ResultShape.EMPTY:
        _add(assessment, LimitationCode.EMPTY_RESULT,
             "The query returned no matching records. This does not mean the value is zero; no data matched the "
             "question's filters.", "warning")

    if table.truncated:
        received = f" of {table.rows_received}" if table.rows_received and table.rows_received > table.row_count else ""
        _add(assessment, LimitationCode.TRUNCATED,
             f"The result is incomplete: only {table.row_count}{received} rows are available because the result "
             "exceeded this installation's limits. Totals, rankings and shares describe the available rows only.",
             "warning")
    if table.limit_reached:
        _add(assessment, LimitationCode.ROW_LIMIT_REACHED,
             f"The query's row limit ({table.query_row_limit}) was reached, so more matching rows may exist. "
             "Totals, rankings and shares describe the returned rows only.", "warning")
    if table.withheld_columns:
        _add(assessment, LimitationCode.WITHHELD_COLUMNS,
             "Columns that are not part of the approved query were removed and are not used.")

    measures = table.by_role(ColumnRole.MEASURE)
    unsupported = table.by_role(ColumnRole.UNSUPPORTED)
    if unsupported:
        _add(assessment, LimitationCode.UNSUPPORTED_DATA_TYPES,
             f"{len(unsupported)} column(s) contain values that cannot be analysed (nested or mixed values) and "
             "were not used for calculations.")
    if shape != ResultShape.EMPTY and not measures:
        _add(assessment, LimitationCode.NO_NUMERIC_COLUMNS,
             "The result has no numeric values, so no totals, comparisons or trends can be calculated.")

    for column in measures:
        nulls = sum(1 for value in table.numbers(column.name) if value is None)
        if nulls:
            assessment.null_counts[column.name] = nulls
    if assessment.null_counts and shape != ResultShape.EMPTY:
        parts = [f"{column} ({count} of {table.row_count} rows)" for column, count in assessment.null_counts.items()]
        _add(assessment, LimitationCode.NULL_VALUES,
             "Some values are missing (null) and were excluded from calculations, not treated as zero: "
             + ", ".join(parts) + ".", "warning")

    if intent is not None and shape != ResultShape.EMPTY:
        names = {norm(c.name) for c in table.columns}
        matched_metrics = {c.metric_name for c in measures if c.metric_name}
        for metric in intent.requested_metrics:
            if metric.name not in matched_metrics:
                assessment.missing_expected.append(metric.name)
        for dimension in intent.requested_dimensions:
            if not ({norm(dimension.name), norm(dimension.column.column)} & names):
                assessment.missing_expected.append(dimension.name)
        if assessment.missing_expected:
            _add(assessment, LimitationCode.MISSING_EXPECTED_COLUMNS,
                 "The result does not include " + ", ".join(f"'{n}'" for n in assessment.missing_expected)
                 + ", which the question asked about. Statements about it cannot be made from this result.", "warning")
        if shape == ResultShape.SINGLE_ROW and intent.intent_type in (IntentType.RANKING, IntentType.TREND_ANALYSIS,
                                                                     IntentType.DISTRIBUTION):
            _add(assessment, LimitationCode.SINGLE_ROW,
                 "Only one row was returned, so there is nothing to rank, compare or follow over time.")

        assessment.comparison_expected = (intent.intent_type == IntentType.COMPARISON
                                          or intent.time.comparison_period is not None)
        if assessment.comparison_expected:
            assessment.comparison_possible = _comparison_possible(table)
            if not assessment.comparison_possible:
                _add(assessment, LimitationCode.INCOMPLETE_COMPARISON,
                     "A comparison cannot be calculated: the result does not contain values for both periods being "
                     "compared.", "warning")
        time_range = intent.time.time_range
        if time_range is not None and time_range.is_partial:
            _add(assessment, LimitationCode.PARTIAL_PERIOD,
                 f"The period '{time_range.label}' includes today, so its values may still change.")

    if shape != ResultShape.EMPTY and not measures and not table.by_role(ColumnRole.CATEGORY) \
            and not table.by_role(ColumnRole.TIME):
        assessment.answerable = False
    return assessment


def _comparison_possible(table: ResultTable) -> bool:
    """Two or more distinct periods (or labelled rows) with a value for at least one measure."""
    measures = table.by_role(ColumnRole.MEASURE)
    if not measures or table.row_count < 2:
        return False
    times = table.by_role(ColumnRole.TIME)
    for measure in measures:
        values = table.numbers(measure.name)
        if times:
            periods = {period_key(row.get(times[0].name)) for row, v in zip(table.rows, values, strict=True)
                       if v is not None and row.get(times[0].name) is not None}
            if len(periods) >= 2:
                return True
        elif sum(1 for v in values if v is not None) >= 2:
            return True
    return False
