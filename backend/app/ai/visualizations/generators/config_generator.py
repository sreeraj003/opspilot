"""Recommendation -> structured ``VisualizationConfig`` (Module 15).

Everything here is deterministic: titles and labels come from the result's
column names and the intent's metric names (cleaned and shortened), formats
from the company's conventions, metadata from the actual result. ``canonical``
re-derives every server-owned part of a configuration a client sends back
(formatting, metadata, KPI values, alternatives), so a client can only change
presentation choices: title, description, chart type among the checked
alternatives, sorting, local filters, legend and hidden series.
"""

import uuid
from datetime import datetime
from typing import Any

from app.ai.answers.services.result_context import ResultColumn
from app.ai.understanding.schemas.intent import AggregationType, IntentType
from app.ai.visualizations.formatters.columns import column_format, display, exact_text, formatting_spec
from app.ai.visualizations.policies.limits import VisualizationLimits
from app.ai.visualizations.schemas.config import (
    CARTESIAN_TYPES,
    AxisScale,
    AxisSpec,
    ChartType,
    KPIItem,
    LegendSpec,
    LimitsView,
    SeriesKind,
    SeriesSpec,
    SortingSpec,
    TooltipSpec,
    VisualizationConfig,
    VisualizationMetadata,
    parse_config,
)
from app.ai.visualizations.services.context import VisualizationContext
from app.ai.visualizations.services.recommendation import (
    SCATTER_NOTE,
    Recommendation,
    alternatives,
    chart_problem,
    recommend,
)
from app.ai.visualizations.validators.safety import clean_label

_AGGREGATION_LABELS = {
    AggregationType.SUM: "Sum", AggregationType.COUNT: "Count", AggregationType.COUNT_DISTINCT: "Distinct count",
    AggregationType.AVERAGE: "Average", AggregationType.MIN: "Minimum", AggregationType.MAX: "Maximum",
}
_KIND = {ChartType.BAR: SeriesKind.BAR, ChartType.LINE: SeriesKind.LINE, ChartType.AREA: SeriesKind.AREA,
         ChartType.PIE: SeriesKind.SLICE, ChartType.DONUT: SeriesKind.SLICE, ChartType.SCATTER: SeriesKind.POINT}


