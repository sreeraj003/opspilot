"""Deterministic visualization recommendation (Module 15).

Chart types are chosen from the actual result structure: the classified roles
and types of the delivered columns (Module 13 ``classify_columns``), the row
count, distinct values, missing and negative values, completeness, and the
originating business intent. No model is involved and no business metric or
company schema is hard-coded.

=====================================  ==============================================
Result structure                       Recommendation
=====================================  ==============================================
No rows                                Nothing (an empty state is shown, never zero)
Detail records / no measure            Data table
One row with measures                  KPI cards
Time + one measure                     Line chart (area / bar as alternatives)
Time + measures on different scales    One line chart per measure (never two value axes)
Time + measures on one scale           Composed chart (bars + lines, one axis)
Category + measure(s)                  Bar chart (horizontal for many or long labels)
Category + one share-like measure      Donut (primary for distribution questions)
Two or more measures, no dimension     Scatter plot (enough complete pairs only)
Anything a chart cannot show honestly  Data table, with the reason
=====================================  ==============================================

``chart_problem`` is the single suitability rule set: the recommender uses it
to pick charts and alternatives, and the configuration validator uses it to
reject configurations (including client-edited ones) the data cannot support.
"""

from dataclasses import dataclass, field
from decimal import Decimal

from app.ai.answers.formatters.values import FormattingType
from app.ai.answers.services.result_context import UNSUPPORTED_TYPES, ColumnRole, ResultColumn
from app.ai.understanding.schemas.intent import IntentType
from app.ai.visualizations.formatters.columns import column_format, is_percentage
from app.ai.visualizations.policies.limits import (
    HORIZONTAL_BAR_CATEGORIES,
    HORIZONTAL_BAR_LABEL_LENGTH,
    MAX_KPIS,
    MIN_SCATTER_POINTS,
    MIN_TREND_POINTS,
    VisualizationLimits,
)
from app.ai.visualizations.schemas.config import ChartType
from app.ai.visualizations.services.context import VisualizationContext

SCATTER_NOTE = ("A scatter plot shows how two measures vary together across rows. It does not show that one causes "
                "the other.")
# Measures whose largest values differ by this factor or more get separate charts (never a second axis).
SCALE_RATIO = Decimal(50)


@dataclass(slots=True)
class Recommendation:
    chart_type: ChartType
    reason: str
    primary: bool = True
    rank: int = 0
    x: str | None = None
    series: list[str] = field(default_factory=list)
    category: str | None = None
    orientation: str = "vertical"
    # Composed charts: series drawn as lines (the first series is drawn as bars); one shared value axis.
    line_series: list[str] = field(default_factory=list)
    columns: list[str] = field(default_factory=list)
    alternatives: list[ChartType] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)


# --- suitability --------------------------------------------------------------------------------------------


