"""``BusinessAnswer``: a structured, data-grounded explanation of one query result (Module 13).

Every model forbids unknown fields. Numbers are exact decimal text
(``DecimalText``, for example ``"142000"`` or ``"13.60"``), never floats, so no
value is rounded on its way to the browser; display text is produced by the
backend formatters next to each value. Text fields reject SQL, code and tool
instructions (``ensure_safe_text``): an answer carries no executable content.

Metrics, comparisons, trends, rankings and distributions are built by the
backend from the actual result (``app.ai.answers.insights``). The model only
writes the direct answer, summary, findings and caveats, and those are
validated against the same facts before they are kept.
"""

import uuid
from datetime import datetime
from enum import StrEnum
from typing import Annotated, Literal

from pydantic import AfterValidator, BaseModel, ConfigDict, Field, StringConstraints

from app.ai.answers.formatters.values import FormattingType
from app.ai.answers.services.calculations import CalcStatus, Direction
from app.ai.understanding.validators.safety import ensure_safe_text

_STRICT = ConfigDict(extra="forbid")

DecimalText = Annotated[str, StringConstraints(pattern=r"^-?\d{1,400}(\.\d{1,60})?$")]
ColumnName = Annotated[str, StringConstraints(min_length=1, max_length=200)]
Label = Annotated[str, StringConstraints(max_length=300)]
SafeTitle = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=160),
                      AfterValidator(ensure_safe_text)]
SafeText = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=2000),
                     AfterValidator(ensure_safe_text)]

PROMPT_VERSION = "answer-generation-v1"


class AnswerStatus(StrEnum):
    ANSWERED = "answered"  # the result supports an answer
    NO_DATA = "no_data"  # the query returned no rows
    INSUFFICIENT_DATA = "insufficient_data"  # rows exist, but nothing in them answers the question


class ValidationStatus(StrEnum):
    VERIFIED = "verified"  # every model claim matched the data
    CORRECTED = "corrected"  # unsupported claims were corrected or removed deterministically
    DETERMINISTIC = "deterministic"  # written by the backend only (no data, model unavailable or unusable)


class Confidence(StrEnum):
    HIGH = "high"
    MEDIUM = "medium"
    LOW = "low"


class FindingType(StrEnum):
    METRIC = "metric"
    COMPARISON = "comparison"
    TREND = "trend"
    RANKING = "ranking"
    DISTRIBUTION = "distribution"
    OBSERVATION = "observation"
    LIMITATION = "limitation"


class StatementType(StrEnum):
    OBSERVED = "observed"  # a fact read or calculated from the result
    INTERPRETATION = "interpretation"  # a plain-language reading of observed facts (never a cause)


class TrendDirection(StrEnum):
    INCREASING = "increasing"
    DECREASING = "decreasing"
    STABLE = "stable"
    FLUCTUATING = "fluctuating"


class LimitationCode(StrEnum):
    EMPTY_RESULT = "empty_result"
    SINGLE_ROW = "single_row"
    TRUNCATED = "truncated"
    ROW_LIMIT_REACHED = "row_limit_reached"
    NULL_VALUES = "null_values"
    MISSING_EXPECTED_COLUMNS = "missing_expected_columns"
    INCOMPLETE_COMPARISON = "incomplete_comparison"
    UNSUPPORTED_DATA_TYPES = "unsupported_data_types"
    NO_NUMERIC_COLUMNS = "no_numeric_columns"
    WITHHELD_COLUMNS = "withheld_columns"
    PARTIAL_PERIOD = "partial_period"
    DUPLICATE_DIMENSION_VALUES = "duplicate_dimension_values"
    CONTEXT_SAMPLED = "context_sampled"
    MODEL_UNAVAILABLE = "model_unavailable"


class DataLimitation(BaseModel):
    model_config = _STRICT

    code: LimitationCode
    message: SafeText
    severity: Literal["info", "warning"] = "info"


class KeyFinding(BaseModel):
    model_config = _STRICT

    title: SafeTitle
    explanation: SafeText
    finding_type: FindingType
    statement_type: StatementType = StatementType.OBSERVED
    # The exact supporting value from the backend facts (never from the model) and its display text.
    supporting_value: DecimalText | None = None
    supporting_display: Label | None = None
    supporting_column: ColumnName | None = None
    # 0-based indexes of the result rows the finding is based on.
    supporting_rows: list[Annotated[int, Field(ge=0)]] = Field(default_factory=list, max_length=50)
    fact_ids: list[Annotated[str, StringConstraints(pattern=r"^F\d{1,4}$")]] = Field(default_factory=list, max_length=12)
    verification: Literal["verified", "corrected"] = "verified"
    source: Literal["model", "backend"] = "model"


