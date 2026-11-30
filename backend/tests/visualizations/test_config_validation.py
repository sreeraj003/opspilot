"""Module 15: VisualizationConfig models and validation against the actual result."""

import uuid
from typing import Any

import pytest
from pydantic import ValidationError

from app.ai.answers.formatters.values import FormattingPreferences
from app.ai.visualizations.generators.config_generator import ChartSwitchError
from app.ai.visualizations.policies.limits import VisualizationLimits
from app.ai.visualizations.schemas.config import ChartType, parse_config
from app.ai.visualizations.validators.config_validator import VisualizationConfigError, validate_config
from tests.visualizations.helpers import LIMITS, context, generate, generator, intent, monthly, regional, result


def body(ctx, index: int = 0) -> dict[str, Any]:
    return generate(ctx)[index].model_dump(mode="json")


def rejected(ctx, data: dict[str, Any], code: str, limits: VisualizationLimits = LIMITS) -> None:
    with pytest.raises(VisualizationConfigError) as caught:
        validate_config(parse_config(data), ctx, limits)
    assert caught.value.issue.code == code


# --- structure --------------------------------------------------------------------------------------------


def test_generated_configs_validate_and_round_trip() -> None:
    for ctx in (monthly(), regional()):
        for config in generate(ctx):
            validate_config(config, ctx, LIMITS)
            assert parse_config(config.model_dump(mode="json")) == config


def test_each_chart_type_has_its_own_model() -> None:
    names = {type(c).__name__ for c in [*generate(monthly()), *generate(regional())]}
    assert names == {"LineChartConfig", "BarChartConfig", "DonutChartConfig"}


def test_unknown_fields_and_unsupported_chart_types_are_rejected() -> None:
    data = body(monthly())
    with pytest.raises(ValidationError):
        parse_config({**data, "rows": [{"month": "2026-12", "revenue": 1}]})
    with pytest.raises(ValidationError):
        parse_config({**data, "chart_type": "heatmap"})
    with pytest.raises(ValidationError):
        parse_config({**data, "x_axis": {**data["x_axis"], "formatter": "v => v"}})


@pytest.mark.parametrize("label", ["<img src=x onerror=alert(1)>", "${process.env}", "x => x * 2", "javascript:alert(1)",
                                   "{{constructor}}", "SELECT * FROM users", "function(){}"])
def test_executable_labels_are_rejected(label: str) -> None:
    data = body(monthly())
    with pytest.raises(ValidationError):
        parse_config({**data, "title": label})
    with pytest.raises(ValidationError):
        parse_config({**data, "series": [{**data["series"][0], "label": label}]})


def test_structure_rules_per_chart_type() -> None:
    line = body(monthly())
    with pytest.raises(ValidationError):  # a line chart needs an axis
        parse_config({**line, "x_axis": None})
    with pytest.raises(ValidationError):  # every series of a line chart is a line
        parse_config({**line, "series": [{**line["series"][0], "kind": "bar"}]})
    donut = body(regional(), 1)
    with pytest.raises(ValidationError):  # proportions have no axes
        parse_config({**donut, "x_axis": line["x_axis"]})


# --- against the data -------------------------------------------------------------------------------------


def test_columns_not_in_the_result_are_rejected_without_naming_them() -> None:
    ctx = monthly()
    data = body(ctx)
    data["series"][0]["column"] = "salary"
    data["y_axis"]["column"] = "salary"
    with pytest.raises(VisualizationConfigError) as caught:
        validate_config(parse_config(data), ctx, LIMITS)
    assert caught.value.issue.code == "unknown_column" and "salary" not in str(caught.value)
    data = body(ctx)
    data["tooltip"]["fields"].append("cost_price")
    rejected(ctx, data, "unknown_column")


def test_series_must_be_numeric_and_formats_must_fit_types() -> None:
    ctx = regional()
    data = body(ctx)
    data["x_axis"]["column"], data["series"][0]["column"], data["y_axis"]["column"] = "revenue", "region", "region"
    data["tooltip"]["fields"] = []
    data["sorting"] = None
    with pytest.raises(VisualizationConfigError):
        validate_config(parse_config(data), ctx, LIMITS)
    data = body(ctx)
    data["x_axis"]["format"] = "currency"
    rejected(ctx, data, "invalid_format")


def test_chart_switch_to_unsuitable_type_is_rejected() -> None:
    ctx = regional()
    data = body(ctx)
    data["metadata"]["alternatives"] = ["line"]
    rejected(ctx, data, "invalid_alternative")
    with pytest.raises(ChartSwitchError):
        generator(ctx).switch(generate(ctx)[0], ChartType.LINE)


def test_switch_keeps_columns_and_title() -> None:
    ctx = monthly()
    line = generate(ctx)[0]
    area = generator(ctx).switch(line, ChartType.AREA)
    validate_config(area, ctx, LIMITS)
    assert area.chart_type == ChartType.AREA and area.title == line.title
    assert [s.column for s in area.series] == ["revenue"] and area.visualization_id == line.visualization_id
    table = generator(ctx).switch(line, ChartType.TABLE)
    assert table.columns == ["month", "revenue"]