def chart_problem(ctx: VisualizationContext, chart_type: ChartType, *, x: str | None = None,
                  series: list[str] | None = None, category: str | None = None,
                  limits: VisualizationLimits) -> str | None:
    """Why the actual result cannot be shown as ``chart_type`` with these columns, or ``None``."""
    series = series or []
    if chart_type == ChartType.TABLE:
        return None
    if ctx.row_count == 0:
        return "The result has no rows to chart."
    if chart_type == ChartType.KPI:
        if ctx.row_count != 1:
            return "KPI cards show single values; the result has more than one row."
        if not series or any(not ctx.numeric(name) for name in series):
            return "KPI cards show numeric values only."
        return None
    if any(ctx.column(name) is None for name in [*series, *([x] if x else []), *([category] if category else [])]):
        return "The chart refers to a column that is not in the result."
    if any(not ctx.numeric(name) for name in series):
        return "Chart values must be numeric columns."
    if len(series) > limits.max_series:
        return f"A chart shows at most {limits.max_series} series."
    if ctx.row_count > limits.max_chart_points:
        return (f"The result has {ctx.row_count} rows; a chart shows at most {limits.max_chart_points} points. Use the "
                "table.")

    if chart_type == ChartType.SCATTER:
        if x is None or len(series) != 1:
            return "A scatter plot needs two numeric columns."
        if not ctx.numeric(x) or x == series[0]:
            return "A scatter plot compares two different numeric columns."
        pairs = sum(1 for a, b in zip(ctx.numbers(x), ctx.numbers(series[0]), strict=True)
                    if a is not None and b is not None)
        if pairs < MIN_SCATTER_POINTS:
            return f"A scatter plot needs at least {MIN_SCATTER_POINTS} rows with both values."
        return None

    if chart_type in (ChartType.PIE, ChartType.DONUT):
        label = category or x
        if label is None or len(series) != 1:
            return "A pie or donut chart needs one category and one numeric value."
        if _unsupported(ctx.column(label)):
            return "The category column cannot be used as a label."
        if _is_time(ctx.column(label)):
            return "A pie or donut chart shows parts of a whole, not periods over time."
        if not ctx.complete:
            return "A pie or donut chart needs the complete result; this result is partial."
        values = ctx.numbers(series[0])
        if any(v is None for v in values):
            return "A pie or donut chart cannot show missing values."
        if any(v < 0 for v in values if v is not None):
            return "A pie or donut chart cannot show negative values."
        if sum(v for v in values if v is not None) <= 0:
            return "A pie or donut chart needs a total greater than zero."
        if not ctx.unique_labels(label):
            return "Categories repeat, so the slices would not be distinct."
        if ctx.distinct_count(label) < 2:
            return "A pie or donut chart needs at least two categories."
        most = min(limits.max_pie_categories, limits.max_categories)
        if ctx.distinct_count(label) > most:
            return f"A pie or donut chart shows at most {most} categories."
        return None

    # bar, line, area, composed
    if x is None or not series:
        return "The chart needs an x axis column and at least one numeric value."
    column = ctx.column(x)
    if _unsupported(column):
        return "The x axis column cannot be used as a label."
    if x in series:
        return "The x axis column cannot also be a value."
    if not ctx.unique_labels(x):
        return "Values on the x axis repeat (the result has more than one grouping). Use the table."
    if chart_type in (ChartType.LINE, ChartType.AREA) or (chart_type == ChartType.COMPOSED and _is_time(column)):
        if not _is_time(column):
            return "A line or area chart needs an ordered time dimension on the x axis."
        if ctx.row_count < MIN_TREND_POINTS:
            return f"A trend needs at least {MIN_TREND_POINTS} periods."
    if chart_type == ChartType.AREA and any(v < 0 for name in series for v in ctx.present_numbers(name)):
        return "An area chart is not used for negative values."
    if len(series) > 1 and _different_scales(ctx, [c for name in series if (c := ctx.column(name)) is not None]):
        return "These measures are on different scales; they are not drawn on one value axis."
    if chart_type == ChartType.COMPOSED and len(series) < 2:
        return "A composed chart compares at least two measures."
    if chart_type in (ChartType.BAR, ChartType.COMPOSED) and ctx.distinct_count(x) > limits.max_categories:
        return f"A bar chart shows at most {limits.max_categories} categories. Use the table."
    if all(len(ctx.present_numbers(name)) == 0 for name in series):
        return "Every value is missing."
    return None


def _unsupported(column: ResultColumn | None) -> bool:
    return column is None or column.role == ColumnRole.UNSUPPORTED or column.data_type in UNSUPPORTED_TYPES


def _is_time(column: ResultColumn | None) -> bool:
    return column is not None and column.role == ColumnRole.TIME


# --- recommendation -----------------------------------------------------------------------------------------


