"""The deterministic insight engine and fact registry (Module 13).

Everything here is plain code over the actual result rows, using the
calculation engine (``Decimal``). It produces:

* **facts**: numbered statements (``F1``, ``F2``...) with exact values and
  display text. They are the only numbers the model is given beyond the rows,
  the only facts a finding may cite, and the reference set the factual
  validator checks every number against;
* **metrics, comparisons, trends, rankings and distributions** for the answer;
* **backend findings**, used when the model is unavailable or its text fails
  validation.

Rules (docs/ANSWER_GENERATION.md section 7):

* Trend: needs at least ``MIN_TREND_POINTS`` (3) periods with values, in period
  order, with unique period labels. *Stable* when every adjacent change is
  within +/-``STABLE_THRESHOLD_PERCENT`` (2%); *increasing* / *decreasing* when
  every adjacent change moves the same way (or not at all); otherwise
  *fluctuating*. A *notable change* is an adjacent change of at least
  ``NOTABLE_CHANGE_PERCENT`` (20%); it is a size threshold, not a statistical
  significance test.
* Comparison: the latest period against the one before it (two or more periods),
  or a single row's current/previous column pair.
* Ranking: highest and lowest (top/bottom ``RANK_SIZE``) among rows with a value;
  ties are flagged. On an incomplete result it covers the returned rows only.
* Distribution: shares of the total, only when the result is complete, every
  value is present and none is negative.
* Totals: only for additive measures (sum or count, or unspecified) of a
  complete result with unique dimension values.
* No causes, no forecasts and no significance claims are produced.
"""

from dataclasses import dataclass, field
from decimal import Decimal
from enum import StrEnum

from app.ai.answers.formatters.values import FormattingPreferences, FormattingType, format_value
from app.ai.answers.schemas.answer import (
    ChartSuggestion,
    Comparison,
    DataLimitation,
    DataPoint,
    Distribution,
    FindingType,
    KeyFinding,
    LimitationCode,
    Metric,
    PeriodChange,
    RankedItem,
    Ranking,
    ShareItem,
    StatementType,
    Trend,
    TrendDirection,
)
from app.ai.answers.services import calculations as calc
from app.ai.answers.services.calculations import CalcStatus, Direction
from app.ai.answers.services.result_context import ColumnRole, ResultColumn, ResultTable, label_text, norm, period_key
from app.ai.answers.validators.sufficiency import Assessment, ResultShape
from app.ai.understanding.schemas.intent import AggregationType, BusinessIntent

MIN_TREND_POINTS = 3
STABLE_THRESHOLD_PERCENT = Decimal(2)
NOTABLE_CHANGE_PERCENT = Decimal(20)
RANK_SIZE = 3
MAX_MEASURES = 5
MAX_SHARE_ITEMS = 20
MAX_TREND_POINTS = 100
_NON_ADDITIVE_WORDS = ("avg", "average", "mean", "rate", "ratio", "pct", "percent", "share", "margin", "median",
                       "min", "max", "price", "per_")
_PREVIOUS_WORDS = ("previous", "prior", "last", "before", "old", "baseline")
_CURRENT_WORDS = ("current", "this", "now", "new", "latest")


class FactKind(StrEnum):
    VALUE = "value"
    TOTAL = "total"
    AVERAGE = "average"
    MINIMUM = "minimum"
    MAXIMUM = "maximum"
    COUNT = "count"
    ROW_COUNT = "row_count"
    ABSOLUTE_CHANGE = "absolute_change"
    PERCENTAGE_CHANGE = "percentage_change"
    SHARE = "share"
    TREND = "trend"


PERCENT_KINDS = frozenset({FactKind.PERCENTAGE_CHANGE, FactKind.SHARE})
DIRECTIONAL_KINDS = frozenset({FactKind.ABSOLUTE_CHANGE, FactKind.PERCENTAGE_CHANGE, FactKind.TREND})


@dataclass(slots=True)
class Fact:
    id: str
    kind: FactKind
    statement: str
    value: Decimal | None
    display: str
    formatting: FormattingType
    metric_column: str | None = None
    rows: list[int] = field(default_factory=list)
    direction: str | None = None  # Direction or TrendDirection value
    label: str | None = None

    def payload(self) -> dict[str, object]:
        body: dict[str, object] = {"id": self.id, "kind": self.kind.value, "statement": self.statement}
        if self.value is not None:
            body["value"] = format(self.value, "f")
            body["display"] = self.display
        if self.metric_column:
            body["column"] = self.metric_column
        if self.direction:
            body["direction"] = self.direction
        if self.rows:
            body["rows"] = self.rows[:20]
        return body