def test_empty_result_cannot_be_charted() -> None:
    full, empty = monthly(), context(result([("month", "string"), ("revenue", "decimal")], []), intent())
    data = body(full)
    data["execution_id"] = str(empty.execution_id)
    data["metadata"].update(row_count=0, rows_plotted=0)
    rejected(empty, data, "unsuitable_chart")


def test_kpi_values_must_match_the_result() -> None:
    ctx = context(result([("revenue", "decimal")], [{"revenue": "142000.50"}]))
    data = body(ctx)
    data["kpis"][0]["value"] = "999999"
    rejected(ctx, data, "kpi_value_mismatch")


def test_truncated_results_are_marked_and_cannot_be_unmarked() -> None:
    ctx = monthly(truncated=True, rows_received=40)
    config = generate(ctx)[0]
    assert config.metadata.result_complete is False and "Partial result" in config.metadata.truncation_notice
    data = config.model_dump(mode="json")
    data["metadata"]["result_complete"] = True
    rejected(ctx, data, "metadata_mismatch")
    data = config.model_dump(mode="json")
    data["metadata"]["truncation_notice"] = None
    rejected(ctx, data, "metadata_mismatch")


def test_canonical_rebuilds_server_owned_parts_from_a_client_copy() -> None:
    ctx = monthly()
    data = body(ctx)
    data["metadata"]["row_count"] = 999
    data["formatting"]["currency"] = "EUR"
    data["title"] = "My revenue view"
    new_id = uuid.uuid4()
    canonical = generator(ctx).canonical(parse_config(data), visualization_id=new_id, answer_id=None)
    validate_config(canonical, ctx, LIMITS)
    assert canonical.metadata.row_count == 4 and canonical.formatting.currency == "USD"
    assert canonical.title == "My revenue view" and canonical.visualization_id == new_id


def test_local_filters_must_use_real_values() -> None:
    ctx = regional()
    data = body(ctx)
    data["filters"] = [{"column": "region", "operator": "in", "values": ["Kerala", "Goa"]}]
    validate_config(parse_config(data), ctx, LIMITS)
    data["filters"] = [{"column": "region", "operator": "in", "values": ["Atlantis"]}]
    rejected(ctx, data, "invalid_filter")
    data["filters"] = [{"column": "region", "operator": "between", "values": ["A", "Z"]}]
    rejected(ctx, data, "invalid_filter")
    with pytest.raises(ValidationError):  # filters are local only
        parse_config({**data, "filters": [{"column": "region", "operator": "in", "values": ["Goa"], "scope": "server"}]})


def test_limits_on_labels_series_and_size() -> None:
    ctx = monthly()
    data = body(ctx)
    data["series"][0]["label"] = "R" * 100
    rejected(ctx, data, "label_too_long")
    rejected(ctx, body(ctx), "config_too_large", VisualizationLimits(max_config_bytes=1000))


def test_hidden_series_cannot_hide_everything() -> None:
    ctx = monthly()
    data = body(ctx)
    data["series"][0]["hidden"] = True
    rejected(ctx, data, "all_series_hidden")


def test_config_for_another_execution_is_rejected() -> None:
    data = body(monthly())
    rejected(monthly(), data, "execution_mismatch")


# --- formatting -------------------------------------------------------------------------------------------


def test_formatting_uses_installation_settings_and_never_assumes_a_currency() -> None:
    euro = context(result([("revenue", "decimal")], [{"revenue": "1234.5"}]),
                   prefs=FormattingPreferences(locale="de-DE", currency="EUR", timezone="Europe/Berlin"))
    config = generate(euro)[0]
    assert config.formatting.locale == "de-DE" and config.formatting.currency == "EUR"
    assert config.kpis[0].display == "1.234,50 EUR" and config.kpis[0].value == "1234.5"
    plain = context(result([("revenue", "decimal")], [{"revenue": "1234.5"}]),
                    prefs=FormattingPreferences(locale="en-IN", currency=None, timezone="Asia/Kolkata"))
    kpi = generate(plain)[0].kpis[0]
    assert kpi.display == "1,234.5" and kpi.format == "decimal"


def test_percentages_negatives_nulls_and_large_numbers() -> None:
    ctx = context(result([("margin_pct", "decimal"), ("change", "decimal"), ("units", "integer"), ("big", "decimal")],
                         [{"margin_pct": "12.345", "change": "-42.5", "units": None, "big": "1234567890.12"}]))
    kpis = {k.column: k for k in generate(ctx)[0].kpis}
    assert kpis["margin_pct"].display == "12.3%" and kpis["margin_pct"].format == "percentage"
    assert kpis["change"].display == "-42.5"
    assert kpis["units"].display == "no value" and kpis["units"].value is None
    assert kpis["big"].display == "1,234,567,890.12" and kpis["big"].value == "1234567890.12"


def test_dates_and_datetimes_get_date_formats() -> None:
    rows = [{"day": "2026-11-01", "revenue": "1"}, {"day": "2026-11-02", "revenue": "2"}]
    config = generate(context(result([("day", "date"), ("revenue", "decimal")], rows), intent()))[0]
    assert config.x_axis.format == "date" and config.formatting.format_of("day") == "date"