def recommend(ctx: VisualizationContext, limits: VisualizationLimits) -> list[Recommendation]:
    """Suitable visualizations, best first. The first one is the primary view; an empty list means no rows."""
    if ctx.row_count == 0:
        return []
    measures = ctx.measures()
    times = ctx.table.by_role(ColumnRole.TIME)
    categories = ctx.table.by_role(ColumnRole.CATEGORY)
    dimensions = [*times, *categories]
    intent_type = ctx.intent.intent_type if ctx.intent is not None else None

    if intent_type == IntentType.DETAIL_LOOKUP:
        return [_table(ctx, limits, "The question asks for detailed records, which a table shows exactly.")]
    if not measures:
        return [_table(ctx, limits, "The result has no numeric measure to chart, so it is shown as a table.")]
    if ctx.row_count == 1:
        return [_kpi(ctx, measures)]

    recs: list[Recommendation] = []
    series = [m.name for m in measures[: limits.max_series]]
    if len(dimensions) == 1 and times:
        recs = _time_charts(ctx, times[0], measures, series, limits)
    elif len(dimensions) == 1 and categories:
        recs = _category_charts(ctx, categories[0], measures, series, limits, intent_type)
    elif not dimensions and len(measures) >= 2:
        recs = _scatter(ctx, measures, limits)

    if not recs:
        return [_table(ctx, limits, _table_reason(ctx, dimensions, measures, limits))]
    for rank, rec in enumerate(recs):
        rec.rank = rank
        rec.primary = rank == 0 or rec.primary
        rec.alternatives = alternatives(ctx, rec, limits)
    if len(measures) > limits.max_series:
        recs[0].notes.append(f"Only the first {limits.max_series} measures are drawn; the table shows all columns.")
    return recs


def _time_charts(ctx: VisualizationContext, time: ResultColumn, measures: list[ResultColumn], series: list[str],
                 limits: VisualizationLimits) -> list[Recommendation]:
    if chart_problem(ctx, ChartType.LINE, x=time.name, series=series[:1], limits=limits) is not None:
        return []
    if len(series) >= 2 and _different_scales(ctx, measures[: len(series)]):
        # Never two value scales on one chart: one line chart per measure, each on its own axis.
        return [Recommendation(ChartType.LINE, x=time.name, series=[name], primary=True,
                               reason=(f"The measures are on different scales, so {_name_of(ctx, name)} over "
                                       f"{_name(time)} has its own chart."))
                for name in series
                if chart_problem(ctx, ChartType.LINE, x=time.name, series=[name], limits=limits) is None]
    if len(series) >= 2 and chart_problem(ctx, ChartType.COMPOSED, x=time.name, series=series, limits=limits) is None:
        return [Recommendation(
            ChartType.COMPOSED, x=time.name, series=series,
            reason=(f"The measures share a scale and change over {_name(time)}, so the first is drawn as bars and the "
                    "others as lines on the same axis."))]
    what = "measures change" if len(series) > 1 else f"{_name_of(ctx, series[0])} changes"
    return [Recommendation(ChartType.LINE, x=time.name, series=series,
                           reason=f"The result shows how {what} over {_name(time)}, an ordered time dimension.")]


def _category_charts(ctx: VisualizationContext, category: ResultColumn, measures: list[ResultColumn], series: list[str],
                     limits: VisualizationLimits, intent_type: IntentType | None) -> list[Recommendation]:
    recs: list[Recommendation] = []
    if len(series) > 1 and _different_scales(ctx, measures[: len(series)]):
        # Never two value scales on one chart: one bar chart per measure.
        return [Recommendation(ChartType.BAR, x=category.name, series=[name], orientation=_orientation(ctx, category),
                               reason=(f"The measures are on different scales, so {_name_of(ctx, name)} by "
                                       f"{_name(category)} has its own chart."))
                for name in series
                if chart_problem(ctx, ChartType.BAR, x=category.name, series=[name], limits=limits) is None]
    if chart_problem(ctx, ChartType.BAR, x=category.name, series=series, limits=limits) is None:
        horizontal = (ctx.distinct_count(category.name) > HORIZONTAL_BAR_CATEGORIES
                      or ctx.max_label_length(category.name) > HORIZONTAL_BAR_LABEL_LENGTH)
        what = "measures" if len(series) > 1 else _name_of(ctx, series[0])
        recs.append(Recommendation(
            ChartType.BAR, x=category.name, series=series, orientation="horizontal" if horizontal else "vertical",
            reason=f"The result compares {what} across {ctx.distinct_count(category.name)} {_name(category)} "
                   "categories."))
    measure = measures[0]
    if len(series) == 1 and chart_problem(ctx, ChartType.DONUT, category=category.name, series=[measure.name],
                                          limits=limits) is None:
        share = intent_type == IntentType.DISTRIBUTION or is_percentage(measure)
        donut = Recommendation(
            ChartType.DONUT, category=category.name, series=[measure.name], primary=share or not recs,
            reason=(f"Each {_name(category)} is a part of a complete, non-negative total of {_name(measure)}, with "
                    f"{ctx.distinct_count(category.name)} categories."))
        recs = [donut, *recs] if share else [*recs, donut]
    return recs


