"""Module 13: result sufficiency and the deterministic insight engine."""

from decimal import Decimal

from app.ai.answers.insights.engine import FactKind
from app.ai.answers.schemas.answer import LimitationCode, TrendDirection
from app.ai.answers.services.calculations import CalcStatus, Direction
from app.ai.answers.services.result_context import ColumnRole
from app.ai.answers.validators.sufficiency import ResultShape
from tests.answers.helpers import MONTHLY, analyse, intent, result

REGIONS = [("region", "string"), ("revenue", "decimal")]
RANKING = intent("ranking", dimensions=[{"name": "region", "column": {"table": "sales.customers", "column": "region"}}],
                 question="Which regions have the highest revenue?")


def months(*values: object) -> list[dict[str, object]]:
    return [{"month": f"2026-{i + 1:02d}", "revenue": v} for i, v in enumerate(values)]


def test_increasing_trend() -> None:
    _, _, bundle = analyse(result(MONTHLY, months("100", "120", "150", "151")), intent())
    trend = bundle.trends[0]
    assert trend.direction == TrendDirection.INCREASING and trend.time_dimension == "month"
    assert [p.value for p in trend.supporting_data_points] == ["100", "120", "150", "151"]
    assert trend.overall_percentage_change == "51.00"
    # 100 -> 120 (+20%) and 120 -> 150 (+25%) are notable; 150 -> 151 is not.
    assert [(c.from_label, c.to_label) for c in trend.notable_changes] == [("2026-01", "2026-02"), ("2026-02", "2026-03")]
    assert bundle.chart is not None and bundle.chart.chart_type == "line"


def test_decreasing_trend_sorts_periods_before_judging() -> None:
    rows = list(reversed(months("300", "200", "100")))
    _, _, bundle = analyse(result(MONTHLY, rows), intent())
    assert bundle.trends[0].direction == TrendDirection.DECREASING
    comparison = bundle.comparisons[0]
    assert (comparison.previous_label, comparison.current_label) == ("2026-02", "2026-03")
    assert comparison.direction == Direction.DECREASE and comparison.percentage_change == "-50.00"


def test_stable_and_fluctuating_trends() -> None:
    _, _, stable = analyse(result(MONTHLY, months("100", "101", "100.5", "101.5")), intent())
    assert stable.trends[0].direction == TrendDirection.STABLE and stable.trends[0].notable_changes == []
    _, _, mixed = analyse(result(MONTHLY, months("100", "150", "90", "160")), intent())
    assert mixed.trends[0].direction == TrendDirection.FLUCTUATING


def test_two_periods_give_a_comparison_not_a_trend() -> None:
    _, _, bundle = analyse(result(MONTHLY, months("125000", "142000")), intent())
    assert bundle.trends == []
    comparison = bundle.comparisons[0]
    assert comparison.absolute_change == "17000" and comparison.percentage_change == "13.60"
    assert comparison.current_value == "142000" and comparison.previous_value == "125000"


def test_top_and_bottom_ranking_with_ties() -> None:
    rows = [{"region": r, "revenue": v} for r, v in
            [("Kerala", "500"), ("Goa", "900"), ("Delhi", "100"), ("Assam", "900"), ("Punjab", "300")]]
    _, _, bundle = analyse(result(REGIONS, rows), RANKING)
    ranking = bundle.rankings[0]
    assert [i.label for i in ranking.top] == ["Goa", "Assam", "Kerala"]
    assert [i.label for i in ranking.bottom] == ["Delhi", "Punjab", "Kerala"]
    assert ranking.has_ties and ranking.complete
    highest = next(f for f in bundle.facts if f.kind == FactKind.MAXIMUM)
    assert "(tied)" in highest.statement and bundle.chart is not None and bundle.chart.chart_type == "bar"


def test_category_contribution_and_concentration() -> None:
    rows = [{"region": r, "revenue": v} for r, v in [("A", "50"), ("B", "30"), ("C", "15"), ("D", "5")]]
    _, _, bundle = analyse(result(REGIONS, rows), RANKING)
    distribution = bundle.distributions[0]
    assert distribution.total == "100" and distribution.largest.label == "A" and distribution.largest.share == "50.00"
    assert distribution.smallest.label == "D" and distribution.top_three_share == "95.00"
    assert [i.share for i in distribution.items] == ["50.00", "30.00", "15.00", "5.00"]
    assert any(m.name == "Total revenue" and m.value == "100" for m in bundle.metrics)


def test_incomplete_results_get_no_totals_or_shares() -> None:
    rows = [{"region": r, "revenue": v} for r, v in [("A", "50"), ("B", "30"), ("C", "15")]]
    _, assessment, bundle = analyse(result(REGIONS, rows, truncated=True, rows_received=500), RANKING)
    assert assessment.has(LimitationCode.TRUNCATED)
    assert bundle.distributions == [] and not any(f.kind == FactKind.TOTAL for f in bundle.facts)
    assert bundle.rankings[0].complete is False
    assert "among the returned rows" in next(f for f in bundle.facts if f.kind == FactKind.MAXIMUM).statement


