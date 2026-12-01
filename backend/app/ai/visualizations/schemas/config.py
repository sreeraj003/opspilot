"""``VisualizationConfig``: the structured, validated description of one chart (Module 15).

A configuration says *how* to draw the rows of one delivered execution result:
which result columns go on which axis, which series exist, how values are
formatted, and which local interactions (sorting, category filters) apply. It
never contains result rows (KPI cards carry the one value they show, read from
the result by the server), never contains code or expressions, and is never an
authorization token.

``VisualizationConfig`` holds the fields every chart shares. Each supported
chart type has its own model (``BarChartConfig``, ``LineChartConfig``, ...)
that narrows ``chart_type`` and checks the structure that type needs. Parse
untrusted input with ``parse_config``: it selects the model by ``chart_type``
and rejects unknown chart types and unknown fields.

Structural checks live here; checks against the actual result (columns exist,
types fit, limits hold) live in ``validators.config_validator``.
"""

import uuid
from datetime import datetime
from enum import StrEnum
from typing import Annotated, Any, Literal, Self

from pydantic import AfterValidator, BaseModel, ConfigDict, Field, StringConstraints, TypeAdapter, model_validator

from app.ai.answers.formatters.values import FormattingType
from app.ai.visualizations.policies.limits import MAX_FILTER_VALUES, MAX_KPIS, MAX_TABLE_COLUMNS
from app.ai.visualizations.validators.safety import ensure_safe_column, ensure_safe_label

CONFIG_VERSION = 1

_STRICT = ConfigDict(extra="forbid", hide_input_in_errors=True)

ColumnName = Annotated[str, StringConstraints(min_length=1, max_length=128), AfterValidator(ensure_safe_column)]
Label = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200),
                  AfterValidator(ensure_safe_label)]
Description = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=600),
                        AfterValidator(ensure_safe_label)]
Note = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=400),
                 AfterValidator(ensure_safe_label)]
LocaleTag = Annotated[str, StringConstraints(pattern=r"^[A-Za-z]{2,3}(-[A-Za-z0-9]{2,8}){0,3}$", max_length=35)]
CurrencyCode = Annotated[str, StringConstraints(pattern=r"^[A-Z]{3}$")]
TimezoneName = Annotated[str, StringConstraints(pattern=r"^[A-Za-z0-9_+\-/]{1,64}$")]
# A local filter value: plain data, compared with result cells. Never an expression.
FilterScalar = Annotated[str, StringConstraints(max_length=200), AfterValidator(ensure_safe_column)] | int | float | bool


class ChartType(StrEnum):
    BAR = "bar"
    LINE = "line"
    AREA = "area"
    PIE = "pie"
    DONUT = "donut"
    SCATTER = "scatter"
    COMPOSED = "composed"
    TABLE = "table"
    KPI = "kpi"


CHART_TYPES: tuple[str, ...] = tuple(t.value for t in ChartType)
# Types drawn on an x/y grid from a category or time axis.
CARTESIAN_TYPES = frozenset({ChartType.BAR, ChartType.LINE, ChartType.AREA, ChartType.COMPOSED})
PROPORTION_TYPES = frozenset({ChartType.PIE, ChartType.DONUT})


class AxisScale(StrEnum):
    CATEGORY = "category"
    TIME = "time"
    NUMBER = "number"


class SeriesKind(StrEnum):
    BAR = "bar"
    LINE = "line"
    AREA = "area"
    POINT = "point"
    SLICE = "slice"


# --- parts -------------------------------------------------------------------------------------------------


class ColumnFormat(BaseModel):
    """How one column's values are displayed. Formatting never changes the value."""

    model_config = _STRICT

    column: ColumnName
    format: FormattingType
    # Display decimal places; None lets the renderer keep the value's own precision.
    decimals: Annotated[int | None, Field(ge=0, le=6)] = None