def _orientation(ctx: VisualizationContext, category: ResultColumn) -> str:
    horizontal = (ctx.distinct_count(category.name) > HORIZONTAL_BAR_CATEGORIES
                  or ctx.max_label_length(category.name) > HORIZONTAL_BAR_LABEL_LENGTH)
    return "horizontal" if horizontal else "vertical"


def _scatter(ctx: VisualizationContext, measures: list[ResultColumn], limits: VisualizationLimits) -> list[Recommendation]:
    x, y = measures[0].name, measures[1].name
    if chart_problem(ctx, ChartType.SCATTER, x=x, series=[y], limits=limits) is not None:
        return []
    return [Recommendation(ChartType.SCATTER, x=x, series=[y], notes=[SCATTER_NOTE],
                           reason=f"The result pairs two numeric measures ({_name(measures[0])} and "
                                  f"{_name(measures[1])}) per row.")]


def _kpi(ctx: VisualizationContext, measures: list[ResultColumn]) -> Recommendation:
    names = [m.name for m in measures[:MAX_KPIS]]
    reason = ("The result is a single value." if len(names) == 1
              else f"The result is one row with {len(names)} single-value metrics.")
    return Recommendation(ChartType.KPI, series=names, reason=reason, alternatives=[ChartType.TABLE])


def _table(ctx: VisualizationContext, limits: VisualizationLimits, reason: str) -> Recommendation:
    return Recommendation(ChartType.TABLE, columns=ctx.column_names[:100], reason=reason)


def _table_reason(ctx: VisualizationContext, dimensions: list[ResultColumn], measures: list[ResultColumn],
                  limits: VisualizationLimits) -> str:
    if ctx.row_count > limits.max_chart_points:
        return (f"The result has {ctx.row_count} rows, more than a chart can show clearly "
                f"({limits.max_chart_points}), so it is shown as a paged table.")
    if len(dimensions) > 1:
        return "The result is grouped by more than one dimension, so a table shows it without hiding combinations."
    if dimensions:
        problem = chart_problem(ctx, ChartType.BAR, x=dimensions[0].name, series=[measures[0].name], limits=limits)
        if problem:
            return problem
    return "No chart type fits this result's structure without misleading, so it is shown as a table."


def alternatives(ctx: VisualizationContext, rec: Recommendation, limits: VisualizationLimits) -> list[ChartType]:
    """Chart types the same columns can be switched to (each checked against the data), then the table."""
    if rec.chart_type in (ChartType.TABLE, ChartType.KPI):
        return [ChartType.TABLE] if rec.chart_type == ChartType.KPI else []
    x = rec.x or rec.category
    options: list[ChartType] = []
    for chart_type in (ChartType.BAR, ChartType.LINE, ChartType.AREA, ChartType.COMPOSED, ChartType.PIE,
                       ChartType.DONUT):
        if chart_type == rec.chart_type:
            continue
        if rec.chart_type == ChartType.SCATTER:
            break
        if chart_problem(ctx, chart_type, x=x, series=rec.series, category=x, limits=limits) is None:
            options.append(chart_type)
    return [*options, ChartType.TABLE]


def _different_scales(ctx: VisualizationContext, measures: list[ResultColumn]) -> bool:
    formats = {column_format(m, ctx.prefs) for m in measures}
    if len(formats - {FormattingType.DECIMAL, FormattingType.INTEGER}) > 1 or (
            formats & {FormattingType.PERCENTAGE} and len(formats) > 1):
        return True
    peaks = [max((abs(v) for v in ctx.present_numbers(m.name)), default=Decimal(0)) for m in measures]
    peaks = [p for p in peaks if p > 0]
    return len(peaks) >= 2 and max(peaks) / min(peaks) >= SCALE_RATIO


def _name(column: ResultColumn) -> str:
    return (column.metric_name or column.display_name or column.name).lower()


def _name_of(ctx: VisualizationContext, name: str) -> str:
    column = ctx.column(name)
    return _name(column) if column is not None else name
