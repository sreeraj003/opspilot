"""Module 15: deterministic chart recommendation from the actual result structure."""

from app.ai.visualizations.policies.limits import VisualizationLimits
from app.ai.visualizations.schemas.config import ChartType
from app.ai.visualizations.services.recommendation import SCATTER_NOTE, chart_problem, recommend
from tests.visualizations.helpers import LIMITS, MONTH, REGION, context, generate, intent, monthly, regional, result


def types(ctx, limits=LIMITS):
    return [r.chart_type for r in recommend(ctx, limits)]


def test_empty_result_recommends_nothing() -> None:
    ctx = context(result([("month", "string"), ("revenue", "decimal")], []), intent())
    assert recommend(ctx, LIMITS) == []
    assert generate(ctx) == []


def test_single_value_is_a_kpi_card() -> None:
    ctx = context(result([("revenue", "decimal")], [{"revenue": "142000.50"}]),
                  intent("metric_lookup", dimensions=[]))
    recs = recommend(ctx, LIMITS)
    assert [r.chart_type for r in recs] == [ChartType.KPI]
    assert recs[0].series == ["revenue"] and recs[0].reason == "The result is a single value."
    config = generate(ctx)[0]
    assert config.kpis[0].value == "142000.50" and config.kpis[0].display == "USD 142,000.50"


def test_one_row_with_several_measures_gives_several_kpis() -> None:
    ctx = context(result([("revenue", "decimal"), ("orders", "integer")], [{"revenue": "900.5", "orders": 12}]))
    config = generate(ctx)[0]
    assert config.chart_type == ChartType.KPI
    assert [(k.column, k.display) for k in config.kpis] == [("revenue", "USD 900.50"), ("orders", "12")]


def test_time_and_measure_is_a_line_chart_with_alternatives() -> None:
    recs = recommend(monthly(), LIMITS)
    assert recs[0].chart_type == ChartType.LINE and recs[0].x == "month" and recs[0].series == ["revenue"]
    assert recs[0].alternatives == [ChartType.BAR, ChartType.AREA, ChartType.TABLE]
    assert "ordered time dimension" in recs[0].reason


def test_category_and_measure_is_a_bar_chart() -> None:
    recs = recommend(regional(), LIMITS)
    assert recs[0].chart_type == ChartType.BAR and recs[0].orientation == "vertical"
    # A complete, positive distribution over few categories also gets a donut, as a second view.
    assert recs[1].chart_type == ChartType.DONUT and recs[1].primary is False


def test_distribution_question_prefers_a_donut() -> None:
    assert types(regional(intent_type="distribution"))[:2] == [ChartType.DONUT, ChartType.BAR]


def test_many_categories_use_horizontal_bars_and_no_pie() -> None:
    rows = [{"region": f"Region {i}", "revenue": str(100 + i)} for i in range(12)]
    recs = recommend(regional(rows), LIMITS)
    assert [r.chart_type for r in recs] == [ChartType.BAR]
    assert recs[0].orientation == "horizontal"
    assert ChartType.PIE not in recs[0].alternatives and ChartType.DONUT not in recs[0].alternatives


def test_excessive_categories_fall_back_to_a_table() -> None:
    rows = [{"region": f"R{i}", "revenue": str(i + 1)} for i in range(60)]
    recs = recommend(regional(rows), LIMITS)
    assert [r.chart_type for r in recs] == [ChartType.TABLE]
    assert "at most 50 categories" in recs[0].reason


def test_too_many_points_fall_back_to_a_table() -> None:
    rows = [{"month": f"{2000 + i // 12}-{i % 12 + 1:02d}", "revenue": str(i)} for i in range(30)]
    recs = recommend(monthly(rows), VisualizationLimits(max_chart_points=20))
    assert recs[0].chart_type == ChartType.TABLE and "paged table" in recs[0].reason


def test_pie_is_not_suitable_for_partial_negative_or_missing_data() -> None:
    partial = regional(truncated=True, rows_received=10)
    assert chart_problem(partial, ChartType.PIE, category="region", series=["revenue"], limits=LIMITS)
    assert ChartType.DONUT not in types(partial)
    negative = regional([{"region": "A", "revenue": "-5"}, {"region": "B", "revenue": "10"}])
    assert "negative" in chart_problem(negative, ChartType.DONUT, category="region", series=["revenue"], limits=LIMITS)
    missing = regional([{"region": "A", "revenue": None}, {"region": "B", "revenue": "10"}])
    assert "missing" in chart_problem(missing, ChartType.PIE, category="region", series=["revenue"], limits=LIMITS)


def test_pie_is_not_used_for_periods() -> None:
    assert "not periods" in chart_problem(monthly(), ChartType.PIE, category="month", series=["revenue"], limits=LIMITS)