@dataclass(slots=True)
class InsightBundle:
    facts: list[Fact] = field(default_factory=list)
    metrics: list[Metric] = field(default_factory=list)
    comparisons: list[Comparison] = field(default_factory=list)
    trends: list[Trend] = field(default_factory=list)
    rankings: list[Ranking] = field(default_factory=list)
    distributions: list[Distribution] = field(default_factory=list)
    findings: list[KeyFinding] = field(default_factory=list)
    limitations: list[DataLimitation] = field(default_factory=list)
    chart: ChartSuggestion | None = None

    def fact(self, fact_id: str) -> Fact | None:
        return next((f for f in self.facts if f.id == fact_id), None)


def _cap(text: str) -> str:
    return text[:1].upper() + text[1:]


def _text(value: Decimal | None) -> str | None:
    return None if value is None else format(value, "f")


class _Builder:
    def __init__(self, table: ResultTable, assessment: Assessment, prefs: FormattingPreferences,
                 intent: BusinessIntent | None) -> None:
        self.table = table
        self.assessment = assessment
        self.prefs = prefs
        self.intent = intent
        self.bundle = InsightBundle()

    # --- helpers -------------------------------------------------------------------------------

    def fact(self, kind: FactKind, statement: str, value: Decimal | None, formatting: FormattingType, *,
             column: str | None = None, rows: list[int] | None = None, direction: str | None = None,
             label: str | None = None) -> Fact:
        fact = Fact(id=f"F{len(self.bundle.facts) + 1}", kind=kind, statement=_cap(statement), value=value,
                    display=self.show(value, formatting), formatting=formatting, metric_column=column,
                    rows=rows or [], direction=direction, label=label)
        self.bundle.facts.append(fact)
        return fact

    def show(self, value: object, formatting: FormattingType) -> str:
        return format_value(value, formatting, self.prefs)

    def pct(self, value: Decimal | None) -> str:
        if value is None:
            return "not applicable"
        return self.show(abs(value), FormattingType.PERCENTAGE)

    def name(self, column: ResultColumn) -> str:
        return column.metric_name or column.display_name

    def unit(self, column: ResultColumn) -> str | None:
        if column.formatting == FormattingType.CURRENCY:
            return self.prefs.currency
        return None

    def limitation(self, code: LimitationCode, message: str) -> None:
        if not any(item.code == code for item in [*self.bundle.limitations, *self.assessment.limitations]):
            self.bundle.limitations.append(DataLimitation(code=code, message=message, severity="info"))

    @property
    def scope(self) -> str:
        return "" if self.table.complete else " among the returned rows"

    # --- build ---------------------------------------------------------------------------------

    def build(self) -> InsightBundle:
        table = self.table
        rows = table.row_count
        self.fact(FactKind.ROW_COUNT, f"The result has {rows} {'row' if rows == 1 else 'rows'}.", Decimal(rows),
                  FormattingType.COUNT)
        if self.assessment.shape == ResultShape.EMPTY:
            return self.bundle
        measures = table.by_role(ColumnRole.MEASURE)[:MAX_MEASURES]
        if self.assessment.shape == ResultShape.SINGLE_ROW:
            self._single_row(measures)
        else:
            times = table.by_role(ColumnRole.TIME)
            categories = table.by_role(ColumnRole.CATEGORY)
            for measure in measures:
                if times:
                    self._over_time(measure, times[0])
                elif categories:
                    self._by_category(measure, categories[0])
                self._aggregates(measure, times[0] if times else (categories[0] if categories else None))
            self._chart(measures, times, categories)
        return self._finish()

    def _finish(self) -> InsightBundle:
        for finding in self.bundle.findings:
            finding.title, finding.explanation = _cap(finding.title), _cap(finding.explanation)
        for trend in self.bundle.trends:
            trend.observations = [_cap(o) for o in trend.observations]
        for metric in self.bundle.metrics:
            metric.name = _cap(metric.name)
        for comparison in self.bundle.comparisons:
            comparison.metric = _cap(comparison.metric)
        return self.bundle

    def _single_row(self, measures: list[ResultColumn]) -> None:
        row = self.table.rows[0]
        context = ", ".join(f"{c.display_name} {label_text(row.get(c.name))}"
                            for c in self.table.columns if c.role in (ColumnRole.CATEGORY, ColumnRole.TIME))[:200]
        for measure in measures:
            value = self.table.numbers(measure.name)[0]
            display = self.show(value, measure.formatting)
            where = f" ({context})" if context else ""
            statement = (f"{self.name(measure)}{where} is {display}." if value is not None
                         else f"{self.name(measure)}{where} has no value (null).")
            fact = self.fact(FactKind.VALUE, statement, value, measure.formatting, column=measure.name, rows=[0],
                             label=context or None)
            self.bundle.metrics.append(Metric(
                name=self.name(measure), value=_text(value), display_value=display, unit=self.unit(measure),
                formatting_type=measure.formatting, source_column=measure.name, calculation="value",
                label=context or None, supporting_rows=[0],
            ))
            if value is not None:
                self.bundle.findings.append(KeyFinding(
                    title=self.name(measure)[:160], explanation=statement, finding_type=FindingType.METRIC,
                    supporting_value=_text(value), supporting_display=display, supporting_column=measure.name,
                    supporting_rows=[0], fact_ids=[fact.id], source="backend",
                ))
        self._column_pair_comparison(measures)

    def _column_pair_comparison(self, measures: list[ResultColumn]) -> None:
        previous = [c for c in measures if any(w in norm(c.name).split("_") for w in _PREVIOUS_WORDS)]
        current = [c for c in measures if c not in previous and any(w in norm(c.name).split("_") for w in _CURRENT_WORDS)]
        if len(previous) != 1 or len(current) != 1:
            return
        cur_col, prev_col = current[0], previous[0]
        cur, prev = self.table.numbers(cur_col.name)[0], self.table.numbers(prev_col.name)[0]
        self._comparison(cur_col, cur_col.display_name, prev_col.display_name, cur, prev, [0], [0],
                         metric_name=cur_col.metric_name or cur_col.display_name)

    def _comparison(self, column: ResultColumn, current_label: str, previous_label: str, current: Decimal | None,
                    previous: Decimal | None, current_rows: list[int], previous_rows: list[int], *,
                    metric_name: str | None = None) -> None:
        change = calc.compare(current, previous)
        name = metric_name or self.name(column)
        fmt = column.formatting
        rows = sorted(set(previous_rows + current_rows))
        if change.absolute_change.ok:
            assert change.absolute_change.value is not None
            word = {Direction.INCREASE: "increased", Direction.DECREASE: "decreased"}.get(change.direction, "did not change")
            self.fact(FactKind.ABSOLUTE_CHANGE,
                      f"{name} {word} from {self.show(previous, fmt)} ({previous_label}) to {self.show(current, fmt)} "
                      f"({current_label}), a difference of {self.show(abs(change.absolute_change.value), fmt)}.",
                      change.absolute_change.value, fmt, column=column.name, rows=rows, direction=change.direction.value)
        if change.percentage_change.ok:
            self.fact(FactKind.PERCENTAGE_CHANGE,
                      f"The change in {name} from {previous_label} to {current_label} is "
                      f"{'+' if change.direction == Direction.INCREASE else '-' if change.direction == Direction.DECREASE else ''}"
                      f"{self.pct(change.percentage_change.value)}.",
                      change.percentage_change.value, FormattingType.PERCENTAGE, column=column.name, rows=rows,
                      direction=change.direction.value)
        elif change.percentage_change.status == CalcStatus.UNDEFINED and change.absolute_change.ok:
            self.limitation(LimitationCode.INCOMPLETE_COMPARISON,
                            f"The percentage change in {name} is not defined because the {previous_label} value is zero.")
        elif not change.absolute_change.ok:
            self.limitation(LimitationCode.INCOMPLETE_COMPARISON,
                            f"{name} cannot be compared between {previous_label} and {current_label} because a value "
                            "is missing.")
        pct_text = (self.pct(change.percentage_change.value) if change.percentage_change.ok
                    else "not applicable" if change.percentage_change.status == CalcStatus.UNDEFINED else "not available")
        comparison = Comparison(
            metric=name, source_column=column.name, current_label=current_label[:300], previous_label=previous_label[:300],
            current_value=_text(current), previous_value=_text(previous),
            absolute_change=_text(change.absolute_change.value), percentage_change=_text(change.percentage_change.value),
            percentage_change_status=change.percentage_change.status, direction=change.direction,
            current_display=self.show(current, fmt), previous_display=self.show(previous, fmt),
            absolute_change_display=(self.show(abs(change.absolute_change.value), fmt)
                                     if change.absolute_change.value is not None else "not available"),
            percentage_change_display=pct_text, supporting_rows=rows[:2],
        )
        self.bundle.comparisons.append(comparison)
        if change.absolute_change.ok:
            fact_ids = [f.id for f in self.bundle.facts[-2:] if f.kind in (FactKind.ABSOLUTE_CHANGE,
                                                                           FactKind.PERCENTAGE_CHANGE)]
            word = {Direction.INCREASE: "rose", Direction.DECREASE: "fell"}.get(change.direction, "was unchanged")
            pct_part = f" ({'+' if change.direction == Direction.INCREASE else '-'}{pct_text})" \
                if change.percentage_change.ok and change.direction != Direction.NO_CHANGE else ""
            self.bundle.findings.append(KeyFinding(
                title=f"{name}: {previous_label} to {current_label}"[:160],
                explanation=(f"{name} {word} from {comparison.previous_display} in {previous_label} to "
                             f"{comparison.current_display} in {current_label}{pct_part}."),
                finding_type=FindingType.COMPARISON, supporting_value=_text(change.absolute_change.value),
                supporting_display=comparison.absolute_change_display, supporting_column=column.name,
                supporting_rows=rows, fact_ids=fact_ids, source="backend",
            ))

    # --- over time -------------------------------------------------------------------------------

    def _over_time(self, measure: ResultColumn, time: ResultColumn) -> None:
        table = self.table
        raw_labels = [row.get(time.name) for row in table.rows]
        keys = [period_key(v) for v in raw_labels]
        if len(set(keys)) != len(keys):
            self.limitation(LimitationCode.DUPLICATE_DIMENSION_VALUES,
                            f"Some {time.display_name} values appear more than once (for example one row per "
                            "category), so no single trend or period comparison was calculated.")
            return
        order = sorted(range(table.row_count), key=lambda i: keys[i])
        values = table.numbers(measure.name)
        labels = [self.show(raw_labels[i], time.formatting) if time.formatting != FormattingType.TEXT
                  else label_text(raw_labels[i]) for i in range(table.row_count)]

        # Period-over-period: the latest period against the one before it.
        last, before = order[-1], order[-2]
        self._comparison(measure, labels[last], labels[before], values[last], values[before], [last], [before])

        points = [i for i in order if values[i] is not None]
        if len(points) < MIN_TREND_POINTS:
            return
        if len(points) < len(order):
            self.limitation(LimitationCode.NULL_VALUES,
                            f"Periods without a {self.name(measure)} value were left out of the trend.")
        changes: list[PeriodChange] = []
        step_pcts: list[Decimal | None] = []
        diffs: list[Decimal] = []
        for a, b in zip(points, points[1:], strict=False):
            change = calc.compare(values[b], values[a])
            assert change.absolute_change.value is not None
            diffs.append(change.absolute_change.value)
            step_pcts.append(change.percentage_change.value if change.percentage_change.ok else None)
            pct = change.percentage_change.value
            if pct is not None and abs(pct) >= NOTABLE_CHANGE_PERCENT:
                changes.append(PeriodChange(from_label=labels[a], to_label=labels[b],
                                            absolute_change=format(change.absolute_change.value, "f"),
                                            percentage_change=_text(pct), direction=change.direction))
        if all(p is not None and abs(p) <= STABLE_THRESHOLD_PERCENT for p in step_pcts) or all(d == 0 for d in diffs):
            direction = TrendDirection.STABLE
        elif all(d >= 0 for d in diffs):
            direction = TrendDirection.INCREASING
        elif all(d <= 0 for d in diffs):
            direction = TrendDirection.DECREASING
        else:
            direction = TrendDirection.FLUCTUATING
        first, final = points[0], points[-1]
        overall = calc.compare(values[final], values[first])
        name, fmt = self.name(measure), measure.formatting
        ups, downs = sum(1 for d in diffs if d > 0), sum(1 for d in diffs if d < 0)
        observations = [
            f"{name} went from {self.show(values[first], fmt)} in {labels[first]} to {self.show(values[final], fmt)} "
            f"in {labels[final]} across {len(points)} periods.",
            f"It rose in {ups} and fell in {downs} of {len(diffs)} period-to-period changes.",
        ]
        if overall.percentage_change.ok and overall.direction != Direction.NO_CHANGE:
            observations.append(
                f"The overall change is {'+' if overall.direction == Direction.INCREASE else '-'}"
                f"{self.pct(overall.percentage_change.value)}.")
        for change in changes[:3]:
            observations.append(
                f"Notable change from {change.from_label} to {change.to_label}: "
                f"{'+' if change.direction == Direction.INCREASE else '-'}"
                f"{self.pct(Decimal(change.percentage_change) if change.percentage_change else None)}.")
        trend_fact = self.fact(FactKind.TREND, f"{name} is {direction.value} over {labels[first]} to {labels[final]} "
                               f"({len(points)} periods).", None, fmt, column=measure.name, rows=points,
                               direction=direction.value)
        if overall.absolute_change.ok and len(points) > 2:
            assert overall.absolute_change.value is not None
            self.fact(FactKind.ABSOLUTE_CHANGE,
                      f"From {labels[first]} to {labels[final]}, {name} changed by "
                      f"{self.show(abs(overall.absolute_change.value), fmt)}.",
                      overall.absolute_change.value, fmt, column=measure.name, rows=[first, final],
                      direction=overall.direction.value)
            if overall.percentage_change.ok:
                self.fact(FactKind.PERCENTAGE_CHANGE,
                          f"From {labels[first]} to {labels[final]}, {name} changed by "
                          f"{'+' if overall.direction == Direction.INCREASE else '-'}"
                          f"{self.pct(overall.percentage_change.value)}.",
                          overall.percentage_change.value, FormattingType.PERCENTAGE, column=measure.name,
                          rows=[first, final], direction=overall.direction.value)
        for change in changes[:5]:
            pct = Decimal(change.percentage_change) if change.percentage_change else None
            self.fact(FactKind.PERCENTAGE_CHANGE,
                      f"{name} changed by {'+' if change.direction == Direction.INCREASE else '-'}{self.pct(pct)} "
                      f"from {change.from_label} to {change.to_label}.", pct, FormattingType.PERCENTAGE,
                      column=measure.name, direction=change.direction.value)
        trend = Trend(
            metric=name, source_column=measure.name, time_dimension=time.name, direction=direction,
            observations=observations,
            supporting_data_points=[DataPoint(label=labels[i], value=_text(values[i]), display=self.show(values[i], fmt),
                                              row_index=i) for i in points[:MAX_TREND_POINTS]],
            notable_changes=changes[:20], overall_change=_text(overall.absolute_change.value),
            overall_percentage_change=_text(overall.percentage_change.value),
        )
        self.bundle.trends.append(trend)
        self.bundle.findings.append(KeyFinding(
            title=f"{name} trend: {direction.value}"[:160], explanation=" ".join(observations[:3]),
            finding_type=FindingType.TREND, supporting_column=measure.name, supporting_rows=points[:50],
            fact_ids=[trend_fact.id], source="backend",
        ))

    # --- by category -------------------------------------------------------------------------------

    def _by_category(self, measure: ResultColumn, category: ResultColumn) -> None:
        table = self.table
        labels = table.labels(category.name)
        if len(set(labels)) != len(labels):
            self.limitation(LimitationCode.DUPLICATE_DIMENSION_VALUES,
                            f"Some {category.display_name} values appear more than once, so rankings and shares by "
                            f"{category.display_name} were not calculated.")
            return
        values = table.numbers(measure.name)
        present = [i for i in range(table.row_count) if values[i] is not None]
        if len(present) < 2:
            return
        name, fmt = self.name(measure), measure.formatting
        ordered = sorted(present, key=lambda i: (-values[i], i))  # type: ignore[operator]
        size = min(RANK_SIZE, len(ordered))
        top = [RankedItem(rank=r + 1, label=labels[i], value=format(values[i], "f"),  # type: ignore[arg-type]
                          display=self.show(values[i], fmt), row_index=i) for r, i in enumerate(ordered[:size])]
        lowest = list(reversed(ordered))[:size]
        bottom = [RankedItem(rank=len(ordered) - r, label=labels[i], value=format(values[i], "f"),  # type: ignore[arg-type]
                             display=self.show(values[i], fmt), row_index=i) for r, i in enumerate(lowest)]
        sorted_values = [values[i] for i in ordered]
        ties = len(set(sorted_values)) != len(sorted_values)
        ranking = Ranking(metric=name, source_column=measure.name, dimension=category.name, top=top, bottom=bottom,
                          complete=table.complete, has_ties=ties)
        self.bundle.rankings.append(ranking)
        hi, lo = ordered[0], ordered[-1]
        tie_hi = sum(1 for i in ordered if values[i] == values[hi]) > 1
        tie_lo = sum(1 for i in ordered if values[i] == values[lo]) > 1
        f_hi = self.fact(FactKind.MAXIMUM,
                         f"{labels[hi]} has the highest {name}{self.scope}: {self.show(values[hi], fmt)}"
                         f"{' (tied)' if tie_hi else ''}.", values[hi], fmt, column=measure.name, rows=[hi],
                         label=labels[hi])
        f_lo = self.fact(FactKind.MINIMUM,
                         f"{labels[lo]} has the lowest {name}{self.scope}: {self.show(values[lo], fmt)}"
                         f"{' (tied)' if tie_lo else ''}.", values[lo], fmt, column=measure.name, rows=[lo],
                         label=labels[lo])
        self.bundle.findings.append(KeyFinding(
            title=f"Highest {name}: {labels[hi]}"[:160],
            explanation=(f"{labels[hi]} has the highest {name}{self.scope} ({self.show(values[hi], fmt)}) and "
                         f"{labels[lo]} the lowest ({self.show(values[lo], fmt)})."),
            finding_type=FindingType.RANKING, supporting_value=format(values[hi], "f"),  # type: ignore[arg-type]
            supporting_display=self.show(values[hi], fmt), supporting_column=measure.name, supporting_rows=[hi, lo],
            fact_ids=[f_hi.id, f_lo.id], source="backend",
        ))
        self._distribution(measure, category, labels, values)

    def _distribution(self, measure: ResultColumn, category: ResultColumn, labels: list[str],
                      values: list[Decimal | None]) -> None:
        if not self.table.complete or not self._additive(measure):
            return
        shares = calc.contributions(values)
        if not shares.total.ok or not shares.parts:
            return
        assert shares.total.value is not None
        name, fmt = self.name(measure), measure.formatting
        items = sorted(shares.parts, key=lambda p: (-p.value, p.index))
        share_items = [ShareItem(label=labels[p.index], value=format(p.value, "f"), share=format(p.share.value, "f"),  # type: ignore[arg-type]
                                 display=self.show(p.value, fmt), share_display=self.pct(p.share.value),
                                 row_index=p.index) for p in items]
        top_share = items[0].share.value
        assert top_share is not None
        top_three = calc.total([p.share.value for p in items[:3]]) if len(items) > 3 else None
        distribution = Distribution(
            metric=name, source_column=measure.name, dimension=category.name, total=format(shares.total.value, "f"),
            total_display=self.show(shares.total.value, fmt), items=share_items[:MAX_SHARE_ITEMS],
            largest=share_items[0], smallest=share_items[-1], top_share=format(top_share, "f"),
            top_three_share=_text(top_three.value) if top_three is not None else None, category_count=len(items),
        )
        self.bundle.distributions.append(distribution)
        ids = []
        for item in share_items[:MAX_SHARE_ITEMS]:
            ids.append(self.fact(FactKind.SHARE, f"{item.label} accounts for {item.share_display} of total {name}.",
                                 Decimal(item.share), FormattingType.PERCENTAGE, column=measure.name,
                                 rows=[item.row_index], label=item.label).id)
        if top_three is not None and top_three.value is not None:
            ids.append(self.fact(FactKind.SHARE, f"The largest 3 of {len(items)} categories account for "
                                 f"{self.pct(top_three.value)} of total {name}.", top_three.value,
                                 FormattingType.PERCENTAGE, column=measure.name,
                                 rows=[p.index for p in items[:3]]).id)
        largest = share_items[0]
        self.bundle.findings.append(KeyFinding(
            title=f"Largest share of {name}: {largest.label}"[:160],
            explanation=(f"{largest.label} accounts for {largest.share_display} of total {name} "
                         f"({distribution.total_display}) across {len(items)} categories."),
            finding_type=FindingType.DISTRIBUTION, supporting_value=largest.share, supporting_display=largest.share_display,
            supporting_column=measure.name, supporting_rows=[largest.row_index], fact_ids=ids[:1], source="backend",
        ))

    # --- aggregates and chart -------------------------------------------------------------------------

    def _additive(self, measure: ResultColumn) -> bool:
        if measure.aggregation in (AggregationType.SUM, AggregationType.COUNT, AggregationType.COUNT_DISTINCT):
            return True
        if measure.aggregation not in (None, AggregationType.NONE):
            return False
        return not any(word in norm(measure.name) for word in _NON_ADDITIVE_WORDS)

    def _aggregates(self, measure: ResultColumn, dimension: ResultColumn | None) -> None:
        table = self.table
        values = table.numbers(measure.name)
        name, fmt = self.name(measure), measure.formatting
        rows = [i for i, v in enumerate(values) if v is not None]
        if not rows:
            return
        unique = dimension is None or len(set(table.labels(dimension.name))) == table.row_count
        if self._additive(measure) and table.complete and unique:
            result = calc.total(values)
            if result.ok:
                self.fact(FactKind.TOTAL, f"The total {name} across {result.count} rows is "
                          f"{self.show(result.value, fmt)}.", result.value, fmt, column=measure.name, rows=rows)
                self.bundle.metrics.append(Metric(
                    name=f"Total {name}", value=_text(result.value), display_value=self.show(result.value, fmt),
                    unit=self.unit(measure), formatting_type=fmt, source_column=measure.name, calculation="sum",
                    supporting_rows=rows,
                ))
        avg = calc.average(values)
        if avg.ok:
            avg_fmt = FormattingType.DECIMAL if fmt in (FormattingType.INTEGER, FormattingType.COUNT) else fmt
            self.fact(FactKind.AVERAGE, f"The average {name} per row{self.scope} is {self.show(avg.value, avg_fmt)}.",
                      avg.value, avg_fmt, column=measure.name, rows=rows)
            self.bundle.metrics.append(Metric(
                name=f"Average {name}", value=_text(avg.value), display_value=self.show(avg.value, avg_fmt),
                unit=self.unit(measure), formatting_type=avg_fmt, source_column=measure.name, calculation="average",
                supporting_rows=rows,
            ))
        if dimension is None or dimension.role == ColumnRole.TIME:
            for kind, result, word in ((FactKind.MAXIMUM, calc.maximum(values), "highest"),
                                       (FactKind.MINIMUM, calc.minimum(values), "lowest")):
                if result.ok:
                    at = [i for i in rows if values[i] == result.value]
                    where = (f" ({', '.join(label_text(table.rows[i].get(dimension.name)) for i in at[:3])})"
                             if dimension is not None else "")
                    self.fact(kind, f"The {word} {name}{self.scope} is {self.show(result.value, fmt)}{where}.",
                              result.value, fmt, column=measure.name, rows=at[:10])

    def _chart(self, measures: list[ResultColumn], times: list[ResultColumn], categories: list[ResultColumn]) -> None:
        if not measures or self.table.row_count < 2:
            return
        measure = next((m for m in measures if sum(v is not None for v in self.table.numbers(m.name)) >= 2), None)
        if measure is None:
            return
        if times and any(t.source_column == measure.name for t in self.bundle.trends) or (
                times and len({period_key(r.get(times[0].name)) for r in self.table.rows}) == self.table.row_count):
            self.bundle.chart = ChartSuggestion(chart_type="line", x_column=times[0].name, y_column=measure.name,
                                                reason=f"{self.name(measure)} over {times[0].display_name}")
        elif categories and self.table.row_count <= 50 and len(set(self.table.labels(categories[0].name))) == \
                self.table.row_count:
            self.bundle.chart = ChartSuggestion(chart_type="bar", x_column=categories[0].name, y_column=measure.name,
                                                reason=f"{self.name(measure)} by {categories[0].display_name}")


def build_insights(table: ResultTable, assessment: Assessment, prefs: FormattingPreferences,
                   intent: BusinessIntent | None) -> InsightBundle:
    return _Builder(table, assessment, prefs, intent).build()
