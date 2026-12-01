"""Server-side chart images from a validated configuration and the delivered rows (Module 16).

The same rules as the browser's charts (``features/visualizations/data.ts``):
rows come only from the re-authorized result; the configuration's local
filters and sorting are applied to those rows; at most the configuration's
point limit is plotted (and the image says so when more exist); a missing value
is a gap, never zero; the 8-colour palette is used in its fixed order. Rendering
uses matplotlib's object API with the Agg canvas (no global state, no display).
"""

import io
import json
import math
from decimal import Decimal
from typing import Any

import matplotlib

matplotlib.use("Agg")

from matplotlib.figure import Figure  # noqa: E402
from matplotlib.ticker import FuncFormatter  # noqa: E402

from app.ai.answers.formatters.values import FormattingPreferences, FormattingType, format_number  # noqa: E402
from app.ai.answers.services.calculations import to_decimal  # noqa: E402
from app.ai.visualizations.schemas.config import (  # noqa: E402
    ChartType,
    KPIConfig,
    LocalFilter,
    ScatterChartConfig,
    SortingSpec,
    VisualizationConfig,
)
from app.exports.generators.base import Deadline, GenerationError  # noqa: E402

# The design system's categorical palette (light theme), in fixed order.
PALETTE = ("#257de0", "#f47230", "#00b894", "#f2a600", "#ee7fac", "#008a17", "#6a4ce2", "#ec4647")
_LABEL_LIMIT = 40
_INK, _MUTED, _GRID = "#1f2937", "#6b7280", "#e5e7eb"


def _number(value: Any) -> float | None:
    if isinstance(value, bool) or value is None:
        return None
    number = to_decimal(value)
    if number is None:
        return None
    result = float(number)
    return result if math.isfinite(result) else None


def _key(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, (dict, list)):
        return json.dumps(value, separators=(",", ":"), ensure_ascii=False)
    if isinstance(value, bool):
        return "true" if value else "false"
    return str(value)


def _same(value: Any, wanted: Any) -> bool:
    if value is None or isinstance(value, (dict, list)):
        return False
    if type(value) is type(wanted):
        return bool(value == wanted)
    left, right = _number(value), _number(wanted)
    return left == right if left is not None and right is not None else str(value) == str(wanted)


def _compare(a: Any, b: Any) -> int:
    x, y = _number(a), _number(b)
    if x is not None and y is not None:
        return (x > y) - (x < y)
    ka, kb = _key(a), _key(b)
    return (ka > kb) - (ka < kb)


def apply_filters(rows: list[dict[str, Any]], filters: list[LocalFilter]) -> list[dict[str, Any]]:
    kept = rows
    for item in filters:
        if item.operator == "in":
            kept = [r for r in kept if any(_same(r.get(item.column), v) for v in item.values)]
        elif len(item.values) >= 2:
            low, high = item.values[0], item.values[1]
            kept = [r for r in kept if r.get(item.column) is not None
                    and _compare(r.get(item.column), low) >= 0 and _compare(r.get(item.column), high) <= 0]
    return kept


def sort_rows(rows: list[dict[str, Any]], sorting: SortingSpec | None) -> list[dict[str, Any]]:
    if sorting is None:
        return rows
    present = [r for r in rows if r.get(sorting.column) is not None]
    missing = [r for r in rows if r.get(sorting.column) is None]  # missing values stay last
    import functools

    present.sort(key=functools.cmp_to_key(lambda a, b: _compare(a.get(sorting.column), b.get(sorting.column))),
                 reverse=sorting.direction == "desc")
    return present + missing


def prepared_rows(config: VisualizationConfig, rows: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], int]:
    """(rows to plot, rows after filtering). Plotting stops at the configuration's point limit."""
    filtered = sort_rows(apply_filters(rows, config.filters), config.sorting)
    return filtered[: config.metadata.limits.max_chart_points], len(filtered)


def _short(text: str) -> str:
    return text if len(text) <= _LABEL_LIMIT else text[: _LABEL_LIMIT - 1] + "…"


def _axis_formatter(fmt: FormattingType | None, prefs: FormattingPreferences) -> FuncFormatter:
    def tick(value: float, _: int) -> str:
        number = Decimal(repr(float(value)))
        places = 0 if number == number.to_integral_value() else min(2, max(0, -number.normalize().as_tuple().exponent))  # type: ignore[operator]
        text = format_number(number, prefs, places=places)
        return text + "%" if fmt == FormattingType.PERCENTAGE else text

    return FuncFormatter(tick)