class FormattingSpec(BaseModel):
    """The company's conventions (Module 13 preferences) and each referenced column's format."""

    model_config = _STRICT

    locale: LocaleTag
    currency: CurrencyCode | None = None
    timezone: TimezoneName
    columns: list[ColumnFormat] = Field(default_factory=list, max_length=MAX_TABLE_COLUMNS)

    def format_of(self, column: str) -> FormattingType | None:
        return next((c.format for c in self.columns if c.column == column), None)


class AxisSpec(BaseModel):
    model_config = _STRICT

    column: ColumnName
    label: Label
    scale: AxisScale
    format: FormattingType


class SeriesSpec(BaseModel):
    """One measure drawn on the chart's single value axis (two value scales are never combined)."""

    model_config = _STRICT

    column: ColumnName
    label: Label
    kind: SeriesKind
    # Slot in the fixed, colour-blind-checked categorical order (8 slots, never cycled).
    color_index: Annotated[int, Field(ge=0, le=7)] = 0
    # Hidden by the user (legend toggle) in a saved view; still a real column of the result.
    hidden: bool = False


class LegendSpec(BaseModel):
    model_config = _STRICT

    show: bool = True
    position: Literal["top", "bottom", "right"] = "bottom"


class TooltipSpec(BaseModel):
    model_config = _STRICT

    # Result columns shown in the tooltip, in order (exact values as delivered).
    fields: list[ColumnName] = Field(default_factory=list, max_length=20)


class SortingSpec(BaseModel):
    """Local ordering of the delivered rows for display. It never changes the query."""

    model_config = _STRICT

    column: ColumnName
    direction: Literal["asc", "desc"]


class LocalFilter(BaseModel):
    """A filter applied in the browser to the delivered rows only.

    ``scope`` is always ``local``: a chart filter never changes the database query
    and is never an authorization decision. A new server-side question is a
    drill-down, which runs the full query pipeline again.
    """

    model_config = _STRICT

    column: ColumnName
    operator: Literal["in", "between"]
    values: list[FilterScalar] = Field(min_length=1, max_length=MAX_FILTER_VALUES)
    scope: Literal["local"] = "local"

    @model_validator(mode="after")
    def _shape(self) -> Self:
        if self.operator == "between" and len(self.values) != 2:
            raise ValueError("A between filter needs exactly two values.")
        return self


class LimitsView(BaseModel):
    model_config = _STRICT

    max_chart_points: int
    max_categories: int
    max_series: int
    table_page_size: int


class VisualizationMetadata(BaseModel):
    """Set by the server from the actual result; a client copy is always replaced."""

    model_config = _STRICT

    source: Literal["execution_result"] = "execution_result"
    row_count: Annotated[int, Field(ge=0)]
    # Rows the chart draws (all delivered rows; a chart that cannot show them all is not generated).
    rows_plotted: Annotated[int, Field(ge=0)]
    # False when the result was truncated or the query's row limit was reached: the chart is not the full data.
    result_complete: bool
    truncation_notice: Note | None = None
    # Why this visualization was selected (deterministic backend text).
    reason: Note
    primary: bool = True
    rank: Annotated[int, Field(ge=0, le=100)] = 0
    # Chart types the same columns may be switched to; each was checked against the data.
    alternatives: list[ChartType] = Field(default_factory=list, max_length=len(CHART_TYPES))
    notes: list[Note] = Field(default_factory=list, max_length=10)
    data_as_of: datetime | None = None
    generated_at: datetime
    limits: LimitsView


# --- the base model ---------------------------------------------------------------------------------------


