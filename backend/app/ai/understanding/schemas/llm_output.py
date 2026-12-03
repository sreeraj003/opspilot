"""The structured output contract the model must follow (``LLMInterpretation``).

The model's reply is parsed with ``LLMInterpretation.model_validate_json`` in
strict mode: unknown fields, unknown enum values (for example an unsupported
intent type or operator), wrong types, out-of-range numbers and executable
content in any text field are all rejected here. Passing this model is only the
first step: ``app.ai.understanding.validators.intent_validator`` then checks
every identifier against the registered schema and the business terms, and the
permission engine decides access independently.
"""

from datetime import date
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator

from app.ai.understanding.schemas.intent import (
    AggregationType,
    ComparisonKind,
    FilterOperator,
    FilterValue,
    FilterValueType,
    IntentType,
    MissingInformation,
    ParagraphText,
    SentenceText,
    ShortText,
    SortDirection,
    TimeExpressionKind,
    TimeGranularity,
)

# Identifiers as the model must write them; anything else is rejected before lookup.
_TABLE = Annotated[str, StringConstraints(pattern=r"^[A-Za-z_][A-Za-z0-9_]{0,62}\.[A-Za-z_][A-Za-z0-9_]{0,62}$")]
_COLUMN = Annotated[str, StringConstraints(pattern=r"^[A-Za-z_][A-Za-z0-9_]{0,62}$")]
_QUALIFIED_COLUMN = Annotated[
    str, StringConstraints(pattern=r"^[A-Za-z_][A-Za-z0-9_]{0,62}\.[A-Za-z_][A-Za-z0-9_]{0,62}\.[A-Za-z_][A-Za-z0-9_]{0,62}$")
]

_CONFIG = ConfigDict(extra="forbid", strict=True)


class _LLMModel(BaseModel):
    """Tolerates two harmless habits of real models: ``null`` for an empty list and ``""`` for "no value".

    Only these two spellings of "nothing" are normalised; every value that is present is still validated strictly.
    """

    @model_validator(mode="before")
    @classmethod
    def _empty_values(cls, data: object) -> object:
        if not isinstance(data, dict):
            return data
        cleaned = dict(data)
        for name, info in cls.model_fields.items():
            if name not in cleaned:
                continue
            value = cleaned[name]
            if value is None and info.default_factory is list:
                cleaned[name] = []
            elif isinstance(value, str) and not value.strip() and info.default is None and not info.is_required():
                cleaned[name] = None
        return cleaned

MAX_OUTPUT_CHARS = 24_000


class LLMMetric(_LLMModel):
    model_config = _CONFIG

    concept: ShortText
    # The exact name of a provided business term, when the metric is one.
    business_term: ShortText | None = None
    table: _TABLE | None = None
    column: _COLUMN | None = None
    aggregation: AggregationType | None = None
    # An everyday concept with no term and no single column ("profit", "margin", "average basket"): the
    # registered columns it is worked out from ("schema.table.column") and, in plain words, how.
    derived_from: list[_QUALIFIED_COLUMN] = Field(default_factory=list, max_length=6)
    definition: SentenceText | None = None


class LLMDimension(_LLMModel):
    model_config = _CONFIG

    concept: ShortText
    business_term: ShortText | None = None
    table: _TABLE | None = None
    column: _COLUMN | None = None
    time_granularity: TimeGranularity | None = None


class LLMAttribute(_LLMModel):
    model_config = _CONFIG

    table: _TABLE
    column: _COLUMN


class LLMFilter(_LLMModel):
    model_config = _CONFIG

    table: _TABLE
    column: _COLUMN
    operator: FilterOperator
    value: FilterValue = None
    value_type: FilterValueType