def _value_label(config: VisualizationConfig, prefs: FormattingPreferences) -> str:
    axis = config.y_axis
    label = axis.label if axis is not None else ", ".join(s.label for s in config.series if not s.hidden)
    fmt = axis.format if axis is not None else None
    if fmt == FormattingType.CURRENCY and prefs.currency:
        label = f"{label} ({prefs.currency})"
    return label


def _figure(title: str | None) -> Figure:
    figure = Figure(figsize=(10, 5.6), dpi=150, facecolor="white")
    if title:
        figure.suptitle(title, fontsize=13, color=_INK, x=0.02, ha="left", fontweight="bold")
    return figure


def _style(axes: Any) -> None:
    axes.set_facecolor("white")
    for side in ("top", "right"):
        axes.spines[side].set_visible(False)
    for side in ("left", "bottom"):
        axes.spines[side].set_color(_GRID)
    axes.tick_params(colors=_MUTED, labelsize=8)
    axes.grid(axis="y", color=_GRID, linewidth=0.6)
    axes.set_axisbelow(True)


def _notes(figure: Figure, config: VisualizationConfig, plotted: int, total: int) -> None:
    notes: list[str] = []
    if total > plotted:
        notes.append(f"Showing the first {plotted} of {total} points.")
    if not config.metadata.result_complete:
        notes.append(config.metadata.truncation_notice or "Partial result: not every matching row is included.")
    if config.filters:
        notes.append("Filtered as saved (applied to the delivered rows only).")
    if notes:
        figure.text(0.02, 0.01, " ".join(notes), fontsize=7.5, color=_MUTED, ha="left", va="bottom", wrap=True)


def render_chart_png(config: VisualizationConfig, rows: list[dict[str, Any]], prefs: FormattingPreferences, *,
                     deadline: Deadline, with_title: bool = True) -> bytes:
    """A PNG of the chart. ``with_title=False`` leaves the title to the surrounding document (as text)."""
    deadline.check()
    if config.chart_type == ChartType.TABLE:
        raise GenerationError("EXPORT_FORMAT_NOT_SUPPORTED", "A table view cannot be exported as an image. Use PDF.")
    figure = _figure(config.title if with_title else None)
    if isinstance(config, KPIConfig):
        _kpis(figure, config)
    else:
        plotted, total = prepared_rows(config, rows)
        if config.chart_type in (ChartType.PIE, ChartType.DONUT):
            _proportion(figure, config, plotted)
        elif isinstance(config, ScatterChartConfig):
            _scatter(figure, config, plotted, prefs)
        else:
            _cartesian(figure, config, plotted, prefs)
        _notes(figure, config, len(plotted), total)
    deadline.check()
    buffer = io.BytesIO()
    figure.savefig(buffer, format="png", facecolor="white")
    return buffer.getvalue()


def _x_values(config: VisualizationConfig, rows: list[dict[str, Any]]) -> list[str]:
    column = config.x_axis.column if config.x_axis is not None else config.category_field
    if column is None:
        return [str(i + 1) for i in range(len(rows))]
    return [_short(_key(r.get(column)) or "No value") for r in rows]


def _cartesian(figure: Figure, config: VisualizationConfig, rows: list[dict[str, Any]],
               prefs: FormattingPreferences) -> None:
    axes = figure.add_axes((0.08, 0.2, 0.9, 0.68))
    _style(axes)
    series = [s for s in config.series if not s.hidden]
    labels = _x_values(config, rows)
    positions = list(range(len(rows)))
    horizontal = getattr(config, "orientation", "vertical") == "horizontal"
    bars = [s for s in series if (s.kind.value if hasattr(s.kind, "value") else s.kind) == "bar"]
    width = 0.8 / max(len(bars), 1)
    bar_index = 0
    for spec in series:
        color = PALETTE[spec.color_index % len(PALETTE)]
        values = [_number(r.get(spec.column)) for r in rows]
        kind = spec.kind.value if hasattr(spec.kind, "value") else str(spec.kind)
        plot_values = [v if v is not None else math.nan for v in values]
        if kind == "bar":
            offsets = [p - 0.4 + width * (bar_index + 0.5) for p in positions]
            heights = [v if v is not None else 0.0 for v in values]
            if horizontal:
                drawn = axes.barh(offsets, heights, height=width, color=color, label=spec.label)
            else:
                drawn = axes.bar(offsets, heights, width=width, color=color, label=spec.label)
            for patch, value in zip(drawn.patches, values, strict=False):
                if value is None:  # a missing value is a gap, not a zero-height bar
                    patch.set_visible(False)
            bar_index += 1
        elif kind == "area":
            axes.plot(positions, plot_values, color=color, linewidth=1.8, label=spec.label)
            axes.fill_between(positions, plot_values, alpha=0.18, color=color)
        else:
            axes.plot(positions, plot_values, color=color, linewidth=1.8, marker="o", markersize=3, label=spec.label)
    fmt = config.y_axis.format if config.y_axis is not None else None
    if horizontal:
        axes.set_yticks(positions, labels)
        axes.invert_yaxis()
        axes.xaxis.set_major_formatter(_axis_formatter(fmt, prefs))
        axes.set_xlabel(_value_label(config, prefs), color=_MUTED, fontsize=9)
        axes.grid(axis="x", color=_GRID, linewidth=0.6)
        axes.grid(axis="y", visible=False)
    else:
        step = max(1, math.ceil(len(positions) / 24))
        axes.set_xticks(positions[::step], labels[::step], rotation=45 if len(rows) > 6 else 0,
                        ha="right" if len(rows) > 6 else "center")
        axes.yaxis.set_major_formatter(_axis_formatter(fmt, prefs))
        axes.set_ylabel(_value_label(config, prefs), color=_MUTED, fontsize=9)
        if config.x_axis is not None:
            axes.set_xlabel(config.x_axis.label, color=_MUTED, fontsize=9)
    if config.legend.show and len(series) > 1:
        axes.legend(fontsize=8, frameon=False, loc="upper left")