def test_insufficient_data_produces_no_insights() -> None:
    rows = [{"month": "2026-01", "revenue": None}, {"month": "2026-02", "revenue": "10"}]
    _, assessment, bundle = analyse(result(MONTHLY, rows), intent())
    assert bundle.trends == [] and assessment.null_counts == {"revenue": 1}
    assert bundle.comparisons[0].percentage_change_status == CalcStatus.MISSING
    assert bundle.comparisons[0].direction == Direction.UNDEFINED
    assert any(item.code == LimitationCode.INCOMPLETE_COMPARISON for item in bundle.limitations)


def test_zero_previous_value_is_not_applicable() -> None:
    _, _, bundle = analyse(result(MONTHLY, months("0", "40")), intent())
    comparison = bundle.comparisons[0]
    assert comparison.percentage_change is None and comparison.percentage_change_status == CalcStatus.UNDEFINED
    assert comparison.percentage_change_display == "not applicable"
    assert not any(f.kind == FactKind.PERCENTAGE_CHANGE for f in bundle.facts)


def test_empty_result_assessment() -> None:
    _, assessment, bundle = analyse(result(MONTHLY, []), intent())
    assert assessment.shape == ResultShape.EMPTY and not assessment.answerable
    assert assessment.has(LimitationCode.EMPTY_RESULT)
    assert [f.kind for f in bundle.facts] == [FactKind.ROW_COUNT] and bundle.metrics == []


def test_single_row_metric() -> None:
    columns = [("total_revenue", "decimal"), ("order_count", "integer")]
    table, assessment, bundle = analyse(
        result(columns, [{"total_revenue": "98765.40", "order_count": 321}]),
        intent("aggregation", metrics=[
            {"name": "total revenue", "aggregation": "sum", "definition_source": "schema_column",
             "column": {"table": "sales.orders", "column": "total_amount"}},
            {"name": "order count", "aggregation": "count", "definition_source": "schema_column"}], dimensions=[]))
    assert assessment.shape == ResultShape.SINGLE_ROW
    assert [(m.name, m.value, m.formatting_type.value) for m in bundle.metrics] == [
        ("Total revenue", "98765.40", "currency"), ("Order count", "321", "count")]
    assert bundle.metrics[0].unit == "USD" and bundle.metrics[0].display_value == "USD 98,765.40"
    assert table.column("order_count").role == ColumnRole.MEASURE  # type: ignore[union-attr]


def test_missing_expected_columns_and_incomplete_comparison() -> None:
    columns = [("region", "string"), ("orders", "integer")]
    business = intent("comparison", comparison=True)
    _, assessment, _ = analyse(result(columns, [{"region": "A", "orders": 3}]), business)
    assert "month" in assessment.missing_expected
    assert assessment.has(LimitationCode.MISSING_EXPECTED_COLUMNS) and assessment.has(LimitationCode.INCOMPLETE_COMPARISON)


def test_unsupported_types_are_reported_and_ignored() -> None:
    columns = [("month", "string"), ("revenue", "decimal"), ("details", "json")]
    rows = [{"month": "2026-01", "revenue": "1", "details": {"a": 1}}, {"month": "2026-02", "revenue": "2", "details": None}]
    table, assessment, _ = analyse(result(columns, rows), intent())
    assert assessment.has(LimitationCode.UNSUPPORTED_DATA_TYPES)
    assert table.column("details").role == ColumnRole.UNSUPPORTED  # type: ignore[union-attr]


def test_column_pair_comparison_in_a_single_row() -> None:
    columns = [("current_revenue", "decimal"), ("previous_revenue", "decimal")]
    _, _, bundle = analyse(result(columns, [{"current_revenue": "110", "previous_revenue": "100"}]),
                           intent("comparison", metrics=[], dimensions=[]))
    assert bundle.comparisons[0].percentage_change == "10.00"


def test_repeated_periods_do_not_produce_a_trend() -> None:
    columns = [("month", "string"), ("region", "string"), ("revenue", "decimal")]
    rows = [{"month": "2026-01", "region": "A", "revenue": "1"}, {"month": "2026-01", "region": "B", "revenue": "2"},
            {"month": "2026-02", "region": "A", "revenue": "3"}]
    _, _, bundle = analyse(result(columns, rows), intent())
    assert bundle.trends == [] and bundle.comparisons == []
    assert any(item.code == LimitationCode.DUPLICATE_DIMENSION_VALUES for item in bundle.limitations)


def test_facts_are_numbered_and_carry_exact_values() -> None:
    _, _, bundle = analyse(result(MONTHLY, months("125000", "142000")), intent())
    assert [f.id for f in bundle.facts] == [f"F{i}" for i in range(1, len(bundle.facts) + 1)]
    pct = next(f for f in bundle.facts if f.kind == FactKind.PERCENTAGE_CHANGE)
    assert pct.value == Decimal("13.60") and pct.display == "13.6%"