class VisualizationConfig(BaseModel):
    """Fields shared by every chart. Use the per-type models (``parse_config``) for real configurations."""

    model_config = _STRICT

    config_version: Literal[1] = CONFIG_VERSION
    visualization_id: uuid.UUID
    execution_id: uuid.UUID
    answer_id: uuid.UUID | None = None
    chart_type: ChartType
    title: Label
    description: Description | None = None
    x_axis: AxisSpec | None = None
    y_axis: AxisSpec | None = None
    series: list[SeriesSpec] = Field(default_factory=list, max_length=20)
    category_field: ColumnName | None = None
    aggregation_label: Label | None = None
    formatting: FormattingSpec
    legend: LegendSpec = Field(default_factory=LegendSpec)
    tooltip: TooltipSpec = Field(default_factory=TooltipSpec)
    sorting: SortingSpec | None = None
    filters: list[LocalFilter] = Field(default_factory=list, max_length=10)
    metadata: VisualizationMetadata

    def referenced_columns(self) -> list[str]:
        """Every result column this configuration names, in first-use order."""
        names: list[str] = []
        for axis in (self.x_axis, self.y_axis):
            if axis is not None:
                names.append(axis.column)
        names += [s.column for s in self.series]
        if self.category_field:
            names.append(self.category_field)
        names += self.tooltip.fields
        if self.sorting is not None:
            names.append(self.sorting.column)
        names += [f.column for f in self.filters]
        names += [c.column for c in self.formatting.columns]
        return list(dict.fromkeys(names))

    def _unique_series(self) -> None:
        columns = [s.column for s in self.series]
        if len(set(columns)) != len(columns):
            raise ValueError("A column may be used by one series only.")

    def _no_axes(self) -> None:
        if self.x_axis is not None or self.y_axis is not None:
            raise ValueError(f"A {self.chart_type.value} visualization has no axes.")


class _Cartesian(VisualizationConfig):
    @model_validator(mode="after")
    def _cartesian(self) -> Self:
        if self.x_axis is None or self.y_axis is None:
            raise ValueError("This chart needs an x axis and a y axis.")
        if not self.series:
            raise ValueError("This chart needs at least one series.")
        if self.x_axis.scale == AxisScale.NUMBER:
            raise ValueError("The x axis of this chart is a category or time axis.")
        if self.y_axis.scale != AxisScale.NUMBER:
            raise ValueError("The y axis of this chart is a number axis.")
        if self.x_axis.column in {s.column for s in self.series}:
            raise ValueError("The x axis column cannot also be a series.")
        self._unique_series()
        return self


class BarChartConfig(_Cartesian):
    chart_type: Literal[ChartType.BAR] = ChartType.BAR
    orientation: Literal["vertical", "horizontal"] = "vertical"

    @model_validator(mode="after")
    def _bars(self) -> Self:
        if any(s.kind != SeriesKind.BAR for s in self.series):
            raise ValueError("Every series of a bar chart is drawn as bars.")
        return self


class LineChartConfig(_Cartesian):
    chart_type: Literal[ChartType.LINE] = ChartType.LINE

    @model_validator(mode="after")
    def _lines(self) -> Self:
        if any(s.kind != SeriesKind.LINE for s in self.series):
            raise ValueError("Every series of a line chart is drawn as a line.")
        return self


class AreaChartConfig(_Cartesian):
    chart_type: Literal[ChartType.AREA] = ChartType.AREA
    stacked: bool = False

    @model_validator(mode="after")
    def _areas(self) -> Self:
        if any(s.kind != SeriesKind.AREA for s in self.series):
            raise ValueError("Every series of an area chart is drawn as an area.")
        return self


class ComposedChartConfig(_Cartesian):
    chart_type: Literal[ChartType.COMPOSED] = ChartType.COMPOSED

    @model_validator(mode="after")
    def _mixed(self) -> Self:
        kinds = {s.kind for s in self.series}
        if not kinds <= {SeriesKind.BAR, SeriesKind.LINE, SeriesKind.AREA} or len(kinds) < 2 or len(self.series) < 2:
            raise ValueError("A composed chart combines at least two series drawn differently (bars, lines, areas).")
        return self


class _Proportion(VisualizationConfig):
    @model_validator(mode="after")
    def _proportion(self) -> Self:
        self._no_axes()
        if self.category_field is None:
            raise ValueError("This chart needs a category field.")
        if len(self.series) != 1 or self.series[0].kind != SeriesKind.SLICE:
            raise ValueError("This chart has exactly one series of slices.")
        if self.series[0].column == self.category_field:
            raise ValueError("The category field cannot also be the value.")
        return self