def test_line_needs_an_ordered_dimension() -> None:
    problem = chart_problem(regional(), ChartType.LINE, x="region", series=["revenue"], limits=LIMITS)
    assert problem == "A line or area chart needs an ordered time dimension on the x axis."


def test_two_numeric_columns_give_a_scatter_plot_with_a_causation_note() -> None:
    rows = [{"price": str(10 + i), "units": 100 - i * 3} for i in range(8)]
    ctx = context(result([("price", "decimal"), ("units", "integer")], rows))
    recs = recommend(ctx, LIMITS)
    assert recs[0].chart_type == ChartType.SCATTER and SCATTER_NOTE in recs[0].notes
    config = generate(ctx)[0]
    assert SCATTER_NOTE in config.metadata.notes


def test_scatter_needs_enough_complete_pairs() -> None:
    rows = [{"price": "1", "units": 1}, {"price": "2", "units": None}, {"price": "3", "units": 4}]
    ctx = context(result([("price", "decimal"), ("units", "integer")], rows))
    assert types(ctx) == [ChartType.TABLE]


def test_measures_on_different_scales_get_one_chart_each_never_two_axes() -> None:
    rows = [{"month": f"2026-0{i}", "revenue": str(i * 100000), "orders": i} for i in range(1, 6)]
    ctx = context(result([("month", "string"), ("revenue", "decimal"), ("orders", "integer")], rows), intent())
    recs = recommend(ctx, LIMITS)
    assert [(r.chart_type, r.series) for r in recs] == [(ChartType.LINE, ["revenue"]), (ChartType.LINE, ["orders"])]
    assert all(r.primary for r in recs)
    assert chart_problem(ctx, ChartType.COMPOSED, x="month", series=["revenue", "orders"], limits=LIMITS)


def test_measures_on_one_scale_over_time_use_a_composed_chart() -> None:
    rows = [{"month": f"2026-0{i}", "revenue": str(i * 1000), "cost": str(i * 700)} for i in range(1, 6)]
    ctx = context(result([("month", "string"), ("revenue", "decimal"), ("cost", "decimal")], rows), intent())
    config = generate(ctx)[0]
    assert config.chart_type == ChartType.COMPOSED
    assert [(s.column, s.kind.value) for s in config.series] == [("revenue", "bar"), ("cost", "line")]


def test_detail_questions_and_results_without_measures_are_tables() -> None:
    detail = context(result([("order_id", "string"), ("amount", "decimal")], [{"order_id": "A1", "amount": "5"},
                                                                               {"order_id": "A2", "amount": "6"}]),
                     intent("detail_lookup", dimensions=[]))
    assert types(detail) == [ChartType.TABLE]
    names = context(result([("name", "string")], [{"name": "a"}, {"name": "b"}]))
    assert types(names) == [ChartType.TABLE]


def test_two_groupings_are_shown_as_a_table() -> None:
    rows = [{"region": "A", "month": "2026-10", "revenue": "1"}, {"region": "A", "month": "2026-11", "revenue": "2"}]
    ctx = context(result([("region", "string"), ("month", "string"), ("revenue", "decimal")], rows),
                  intent(dimensions=[*REGION, *MONTH]))
    recs = recommend(ctx, LIMITS)
    assert [r.chart_type for r in recs] == [ChartType.TABLE]
    assert "more than one dimension" in recs[0].reason


def test_more_measures_than_series_limit_draws_the_first_and_says_so() -> None:
    columns = [("month", "string"), *[(f"m{i}", "decimal") for i in range(4)]]
    rows = [{"month": f"2026-0{d}", **{f"m{i}": str(d + i) for i in range(4)}} for d in range(1, 4)]
    rec = recommend(context(result(columns, rows), intent()), VisualizationLimits(max_series=2))[0]
    assert rec.series == ["m0", "m1"] and any("first 2 measures" in note for note in rec.notes)


def test_recommendations_do_not_depend_on_business_names() -> None:
    # Arbitrary column names: the structure, not the vocabulary, decides.
    rows = [{"zz_bucket": "x", "qq_val": "3"}, {"zz_bucket": "y", "qq_val": "4"}]
    assert types(context(result([("zz_bucket", "string"), ("qq_val", "decimal")], rows)))[0] == ChartType.BAR


def test_category_measures_on_different_scales_get_separate_bar_charts() -> None:
    rows = [{"region": "A", "revenue": "250000", "orders": 3}, {"region": "B", "revenue": "120000", "orders": 2}]
    ctx = context(result([("region", "string"), ("revenue", "decimal"), ("orders", "integer")], rows),
                  intent("ranking", dimensions=REGION))
    assert [(r.chart_type, r.series) for r in recommend(ctx, LIMITS)] == [
        (ChartType.BAR, ["revenue"]), (ChartType.BAR, ["orders"])]
