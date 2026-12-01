"""Validation of a ``VisualizationConfig`` against the actual result (Module 15).

The schema models check structure (``schemas.config``); this module checks the
configuration against the delivered, re-authorized result it will be drawn
from. Every configuration is checked here before it is returned, stored or
updated, whether the server generated it or a client sent it back.

Checks: the configuration belongs to this execution; it references only
columns the result delivered (a withheld or restricted column is never
named); value types fit each role and format; the chart type is suitable for
the data (``recommendation.chart_problem``: category, point, series and pie
limits, ordering, completeness, negatives, missing values); KPI values equal
the result cell; local filters and sorting name real columns and real values;
labels and the whole configuration respect the size limits; and the
server-owned metadata matches the result.
"""

import json
from dataclasses import dataclass

from app.ai.answers.formatters.values import FormattingType
from app.ai.answers.services.result_context import NUMERIC_TYPES, ColumnRole, label_text
from app.ai.visualizations.formatters.columns import exact_text
from app.ai.visualizations.policies.limits import VisualizationLimits
from app.ai.visualizations.schemas.config import (
    CARTESIAN_TYPES,
    PROPORTION_TYPES,
    ChartType,
    KPIConfig,
    ScatterChartConfig,
    TableVisualizationConfig,
    VisualizationConfig,
)
from app.ai.visualizations.services.context import VisualizationContext
from app.ai.visualizations.services.recommendation import chart_problem

_NUMERIC_FORMATS = frozenset({FormattingType.CURRENCY, FormattingType.PERCENTAGE, FormattingType.INTEGER,
                              FormattingType.DECIMAL, FormattingType.COUNT})


@dataclass(frozen=True, slots=True)
class ConfigIssue:
    code: str
    message: str


class VisualizationConfigError(ValueError):
    """The configuration does not fit the actual result. The message is safe to show (it quotes no values)."""

    def __init__(self, issue: ConfigIssue) -> None:
        super().__init__(issue.message)
        self.issue = issue


def _fail(code: str, message: str) -> None:
    raise VisualizationConfigError(ConfigIssue(code, message))


def config_size(config: VisualizationConfig) -> int:
    return len(json.dumps(config.model_dump(mode="json"), separators=(",", ":")).encode("utf-8"))


def validate_config(config: VisualizationConfig, ctx: VisualizationContext, limits: VisualizationLimits) -> None:
    """Raise ``VisualizationConfigError`` with the first problem; return when the configuration fits the data."""
    if config.execution_id != ctx.execution_id:
        _fail("execution_mismatch", "The configuration belongs to a different execution.")
    if config_size(config) > limits.max_config_bytes:
        _fail("config_too_large", f"The configuration is larger than {limits.max_config_bytes} bytes.")

    # Columns: only what the result delivered. The message never names the column (it may be a restricted one).
    available = set(ctx.column_names)
    if any(name not in available for name in config.referenced_columns()):
        _fail("unknown_column", "The configuration refers to a column that is not in this result.")

    _labels(config, limits)
    _formats(config, ctx)

    chart = ChartType(config.chart_type)
    series = [s.column for s in config.series]
    x = config.x_axis.column if config.x_axis is not None else None
    if chart == ChartType.KPI:
        assert isinstance(config, KPIConfig)
        series = [k.column for k in config.kpis]
    problem = chart_problem(ctx, chart, x=x, series=series, category=config.category_field, limits=limits)
    if problem is not None:
        _fail("unsuitable_chart", problem)

    if chart in CARTESIAN_TYPES or chart in PROPORTION_TYPES:
        if config.series and all(s.hidden for s in config.series):
            _fail("all_series_hidden", "At least one series must stay visible.")
        if chart in CARTESIAN_TYPES and config.y_axis is not None and config.y_axis.column not in series:
            _fail("invalid_axis", "The y axis must show one of the chart's series.")
    if isinstance(config, ScatterChartConfig) and config.label_column is not None and config.label_column in (
            x, config.y_axis.column if config.y_axis else None):
        _fail("invalid_axis", "The point label must be a different column.")
    if isinstance(config, KPIConfig):
        row = ctx.table.rows[0]
        for item in config.kpis:
            if not ctx.numeric(item.column) or item.value != exact_text(row.get(item.column)):
                _fail("kpi_value_mismatch", "A KPI value does not match the result.")
    if isinstance(config, TableVisualizationConfig) and config.page_size > max(limits.table_page_size, 5):
        _fail("table_page_too_large", f"A table shows at most {limits.table_page_size} rows at once.")

    _sorting_and_filters(config, ctx)
    _metadata(config, ctx, limits)