class PieChartConfig(_Proportion):
    chart_type: Literal[ChartType.PIE] = ChartType.PIE


class DonutChartConfig(_Proportion):
    chart_type: Literal[ChartType.DONUT] = ChartType.DONUT
    inner_radius_percent: Annotated[int, Field(ge=30, le=80)] = 60


class ScatterChartConfig(VisualizationConfig):
    chart_type: Literal[ChartType.SCATTER] = ChartType.SCATTER
    # Optional column naming each point in the tooltip.
    label_column: ColumnName | None = None

    @model_validator(mode="after")
    def _scatter(self) -> Self:
        if self.x_axis is None or self.y_axis is None:
            raise ValueError("A scatter plot needs an x axis and a y axis.")
        if self.x_axis.scale != AxisScale.NUMBER or self.y_axis.scale != AxisScale.NUMBER:
            raise ValueError("Both axes of a scatter plot are number axes.")
        if self.x_axis.column == self.y_axis.column:
            raise ValueError("A scatter plot compares two different columns.")
        if len(self.series) != 1 or self.series[0].kind != SeriesKind.POINT or self.series[0].column != self.y_axis.column:
            raise ValueError("A scatter plot has one series of points on its y axis column.")
        return self

    def referenced_columns(self) -> list[str]:
        names = super().referenced_columns()
        return list(dict.fromkeys([*names, *([self.label_column] if self.label_column else [])]))


class TableVisualizationConfig(VisualizationConfig):
    chart_type: Literal[ChartType.TABLE] = ChartType.TABLE
    columns: list[ColumnName] = Field(min_length=1, max_length=MAX_TABLE_COLUMNS)
    page_size: Annotated[int, Field(ge=5, le=500)] = 50

    @model_validator(mode="after")
    def _table(self) -> Self:
        self._no_axes()
        if self.series:
            raise ValueError("A table has no series.")
        if len(set(self.columns)) != len(self.columns):
            raise ValueError("A table lists each column once.")
        return self

    def referenced_columns(self) -> list[str]:
        return list(dict.fromkeys([*self.columns, *super().referenced_columns()]))


class KPIItem(BaseModel):
    """One single-value metric. ``value`` is the exact text of the result cell; the server sets both fields."""

    model_config = _STRICT

    column: ColumnName
    label: Label
    value: Annotated[str, StringConstraints(max_length=100)] | None
    display: Annotated[str, StringConstraints(max_length=120)]
    format: FormattingType


class KPIConfig(VisualizationConfig):
    chart_type: Literal[ChartType.KPI] = ChartType.KPI
    kpis: list[KPIItem] = Field(min_length=1, max_length=MAX_KPIS)

    @model_validator(mode="after")
    def _kpis(self) -> Self:
        self._no_axes()
        if self.series:
            raise ValueError("KPI cards have no series.")
        if len({k.column for k in self.kpis}) != len(self.kpis):
            raise ValueError("Each KPI card shows a different column.")
        return self

    def referenced_columns(self) -> list[str]:
        return list(dict.fromkeys([*(k.column for k in self.kpis), *super().referenced_columns()]))


AnyVisualizationConfig = Annotated[
    BarChartConfig | LineChartConfig | AreaChartConfig | PieChartConfig | DonutChartConfig | ScatterChartConfig
    | ComposedChartConfig | TableVisualizationConfig | KPIConfig,
    Field(discriminator="chart_type"),
]

CONFIG_ADAPTER: TypeAdapter[Any] = TypeAdapter(AnyVisualizationConfig)


def parse_config(data: Any) -> VisualizationConfig:
    """Strictly parse an untrusted configuration (unknown chart types and fields are rejected)."""
    return CONFIG_ADAPTER.validate_python(data)  # type: ignore[no-any-return]