class Metric(BaseModel):
    model_config = _STRICT

    name: Label
    value: DecimalText | None
    display_value: Label
    unit: Annotated[str, StringConstraints(max_length=16)] | None = None
    formatting_type: FormattingType
    source_column: ColumnName
    # How the value was obtained: "value" (read from the result) or a backend calculation.
    calculation: Literal["value", "sum", "average", "minimum", "maximum", "count"] = "value"
    label: Label | None = None
    supporting_rows: list[int] = Field(default_factory=list, max_length=1000)


class Comparison(BaseModel):
    model_config = _STRICT

    metric: Label
    source_column: ColumnName
    current_label: Label
    previous_label: Label
    current_value: DecimalText | None
    previous_value: DecimalText | None
    absolute_change: DecimalText | None
    percentage_change: DecimalText | None
    # "undefined" when the previous value is zero; "missing" when a value is null.
    percentage_change_status: CalcStatus
    direction: Direction
    current_display: Label
    previous_display: Label
    absolute_change_display: Label
    percentage_change_display: Label
    supporting_rows: list[int] = Field(default_factory=list, max_length=2)


class DataPoint(BaseModel):
    model_config = _STRICT

    label: Label
    value: DecimalText | None
    display: Label
    row_index: int


class PeriodChange(BaseModel):
    model_config = _STRICT

    from_label: Label
    to_label: Label
    absolute_change: DecimalText
    percentage_change: DecimalText | None
    direction: Direction


class Trend(BaseModel):
    model_config = _STRICT

    metric: Label
    source_column: ColumnName
    time_dimension: ColumnName
    direction: TrendDirection
    observations: list[SafeText] = Field(default_factory=list, max_length=10)
    supporting_data_points: list[DataPoint] = Field(default_factory=list, max_length=100)
    # Adjacent-period changes at or above the documented threshold (not a statistical test).
    notable_changes: list[PeriodChange] = Field(default_factory=list, max_length=20)
    overall_change: DecimalText | None = None
    overall_percentage_change: DecimalText | None = None


class RankedItem(BaseModel):
    model_config = _STRICT

    rank: int
    label: Label
    value: DecimalText
    display: Label
    row_index: int


class Ranking(BaseModel):
    model_config = _STRICT

    metric: Label
    source_column: ColumnName
    dimension: ColumnName
    top: list[RankedItem] = Field(default_factory=list, max_length=5)
    bottom: list[RankedItem] = Field(default_factory=list, max_length=5)
    # False when the result is truncated or hit the query's row limit: the ranking covers returned rows only.
    complete: bool
    has_ties: bool = False


class ShareItem(BaseModel):
    model_config = _STRICT

    label: Label
    value: DecimalText
    share: DecimalText
    display: Label
    share_display: Label
    row_index: int


class Distribution(BaseModel):
    model_config = _STRICT

    metric: Label
    source_column: ColumnName
    dimension: ColumnName
    total: DecimalText
    total_display: Label
    items: list[ShareItem] = Field(default_factory=list, max_length=20)
    largest: ShareItem
    smallest: ShareItem
    top_share: DecimalText
    top_three_share: DecimalText | None = None
    category_count: int


class ChartSuggestion(BaseModel):
    """Which actual result columns can be plotted. The browser plots the delivered rows, never stored copies."""

    model_config = _STRICT

    chart_type: Literal["line", "bar"]
    x_column: ColumnName
    y_column: ColumnName
    reason: Label


class ValidationIssueView(BaseModel):
    model_config = _STRICT

    code: str
    location: str
    action: Literal["rejected", "corrected", "added"]


class ValidationSummary(BaseModel):
    model_config = _STRICT

    status: ValidationStatus
    validated_findings: int = 0
    rejected_claims: int = 0
    corrected_claims: int = 0
    regenerated: bool = False
    issues: list[ValidationIssueView] = Field(default_factory=list, max_length=100)


class FormattingView(BaseModel):
    model_config = _STRICT

    locale: str
    currency: str | None
    timezone: str


class BusinessAnswer(BaseModel):
    model_config = _STRICT

    answer_id: uuid.UUID
    execution_id: uuid.UUID
    original_question: Annotated[str, StringConstraints(max_length=1000)]
    answer_status: AnswerStatus
    summary: SafeText
    direct_answer: SafeText
    key_findings: list[KeyFinding] = Field(default_factory=list, max_length=12)
    metrics: list[Metric] = Field(default_factory=list, max_length=30)
    comparisons: list[Comparison] = Field(default_factory=list, max_length=10)
    trends: list[Trend] = Field(default_factory=list, max_length=5)
    rankings: list[Ranking] = Field(default_factory=list, max_length=5)
    distributions: list[Distribution] = Field(default_factory=list, max_length=5)
    caveats: list[SafeText] = Field(default_factory=list, max_length=20)
    data_limitations: list[DataLimitation] = Field(default_factory=list, max_length=20)
    confidence: Confidence
    validation: ValidationSummary
    chart: ChartSuggestion | None = None
    formatting: FormattingView
    row_count: int
    truncated: bool
    generated_at: datetime
    provider: str | None = None
    model: str | None = None
    prompt_version: str = PROMPT_VERSION