class LLMTime(_LLMModel):
    """The time expression the model found. The backend computes the dates."""

    model_config = _CONFIG

    # Copied verbatim from the question; checked against it.
    expression: ShortText
    kind: TimeExpressionKind
    quantity: Annotated[int | None, Field(ge=1, le=1000)] = None
    year: Annotated[int | None, Field(ge=1900, le=2200)] = None
    month: Annotated[int | None, Field(ge=1, le=12)] = None
    quarter: Annotated[int | None, Field(ge=1, le=4)] = None
    # Only for explicit_range: the dates the user wrote (end date inclusive, as people say it).
    start_date: date | None = None
    end_date: date | None = None
    date_table: _TABLE | None = None
    date_column: _COLUMN | None = None

    @model_validator(mode="after")
    def _shape(self) -> "LLMTime":
        kind = self.kind
        rolling = kind.value.startswith("last_n_")
        if rolling and self.quantity is None:
            raise ValueError("a rolling time expression needs a quantity")
        if not rolling and self.quantity is not None:
            raise ValueError("quantity is only allowed for rolling time expressions")
        if kind == TimeExpressionKind.EXPLICIT_RANGE:
            if self.start_date is None or self.end_date is None:
                raise ValueError("an explicit range needs start_date and end_date")
            if self.start_date > self.end_date:
                raise ValueError("start_date must not be after end_date")
        elif self.start_date is not None or self.end_date is not None:
            raise ValueError("start_date and end_date are only allowed for explicit_range")
        if kind == TimeExpressionKind.CALENDAR_MONTH and self.month is None:
            raise ValueError("calendar_month needs a month")
        if kind == TimeExpressionKind.CALENDAR_QUARTER and self.quarter is None:
            raise ValueError("calendar_quarter needs a quarter")
        if kind == TimeExpressionKind.CALENDAR_YEAR and self.year is None:
            raise ValueError("calendar_year needs a year")
        if self.month is not None and kind != TimeExpressionKind.CALENDAR_MONTH:
            raise ValueError("month is only allowed for calendar_month")
        if self.quarter is not None and kind != TimeExpressionKind.CALENDAR_QUARTER:
            raise ValueError("quarter is only allowed for calendar_quarter")
        if self.year is not None and kind not in (
            TimeExpressionKind.CALENDAR_MONTH, TimeExpressionKind.CALENDAR_QUARTER, TimeExpressionKind.CALENDAR_YEAR
        ):
            raise ValueError("year is only allowed for named calendar periods")
        if (self.date_table is None) != (self.date_column is None):
            raise ValueError("date_table and date_column go together")
        return self


class LLMSort(_LLMModel):
    model_config = _CONFIG

    # A metric concept from "metrics", or a column name from the provided schema.
    target: ShortText
    direction: SortDirection


class LLMClarification(_LLMModel):
    model_config = _CONFIG

    needed: bool
    missing_information: list[MissingInformation] = Field(default_factory=list, max_length=5)
    question: SentenceText | None = None


GeneralMessageKind = Literal["greeting", "thanks", "farewell", "help", "data_overview", "off_topic", "other"]


class LLMGeneralMessage(_LLMModel):
    """Set when the message is conversation (a greeting, thanks, "what can you do") rather than a data question."""

    model_config = _CONFIG

    kind: GeneralMessageKind
    reply: SentenceText | None = None


class LLMInterpretation(_LLMModel):
    model_config = _CONFIG

    intent_type: IntentType
    normalized_question: ParagraphText
    confidence: Annotated[float, Field(ge=0.0, le=1.0)]
    metrics: list[LLMMetric] = Field(default_factory=list, max_length=10)
    dimensions: list[LLMDimension] = Field(default_factory=list, max_length=10)
    attributes: list[LLMAttribute] = Field(default_factory=list, max_length=30)
    filters: list[LLMFilter] = Field(default_factory=list, max_length=20)
    time: LLMTime | None = None
    comparison: ComparisonKind | None = None
    time_granularity: TimeGranularity | None = None
    sorting: list[LLMSort] = Field(default_factory=list, max_length=5)
    limit: Annotated[int | None, Field(ge=1, le=1000)] = None
    # Business concepts in the question that match no provided term, table or column.
    unmapped_concepts: list[ShortText] = Field(default_factory=list, max_length=10)
    ambiguities: list[SentenceText] = Field(default_factory=list, max_length=10)
    assumptions: list[SentenceText] = Field(default_factory=list, max_length=10)
    business_context: ParagraphText | None = None
    clarification: LLMClarification | None = None
    general_message: LLMGeneralMessage | None = None
    # Follow-ups only: whether the interpretation took anything from the conversation (shown as "Follow-up").
    uses_conversation: bool | None = None

    @model_validator(mode="before")
    @classmethod
    def _no_time(cls, data: object) -> object:
        """A ``time`` object with no expression and no kind means "no period" (models write it for undated questions)."""
        if isinstance(data, dict) and isinstance(data.get("time"), dict):
            time = data["time"]
            if not time.get("expression") and not time.get("kind"):
                data = {**data, "time": None}
            elif time.get("kind") == "calendar_year" and time.get("year") is None:
                data = {**data, "time": {**time, "kind": "this_year"}}  # "this year" written as a named year
        return data