def _proportion(figure: Figure, config: VisualizationConfig, rows: list[dict[str, Any]]) -> None:
    axes = figure.add_axes((0.05, 0.12, 0.6, 0.76))
    spec = next((s for s in config.series if not s.hidden), None)
    if spec is None:
        raise GenerationError("EXPORT_CHART_EMPTY", "Every series of this chart is hidden, so there is nothing to draw.")
    labels: list[str] = []
    values: list[float] = []
    for label, row in zip(_x_values(config, rows), rows, strict=False):
        value = _number(row.get(spec.column))
        if value is not None and value > 0:
            labels.append(label)
            values.append(value)
    if not values:
        raise GenerationError("EXPORT_CHART_EMPTY", "This chart has no values to draw.")
    colors = [PALETTE[i % len(PALETTE)] for i in range(len(values))]
    ring = {"width": 1 - getattr(config, "inner_radius_percent", 60) / 100} \
        if config.chart_type == ChartType.DONUT else None
    wedges, _texts, _auto = axes.pie(values, colors=colors, startangle=90, counterclock=False, autopct="%1.1f%%",
                                     pctdistance=0.8 if ring else 0.65, wedgeprops=ring,
                                     textprops={"fontsize": 8, "color": _INK})
    axes.set_aspect("equal")
    figure.legend(wedges, labels, loc="center right", fontsize=8, frameon=False, title=spec.label, title_fontsize=9)


def _scatter(figure: Figure, config: ScatterChartConfig, rows: list[dict[str, Any]],
             prefs: FormattingPreferences) -> None:
    axes = figure.add_axes((0.1, 0.2, 0.86, 0.68))
    _style(axes)
    spec = next((s for s in config.series if not s.hidden), None)
    if spec is None or config.x_axis is None:
        raise GenerationError("EXPORT_CHART_EMPTY", "This chart has no values to draw.")
    pairs = [(_number(r.get(config.x_axis.column)), _number(r.get(spec.column))) for r in rows]
    points = [(x, y) for x, y in pairs if x is not None and y is not None]
    axes.scatter([p[0] for p in points], [p[1] for p in points], color=PALETTE[spec.color_index % len(PALETTE)], s=14)
    axes.xaxis.set_major_formatter(_axis_formatter(config.x_axis.format, prefs))
    axes.yaxis.set_major_formatter(_axis_formatter(config.y_axis.format if config.y_axis else None, prefs))
    axes.set_xlabel(config.x_axis.label, color=_MUTED, fontsize=9)
    axes.set_ylabel(_value_label(config, prefs), color=_MUTED, fontsize=9)


def _kpis(figure: Figure, config: KPIConfig) -> None:
    count = len(config.kpis)
    columns = min(count, 3)
    lines = math.ceil(count / columns)
    for index, item in enumerate(config.kpis):
        col, line = index % columns, index // columns
        x = 0.04 + col * (0.92 / columns)
        y = 0.82 - line * (0.75 / lines)
        figure.text(x, y, _short(item.label), fontsize=10, color=_MUTED, ha="left", va="top")
        figure.text(x, y - 0.08, item.display, fontsize=20, color=_INK, ha="left", va="top", fontweight="bold")
    if not config.metadata.result_complete:
        figure.text(0.02, 0.01, config.metadata.truncation_notice or "Partial result.", fontsize=7.5, color=_MUTED)