def _labels(config: VisualizationConfig, limits: VisualizationLimits) -> None:
    labels = [s.label for s in config.series] + [a.label for a in (config.x_axis, config.y_axis) if a is not None]
    if isinstance(config, KPIConfig):
        labels += [k.label for k in config.kpis]
    if any(len(label) > limits.max_label_length for label in labels) or len(config.title) > 2 * limits.max_label_length:
        _fail("label_too_long", f"Labels are limited to {limits.max_label_length} characters.")


def _compatible(fmt: FormattingType, data_type: str, role: ColumnRole) -> bool:
    if fmt in _NUMERIC_FORMATS:
        return data_type in NUMERIC_TYPES
    if fmt == FormattingType.DATE:
        return data_type in ("date", "datetime") or (data_type == "string" and role == ColumnRole.TIME)
    if fmt == FormattingType.DATETIME:
        return data_type == "datetime" or (data_type == "string" and role == ColumnRole.TIME)
    return True


def _formats(config: VisualizationConfig, ctx: VisualizationContext) -> None:
    specs = [(c.column, c.format) for c in config.formatting.columns]
    specs += [(a.column, a.format) for a in (config.x_axis, config.y_axis) if a is not None]
    if isinstance(config, KPIConfig):
        specs += [(k.column, k.format) for k in config.kpis]
    for name, fmt in specs:
        column = ctx.column(name)
        if column is None or not _compatible(fmt, column.data_type, column.role):
            _fail("invalid_format", "A display format does not fit the column's data type.")
    if config.formatting.currency != ctx.prefs.currency or config.formatting.locale != ctx.prefs.locale:
        _fail("invalid_format", "The formatting must use the company's configured currency and locale.")


def _sorting_and_filters(config: VisualizationConfig, ctx: VisualizationContext) -> None:
    for item in config.filters:
        column = ctx.column(item.column)
        assert column is not None
        if item.operator == "in":
            present = {label_text(v) for v in ctx.values(item.column)}
            if any(label_text(v) not in present for v in item.values):
                _fail("invalid_filter", "A local filter value does not occur in the result.")
        else:
            if column.data_type not in NUMERIC_TYPES and column.role != ColumnRole.TIME:
                _fail("invalid_filter", "A range filter needs a numeric or time column.")
            low, high = item.values
            if isinstance(low, bool) or isinstance(high, bool) or type(low) is not type(high) and not (
                    isinstance(low, (int, float)) and isinstance(high, (int, float))):
                _fail("invalid_filter", "Both ends of a range filter must be of the same kind.")
            if low > high:  # type: ignore[operator]
                _fail("invalid_filter", "The start of a range filter is after its end.")


def _metadata(config: VisualizationConfig, ctx: VisualizationContext, limits: VisualizationLimits) -> None:
    meta = config.metadata
    if meta.row_count != ctx.row_count or meta.rows_plotted != ctx.row_count or meta.result_complete != ctx.complete:
        _fail("metadata_mismatch", "The configuration's result summary does not match the result.")
    if not ctx.complete and not meta.truncation_notice:
        _fail("metadata_mismatch", "A partial result must be marked as partial.")
    chart = ChartType(config.chart_type)
    x = config.x_axis.column if config.x_axis is not None else config.category_field
    series = [s.column for s in config.series]
    for alternative in meta.alternatives:
        if alternative in (ChartType.TABLE, chart):
            continue
        if alternative in (ChartType.KPI, ChartType.SCATTER) or chart_problem(
                ctx, alternative, x=x, series=series, category=x, limits=limits) is not None:
            _fail("invalid_alternative", "A suggested chart type does not fit this result.")
