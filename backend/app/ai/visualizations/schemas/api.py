"""Request and response contracts for ``/api/v1/ai/visualizations`` (Module 15).

Requests carry ids and presentation choices only. A client never sends result
rows or values: every configuration is rebuilt and validated against the
result the server itself delivers. Every request model forbids unknown fields.
"""

import uuid
from datetime import datetime
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints

from app.ai.understanding.schemas.intent import QUALIFIED_COLUMN_PATTERN
from app.ai.visualizations.schemas.config import (
    AnyVisualizationConfig,
    ChartType,
    ColumnName,
    Description,
    Label,
    LegendSpec,
    LocalFilter,
    SortingSpec,
)

_REQUEST = ConfigDict(extra="forbid", hide_input_in_errors=True)
SelectedValue = Annotated[str, StringConstraints(min_length=1, max_length=200)] | int | float | bool


class GenerateVisualizationsRequest(BaseModel):
    model_config = _REQUEST

    execution_id: uuid.UUID


class VisualizationSet(BaseModel):
    """Generated (not yet saved) visualizations for one execution, primary first."""

    execution_id: uuid.UUID
    answer_id: uuid.UUID | None = None
    # ready: at least one chart or KPI; table_only: no chart fits; empty: the result has no rows.
    status: Literal["ready", "table_only", "empty"]
    message: str | None = None
    visualizations: list[AnyVisualizationConfig] = Field(default_factory=list)
    row_count: int
    result_complete: bool
    truncation_notice: str | None = None
    # Whether the current data permissions allow exporting this result (Module 04 allow_export).
    export_allowed: bool = False
    generated_at: datetime


class SaveVisualizationRequest(BaseModel):
    model_config = _REQUEST

    execution_id: uuid.UUID
    answer_id: uuid.UUID | None = None
    # A generated (and possibly re-arranged) configuration. Server-owned parts are re-derived from the result.
    config: AnyVisualizationConfig


class UpdateVisualizationRequest(BaseModel):
    """Presentation changes only. Columns, data and formats cannot be changed this way."""

    model_config = _REQUEST

    title: Label | None = None
    description: Description | None = None
    chart_type: ChartType | None = None
    sorting: SortingSpec | None = None
    clear_sorting: bool = False
    filters: list[LocalFilter] | None = Field(default=None, max_length=10)
    legend: LegendSpec | None = None
    hidden_series: list[ColumnName] | None = Field(default=None, max_length=20)


class SavedVisualizationSummary(BaseModel):
    visualization_id: uuid.UUID
    execution_id: uuid.UUID
    answer_id: uuid.UUID | None = None
    chart_type: ChartType
    title: str
    created_at: datetime
    updated_at: datetime


class SavedVisualizationView(SavedVisualizationSummary):
    delivery: Literal["delivered", "withheld"]
    delivery_message: str | None = None
    config: AnyVisualizationConfig | None = None
    # Saved charts are drawn from the original execution's result; they never show newer business data.
    data_notice: str
    data_as_of: datetime | None = None


class VisualizationList(BaseModel):
    execution_id: uuid.UUID
    items: list[SavedVisualizationSummary]
    max_saved: int


class DrillDownRequest(BaseModel):
    model_config = _REQUEST

    execution_id: uuid.UUID
    # The chart's category or time column and the clicked value; both are checked against the result.
    column: ColumnName
    value: SelectedValue
    # Optional new grouping, one of the options the server offered (``schema.table.column``).
    breakdown: Annotated[str, StringConstraints(pattern=QUALIFIED_COLUMN_PATTERN)] | None = None


class DrillDownSelection(BaseModel):
    column: str
    value: str
    label: str
    kind: Literal["time", "category"]


class BreakdownOption(BaseModel):
    id: str
    label: str


class DrillDownOptions(BaseModel):
    execution_id: uuid.UUID
    selection: DrillDownSelection
    breakdowns: list[BreakdownOption]
    suggested_question: str
    notice: str


class DrillDownView(BaseModel):
    """A new, stored business intent. It is a new query: SQL is generated, validated and approved again."""

    intent_id: uuid.UUID
    schema_source_id: uuid.UUID
    source_execution_id: uuid.UUID
    question: str
    explanation: str
    selection: DrillDownSelection
    breakdown: BreakdownOption | None = None
    requires_new_query: Literal[True] = True
    notice: str