class VisualizationGenerator:
    def __init__(self, ctx: VisualizationContext, limits: VisualizationLimits, *, now: datetime) -> None:
        self.ctx = ctx
        self.limits = limits
        self.now = now

    # --- generation ------------------------------------------------------------------------------------

    def generate(self) -> list[VisualizationConfig]:
        return [self.build(rec) for rec in recommend(self.ctx, self.limits)]

    def build(self, rec: Recommendation, *, visualization_id: uuid.UUID | None = None) -> VisualizationConfig:
        ctx = self.ctx
        body: dict[str, Any] = {
            "visualization_id": visualization_id or uuid.uuid4(),
            "execution_id": ctx.execution_id,
            "answer_id": ctx.answer_id,
            "chart_type": rec.chart_type,
            "title": self._title(rec),
            "description": clean_label(rec.reason, 600),
            "aggregation_label": self._aggregation(rec.series),
            "legend": LegendSpec(show=len(rec.series) > 1 or rec.chart_type in (ChartType.PIE, ChartType.DONUT)),
            "metadata": self._metadata(rec),
        }
        referenced: list[str] = []
        if rec.chart_type in CARTESIAN_TYPES:
            assert rec.x is not None
            x = self._col(rec.x)
            body["x_axis"] = AxisSpec(column=x.name, label=self._label(x), format=column_format(x, ctx.prefs),
                                      scale=AxisScale.TIME if rec.chart_type in (ChartType.LINE, ChartType.AREA)
                                      or x.role.value == "time" else AxisScale.CATEGORY)
            body["y_axis"] = self._y_axis(rec.series)
            body["series"] = [self._series(name, i, self._kind(rec, name)) for i, name in enumerate(rec.series)]
            body["tooltip"] = TooltipSpec(fields=[x.name, *rec.series])
            body["sorting"] = self._sorting(rec)
            referenced = [x.name, *rec.series]
            if rec.chart_type == ChartType.BAR:
                body["orientation"] = rec.orientation
        elif rec.chart_type in (ChartType.PIE, ChartType.DONUT):
            assert rec.category is not None
            body["category_field"] = rec.category
            body["series"] = [self._series(rec.series[0], 0, SeriesKind.SLICE)]
            body["tooltip"] = TooltipSpec(fields=[rec.category, rec.series[0]])
            body["sorting"] = SortingSpec(column=rec.series[0], direction="desc")
            referenced = [rec.category, rec.series[0]]
        elif rec.chart_type == ChartType.SCATTER:
            assert rec.x is not None
            x, y = self._col(rec.x), self._col(rec.series[0])
            body["x_axis"] = AxisSpec(column=x.name, label=self._label(x), scale=AxisScale.NUMBER,
                                      format=column_format(x, ctx.prefs))
            body["y_axis"] = AxisSpec(column=y.name, label=self._label(y), scale=AxisScale.NUMBER,
                                      format=column_format(y, ctx.prefs))
            body["series"] = [self._series(y.name, 0, SeriesKind.POINT)]
            label = next((c.name for c in ctx.table.columns if c.role.value in ("category", "identifier")), None)
            body["label_column"] = label
            body["tooltip"] = TooltipSpec(fields=[*([label] if label else []), x.name, y.name])
            referenced = [*([label] if label else []), x.name, y.name]
        elif rec.chart_type == ChartType.KPI:
            row = ctx.table.rows[0]
            items = []
            for name in rec.series:
                column = self._col(name)
                fmt = column_format(column, ctx.prefs)
                items.append(KPIItem(column=name, label=self._label(column), value=exact_text(row.get(name)),
                                     display=display(row.get(name), fmt, ctx.prefs)[:120], format=fmt))
            body["kpis"] = items
            body["tooltip"] = TooltipSpec(fields=list(rec.series))
            referenced = list(rec.series)
        else:  # table
            body["columns"] = rec.columns or ctx.column_names[:100]
            body["page_size"] = max(5, min(self.limits.table_page_size, 500))
            referenced = list(body["columns"])
        body["formatting"] = formatting_spec(ctx.table, ctx.prefs, referenced)
        return parse_config(_dump(body))

    # --- client edits ----------------------------------------------------------------------------------

    def switch(self, config: VisualizationConfig, chart_type: ChartType) -> VisualizationConfig:
        """The same columns drawn as another chart type; refused when the data does not support it."""
        rec = self.recommendation_of(config)
        if chart_type == rec.chart_type:
            return config
        if chart_type == ChartType.TABLE:
            target = Recommendation(ChartType.TABLE, columns=self.ctx.column_names[:100], reason=_table_reason())
        else:
            x = rec.x or rec.category
            problem = chart_problem(self.ctx, chart_type, x=x, series=rec.series, category=x, limits=self.limits)
            if problem is not None or chart_type in (ChartType.KPI, ChartType.SCATTER):
                raise ChartSwitchError(problem or "These columns cannot be shown as that chart type.")
            target = Recommendation(chart_type, x=x if chart_type not in (ChartType.PIE, ChartType.DONUT) else None,
                                    category=x if chart_type in (ChartType.PIE, ChartType.DONUT) else None,
                                    series=list(rec.series), reason=config.metadata.reason)
        target.alternatives = []
        built = self.build(target, visualization_id=config.visualization_id)
        built.title = config.title
        return built

    def recommendation_of(self, config: VisualizationConfig) -> Recommendation:
        series = [s.column for s in config.series]
        if config.chart_type == ChartType.KPI:
            series = [k.column for k in config.kpis]  # type: ignore[attr-defined]
        x = config.x_axis.column if config.x_axis is not None else None
        return Recommendation(
            ChartType(config.chart_type), reason=config.metadata.reason, x=x, series=series,
            category=config.category_field,
            columns=list(getattr(config, "columns", [])), orientation=getattr(config, "orientation", "vertical"),
        )

    def canonical(self, config: VisualizationConfig, *, visualization_id: uuid.UUID,
                  answer_id: uuid.UUID | None) -> VisualizationConfig:
        """Server-owned parts re-derived from the actual result; presentation choices kept."""
        rec = self.recommendation_of(config)
        rec.primary, rec.rank = config.metadata.primary, config.metadata.rank
        rebuilt = self.build(rec, visualization_id=visualization_id)
        body = config.model_dump(mode="json")
        server = rebuilt.model_dump(mode="json")
        for key in ("formatting", "metadata", "execution_id", "visualization_id", "config_version"):
            body[key] = server[key]
        body["answer_id"] = str(answer_id) if answer_id else None
        if config.chart_type == ChartType.KPI:
            by_column = {k["column"]: k for k in server["kpis"]}
            body["kpis"] = [{**by_column[k["column"]], "label": k["label"]} if k["column"] in by_column else k
                            for k in body["kpis"]]
        # Formats for every column the configuration names (server decided), in order.
        names = parse_config(body).referenced_columns()
        body["formatting"] = _dump(formatting_spec(self.ctx.table, self.ctx.prefs, names))
        body["metadata"]["alternatives"] = [a.value for a in _alternatives_for(self, rec)]
        return parse_config(body)

    # --- parts -------------------------------------------------------------------------------------------

    def _col(self, name: str) -> ResultColumn:
        column = self.ctx.column(name)
        if column is None:
            raise ChartSwitchError("The configuration refers to a column that is not in the result.")
        return column

    def _label(self, column: ResultColumn) -> str:
        text = column.metric_name or column.display_name or column.name
        return clean_label(text[:1].upper() + text[1:], self.limits.max_label_length)

    def _kind(self, rec: Recommendation, name: str) -> SeriesKind:
        if rec.chart_type == ChartType.COMPOSED:
            return SeriesKind.BAR if name == rec.series[0] else SeriesKind.LINE
        return _KIND[rec.chart_type]

    def _series(self, name: str, index: int, kind: SeriesKind) -> SeriesSpec:
        return SeriesSpec(column=name, label=self._label(self._col(name)), kind=kind, color_index=index % 8)

    def _y_axis(self, series: list[str]) -> AxisSpec:
        first = self._col(series[0])
        label = self._label(first) if len(series) == 1 else clean_label(
            ", ".join(self._label(self._col(s)) for s in series), self.limits.max_label_length)
        return AxisSpec(column=first.name, label=label, scale=AxisScale.NUMBER, format=column_format(first, self.ctx.prefs))

    def _sorting(self, rec: Recommendation) -> SortingSpec | None:
        assert rec.x is not None
        x = self._col(rec.x)
        if x.role.value == "time":
            return SortingSpec(column=x.name, direction="asc")
        intent = self.ctx.intent
        if intent is not None and intent.aggregation.sorting:
            # Keep the order the question asked for when it names a plotted measure.
            for spec in intent.aggregation.sorting:
                for name in rec.series:
                    column = self._col(name)
                    if spec.target.lower() in {name.lower(), (column.metric_name or "").lower()}:
                        return SortingSpec(column=name, direction=spec.direction.value)  # type: ignore[arg-type]
        if intent is not None and intent.intent_type == IntentType.RANKING or rec.chart_type == ChartType.BAR:
            return SortingSpec(column=rec.series[0], direction="desc")
        return None

    def _aggregation(self, series: list[str]) -> str | None:
        aggregations = {c.aggregation for name in series if (c := self.ctx.column(name)) is not None and c.aggregation}
        if len(aggregations) == 1:
            return _AGGREGATION_LABELS.get(next(iter(aggregations)))  # type: ignore[arg-type]
        return None

    def _title(self, rec: Recommendation) -> str:
        ctx, n = self.ctx, self.limits.max_label_length * 2
        labels = [self._label(self._col(s)) for s in rec.series]
        what = labels[0] if len(labels) == 1 else (" and ".join(labels) if len(labels) == 2 else "Measures")
        if rec.chart_type in CARTESIAN_TYPES and rec.x:
            return clean_label(f"{what} by {self._label(self._col(rec.x)).lower()}", n)
        if rec.chart_type in (ChartType.PIE, ChartType.DONUT) and rec.category:
            return clean_label(f"Share of {what.lower()} by {self._label(self._col(rec.category)).lower()}", n)
        if rec.chart_type == ChartType.SCATTER and rec.x:
            return clean_label(f"{labels[0]} against {self._label(self._col(rec.x)).lower()}", n)
        if rec.chart_type == ChartType.KPI:
            return clean_label(what if len(labels) <= 2 else "Key metrics", n)
        question = ctx.intent.original_question if ctx.intent is not None else ""
        return clean_label(question or "Result details", n)

    def _metadata(self, rec: Recommendation) -> VisualizationMetadata:
        ctx, limits = self.ctx, self.limits
        notes = list(rec.notes)
        if rec.chart_type == ChartType.SCATTER and SCATTER_NOTE not in notes:
            notes.append(SCATTER_NOTE)
        return VisualizationMetadata(
            row_count=ctx.row_count, rows_plotted=ctx.row_count, result_complete=ctx.complete,
            truncation_notice=ctx.truncation_notice(), reason=clean_label(rec.reason, 400), primary=rec.primary,
            rank=min(rec.rank, 100), alternatives=list(rec.alternatives), notes=[clean_label(n, 400) for n in notes],
            data_as_of=ctx.data_as_of, generated_at=self.now,
            limits=LimitsView(max_chart_points=limits.max_chart_points, max_categories=limits.max_categories,
                              max_series=limits.max_series, table_page_size=limits.table_page_size),
        )


class ChartSwitchError(ValueError):
    """The requested chart type or column does not fit the actual result (message is safe to show)."""


def _table_reason() -> str:
    return "Shown as a table with the exact delivered values."


def _alternatives_for(generator: VisualizationGenerator, rec: Recommendation) -> list[ChartType]:
    return alternatives(generator.ctx, rec, generator.limits)


def _dump(value: Any) -> Any:
    """Pydantic parts to plain JSON-compatible data (so the strict union parser sees one shape)."""
    if hasattr(value, "model_dump"):
        return value.model_dump(mode="json")
    if isinstance(value, dict):
        return {k: _dump(v) for k, v in value.items() if v is not None or k in ("answer_id",)}
    if isinstance(value, list):
        return [_dump(v) for v in value]
    if isinstance(value, uuid.UUID):
        return str(value)
    if isinstance(value, datetime):
        return value.isoformat()
    if hasattr(value, "value") and not isinstance(value, (int, float, str)):
        return value.value
    return value
