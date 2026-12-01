"""Module 15 API tests: real executions on PostgreSQL, mocked company API and mocked model."""

import json
from typing import Any

import pytest

from tests.sql_security.conftest import SOUTH_POLICY
from tests.visualizations.conftest import MONTHLY_ROWS, VISUALIZE, Visuals

pytestmark = pytest.mark.postgres


def primary(view: dict[str, Any]) -> dict[str, Any]:
    return view["visualizations"][0]


# --- generation ----------------------------------------------------------------------------------------------


def test_bar_chart_from_the_actual_result_without_rows(visuals: Visuals) -> None:
    _, headers, execution_id = visuals.ran()
    view = visuals.visuals(execution_id, headers)
    assert view["status"] == "ready" and view["row_count"] == 3 and view["result_complete"] is True
    bar = primary(view)
    assert bar["chart_type"] == "bar" and bar["execution_id"] == execution_id
    assert bar["x_axis"]["column"] == "region" and [s["column"] for s in bar["series"]] == ["revenue"]
    assert bar["sorting"] == {"column": "revenue", "direction": "desc"}
    assert bar["metadata"]["source"] == "execution_result" and "table" in bar["metadata"]["alternatives"]
    # Configurations reference columns; they never carry the result rows.
    assert "125000" not in json.dumps(view) and "Kerala" not in json.dumps(view)
    assert [v["chart_type"] for v in view["visualizations"]] == ["bar", "donut"]
    events = visuals.viz_events("visualizations_generated")
    assert events[0].details["chart_types"] == ["bar", "donut"] and "Kerala" not in json.dumps(events[0].details)


def test_line_chart_for_a_time_series(visuals: Visuals) -> None:
    _, headers, execution_id = visuals.monthly()
    line = primary(visuals.visuals(execution_id, headers))
    assert line["chart_type"] == "line" and line["x_axis"]["scale"] == "time"
    assert line["sorting"] == {"column": "month", "direction": "asc"}
    assert line["title"] == "Revenue by month"


def test_single_value_is_a_kpi_card(visuals: Visuals) -> None:
    _, headers, execution_id = visuals.ran([{"region": "Kerala", "revenue": 125000.5}])
    kpi = primary(visuals.visuals(execution_id, headers))
    assert kpi["chart_type"] == "kpi" and kpi["kpis"][0]["value"] == "125000.5"
    assert kpi["kpis"][0]["display"] == "125,000.5"  # no currency configured: none is assumed


def test_empty_result_has_nothing_to_chart(visuals: Visuals) -> None:
    _, headers, execution_id = visuals.ran([])
    view = visuals.visuals(execution_id, headers)
    assert view["status"] == "empty" and view["visualizations"] == [] and "not zero" in view["message"]


def test_truncated_result_is_marked_partial(visuals_factory: Any) -> None:
    visuals = visuals_factory(ai_sql_exec_max_rows=2)
    _, headers, execution_id = visuals.ran()
    view = visuals.visuals(execution_id, headers)
    assert view["result_complete"] is False and "Partial result" in view["truncation_notice"]
    assert all(v["metadata"]["result_complete"] is False for v in view["visualizations"])
    assert "donut" not in [v["chart_type"] for v in view["visualizations"]]  # no shares of partial data


def test_excessive_categories_fall_back_to_a_table(visuals_factory: Any) -> None:
    visuals = visuals_factory(ai_viz_max_categories=2)
    _, headers, execution_id = visuals.ran()
    view = visuals.visuals(execution_id, headers)
    assert view["status"] == "table_only" and primary(view)["chart_type"] == "table"
    assert primary(view)["columns"] == ["region", "revenue"]


def test_client_supplied_rows_are_rejected(visuals: Visuals) -> None:
    _, headers, execution_id = visuals.ran()
    response = visuals.generate_viz(execution_id, headers, rows=[{"region": "X", "revenue": 1}])
    assert response.status_code == 422


def test_failed_unknown_and_withheld_executions(visuals: Visuals) -> None:
    _, headers, failed = visuals.ran(body={"success": False, "error": "boom"})
    response = visuals.generate_viz(failed, headers)
    assert response.status_code == 409 and response.json()["error"]["code"] == "VISUALIZATION_EXECUTION_NOT_SUCCEEDED"
    response = visuals.generate_viz("00000000-0000-0000-0000-000000000001", headers)
    assert response.status_code == 404 and response.json()["error"]["code"] == "VISUALIZATION_EXECUTION_NOT_FOUND"
    _, headers, expired = visuals.ran()
    visuals.g.api.sql("UPDATE sql_query_result_payloads SET created_at = now() - interval '2 hours', "
                      "expires_at = now() - interval '1 minute' WHERE execution_id = :id", id=expired)
    response = visuals.generate_viz(expired, headers)
    assert response.status_code == 409 and response.json()["error"]["code"] == "VISUALIZATION_RESULT_UNAVAILABLE"


def test_integrity_mismatch_is_refused(visuals: Visuals) -> None:
    _, headers, execution_id = visuals.ran()
    visuals.g.api.sql(
        "UPDATE sql_query_result_payloads SET rows = rows || CAST(:extra AS jsonb) WHERE execution_id = :id",
        extra=json.dumps([{"region": "Injected", "revenue": 999999}]), id=execution_id)
    response = visuals.generate_viz(execution_id, headers)
    assert response.status_code == 409 and response.json()["error"]["code"] == "VISUALIZATION_RESULT_INTEGRITY"


# --- permissions ---------------------------------------------------------------------------------------------


def test_permissions_and_ownership(visuals: Visuals) -> None:
    _, _, execution_id = visuals.ran()
    _, other = visuals.viewer()
    assert visuals.generate_viz(execution_id, other).status_code == 404  # another user's execution is not revealed
    assert visuals.viz_events("visualization_rejected")[0].error_category == "execution_not_found"
    _, no_visualize = visuals.viewer(keys=("ai.sql.generate", "ai.sql.validate", "ai.sql.execute"))
    assert visuals.generate_viz(execution_id, no_visualize).status_code == 403
    _, no_execute = visuals.viewer(keys=("ai.visualization.use",))
    assert visuals.generate_viz(execution_id, no_execute).status_code == 403
    anonymous = visuals.g.client.post("/api/v1/ai/visualizations/generate", json={"execution_id": execution_id})
    assert anonymous.status_code == 401


def test_withheld_columns_never_appear_in_configurations(visuals: Visuals) -> None:
    rows = [{"region": "Kerala", "revenue": 10, "customer_email": "ceo@kerala.example"},
            {"region": "Goa", "revenue": 5, "customer_email": "cfo@goa.example"}]
    _, headers, execution_id = visuals.ran(rows)
    view = visuals.visuals(execution_id, headers)
    assert "customer_email" not in json.dumps(view) and "example" not in json.dumps(view)
    config = primary(view)
    config["tooltip"]["fields"].append("customer_email")
    response = visuals.save(execution_id, config, headers)
    assert response.status_code == 422 and response.json()["error"]["code"] == "VISUALIZATION_CONFIG_INVALID"
    assert "customer_email" not in response.text


def test_permission_change_withholds_saved_visualizations_and_blocks_generation(visuals: Visuals) -> None:
    _, headers, execution_id = visuals.ran()
    config = primary(visuals.visuals(execution_id, headers))
    saved = visuals.g.ok(visuals.save(execution_id, config, headers), 201)
    visuals.g.api.sql(
        "UPDATE permissions SET policy_definition = CAST(:p AS jsonb) WHERE key LIKE 'sales.view.%'",
        p=json.dumps({**SOUTH_POLICY, "version": 1, "effect": "allow"}))
    visuals.g.api.sql("UPDATE authorization_state SET revision = revision + 1")
    view = visuals.g.ok(visuals.get_viz(saved["visualization_id"], headers))
    assert view["delivery"] == "withheld" and view["config"] is None
    assert visuals.viz_events("visualization_withheld")
    response = visuals.generate_viz(execution_id, headers)
    assert response.status_code == 409 and response.json()["error"]["code"] == "VISUALIZATION_RESULT_UNAVAILABLE"


def test_export_permission_is_reported(visuals: Visuals) -> None:
    _, headers, execution_id = visuals.ran()
    assert visuals.visuals(execution_id, headers)["export_allowed"] is False  # SALES_POLICY: allow_export false


# --- saved visualizations ----------------------------------------------------------------------------------


def test_save_read_list_update_and_delete(visuals: Visuals) -> None:
    _, headers, execution_id = visuals.ran()
    config = primary(visuals.visuals(execution_id, headers))
    config["metadata"]["row_count"] = 999  # server-owned: replaced from the actual result
    config["title"] = "Revenue by region (team view)"
    saved = visuals.g.ok(visuals.save(execution_id, config, headers), 201)
    assert saved["delivery"] == "delivered" and saved["config"]["metadata"]["row_count"] == 3
    assert saved["config"]["visualization_id"] == saved["visualization_id"] != config["visualization_id"]
    assert saved["title"] == "Revenue by region (team view)" and "does not update" in saved["data_notice"]
    row = visuals.saved_rows()[0]
    assert len(row.result_hash) == 64 and "rows" not in row.config and "125000" not in json.dumps(row.config)

    listed = visuals.g.ok(visuals.list_viz(execution_id, headers))
    assert [i["visualization_id"] for i in listed["items"]] == [saved["visualization_id"]]

    vid = saved["visualization_id"]
    donut = visuals.g.ok(visuals.patch_viz(vid, {"chart_type": "donut", "title": "Share by region"}, headers))
    assert donut["chart_type"] == "donut" and donut["config"]["category_field"] == "region"
    assert donut["title"] == "Share by region"
    line = visuals.patch_viz(vid, {"chart_type": "line"}, headers)
    assert line.status_code == 422 and line.json()["error"]["code"] == "VISUALIZATION_CONFIG_INVALID"
    hidden = visuals.patch_viz(vid, {"hidden_series": ["revenue"]}, headers)
    assert hidden.status_code == 422
    filtered = visuals.g.ok(visuals.patch_viz(vid, {"filters": [{"column": "region", "operator": "in",
                                                                  "values": ["Kerala", "Goa"]}]}, headers))
    assert filtered["config"]["filters"][0]["scope"] == "local"
    bad = visuals.patch_viz(vid, {"filters": [{"column": "region", "operator": "in", "values": ["Atlantis"]}]}, headers)
    assert bad.status_code == 422
    assert visuals.patch_viz(vid, {"sql": "SELECT 1"}, headers).status_code == 422

    _, other = visuals.viewer()
    assert visuals.get_viz(vid, other).status_code == 404
    assert visuals.patch_viz(vid, {"title": "x"}, other).status_code == 404
    assert visuals.delete_viz(vid, other).status_code == 404
    assert visuals.list_viz(execution_id, other).status_code == 404

    assert visuals.delete_viz(vid, headers).status_code == 204
    assert visuals.get_viz(vid, headers).status_code == 404
    types = [e.event_type for e in visuals.viz_events()]
    assert {"visualization_saved", "visualization_updated", "visualization_deleted"} <= set(types)


def test_save_validates_against_the_result(visuals: Visuals) -> None:
    _, headers, execution_id = visuals.ran()
    config = primary(visuals.visuals(execution_id, headers))
    unknown = json.loads(json.dumps(config))
    unknown["series"][0]["column"] = unknown["y_axis"]["column"] = "profit"
    assert visuals.save(execution_id, unknown, headers).status_code == 422
    script = json.loads(json.dumps(config))
    script["title"] = "<script>alert(1)</script>"
    assert visuals.save(execution_id, script, headers).status_code == 422
    other_type = {**config, "chart_type": "heatmap"}
    assert visuals.save(execution_id, other_type, headers).status_code == 422
    _, _, other_execution = visuals.ran(user=visuals.g.member(*VISUALIZE))
    response = visuals.save(execution_id, {**config, "execution_id": other_execution}, headers)
    assert response.status_code == 422
    assert visuals.saved_rows() == []
    assert visuals.viz_events("visualization_rejected")[0].error_category == "invalid_config"


def test_answer_link_must_belong_to_the_execution(visuals: Visuals) -> None:
    from tests.answers.conftest import good_reply

    _, headers, execution_id = visuals.ran()
    visuals.model_says(good_reply())
    answer_id = visuals.answer(execution_id, headers)["answer_id"]
    view = visuals.visuals(execution_id, headers)
    assert view["answer_id"] == answer_id and primary(view)["answer_id"] == answer_id
    saved = visuals.g.ok(visuals.save(execution_id, primary(view), headers, answer_id=answer_id), 201)
    assert saved["answer_id"] == answer_id
    response = visuals.save(execution_id, primary(view), headers, answer_id="00000000-0000-0000-0000-000000000009")
    assert response.status_code == 404 and response.json()["error"]["code"] == "VISUALIZATION_ANSWER_NOT_FOUND"


def test_saved_limit(visuals_factory: Any) -> None:
    visuals = visuals_factory(ai_viz_max_saved_per_execution=1)
    _, headers, execution_id = visuals.ran()
    config = primary(visuals.visuals(execution_id, headers))
    visuals.g.ok(visuals.save(execution_id, config, headers), 201)
    response = visuals.save(execution_id, config, headers)
    assert response.status_code == 409 and response.json()["error"]["code"] == "VISUALIZATION_SAVE_LIMIT"


def test_rate_limit(visuals_factory: Any) -> None:
    visuals = visuals_factory(ai_viz_rate_limit_per_user=1)
    _, headers, execution_id = visuals.ran()
    visuals.visuals(execution_id, headers)
    assert visuals.generate_viz(execution_id, headers).status_code == 429


def test_company_formatting_settings_are_used(visuals: Visuals) -> None:
    visuals.g.ok(visuals.g.put("/settings/business.currency", {"value": "EUR"}), 201)
    visuals.g.ok(visuals.g.put("/settings/business.locale", {"value": "de-DE"}), 201)
    _, headers, execution_id = visuals.ran([{"region": "Kerala", "revenue": 125000.5}])
    kpi = primary(visuals.visuals(execution_id, headers))
    assert kpi["formatting"]["currency"] == "EUR" and kpi["formatting"]["locale"] == "de-DE"
    assert kpi["kpis"][0]["display"] == "125.000,50 EUR" and kpi["kpis"][0]["value"] == "125000.5"


# --- drill-down ----------------------------------------------------------------------------------------------


BREAKDOWN_SQL = ("SELECT p.category, SUM(o.total_amount) AS revenue FROM sales.orders AS o "
                 "JOIN sales.customers AS c ON o.customer_id = c.id JOIN sales.products AS p ON o.product_id = p.id "
                 "WHERE c.region = 'Kerala' GROUP BY p.category ORDER BY revenue DESC LIMIT 5")


def test_category_drilldown_creates_a_new_secured_query(visuals: Visuals) -> None:
    user_id, headers, execution_id = visuals.ran()
    options = visuals.g.ok(visuals.drill(execution_id, "region", "Kerala", headers, options=True))
    ids = {o["id"] for o in options["breakdowns"]}
    assert "sales.products.category" in ids and "sales.customers.email" not in ids  # email is not permitted
    assert not any(i.startswith("hr.") for i in ids)
    assert options["suggested_question"] == "Show revenue for region Kerala"

    view = visuals.g.ok(visuals.drill(execution_id, "region", "Kerala", headers, breakdown="sales.products.category"), 201)
    assert view["question"] == "Show revenue by category for region Kerala" and view["requires_new_query"] is True
    stored = visuals.g.api.sql("SELECT * FROM business_intents WHERE id = :id", id=view["intent_id"])[0]
    intent = stored.intent
    assert stored.user_id == user_id and stored.status == "understood"
    assert intent["filters"] == [{"field": {"table": "sales.customers", "column": "region"}, "operator": "equals",
                                  "value": "Kerala", "value_type": "string"}]
    assert [d["column"] for d in intent["requested_dimensions"]] == [{"table": "sales.products", "column": "category"}]
    assert intent["permission_context"]["status"] == "allowed"
    assert visuals.viz_events("drilldown_created")[0].details["intent_id"] == view["intent_id"]

    # The new intent goes through SQL generation and the guard again: a new approval, never the old one.
    old_approval = visuals.g.api.sql("SELECT approval_id FROM sql_execution_records WHERE id = :id",
                                     id=execution_id)[0].approval_id
    visuals.sql_says(BREAKDOWN_SQL)
    generation = visuals.g.ok(visuals.g.post("/ai/sql/generate", {"intent_id": view["intent_id"],
                                                                  "schema_source_id": visuals.g.schema_id},
                                             headers=headers))
    assert generation["status"] == "generated", generation
    validation = visuals.g.validated(generation["generation_id"], headers)
    assert validation["status"] == "approved" and validation["approval"]["approval_id"] != str(old_approval)


def test_time_drilldown_becomes_a_period(visuals: Visuals) -> None:
    _, headers, execution_id = visuals.monthly()
    view = visuals.g.ok(visuals.drill(execution_id, "month", "2026-11", headers), 201)
    assert view["selection"] == {"column": "month", "value": "2026-11", "label": "November 2026", "kind": "time"}
    assert view["question"] == "Show revenue for November 2026"
    intent = visuals.g.api.sql("SELECT intent FROM business_intents WHERE id = :id", id=view["intent_id"])[0].intent
    period = intent["time"]["time_range"]
    assert (period["start_date"], period["end_date"]) == ("2026-11-01", "2026-12-01")
    assert intent["time"]["date_column"] == {"table": "sales.orders", "column": "placed_at"}
    assert intent["requested_dimensions"] == [] and intent["intent_type"] == "metric_lookup"


def test_drilldown_rejects_invalid_selections(visuals: Visuals) -> None:
    _, headers, execution_id = visuals.ran()
    response = visuals.drill(execution_id, "region", "Atlantis", headers)
    assert response.status_code == 422 and response.json()["error"]["code"] == "DRILLDOWN_SELECTION_INVALID"
    assert visuals.drill(execution_id, "revenue", 42000, headers).status_code == 422
    assert visuals.drill(execution_id, "salary", "1", headers).status_code == 422
    response = visuals.drill(execution_id, "region", "Kerala", headers, breakdown="sales.customers.email")
    assert response.status_code == 422
    response = visuals.drill(execution_id, "region", "Kerala", headers, sql="SELECT 1")
    assert response.status_code == 422
    _, headers, no_intent = visuals.ran(with_intent=False)
    response = visuals.drill(no_intent, "region", "Kerala", headers)
    assert response.status_code == 409 and response.json()["error"]["code"] == "DRILLDOWN_CONTEXT_UNAVAILABLE"
    assert visuals.g.api.sql("SELECT count(*) AS n FROM business_intents WHERE intent->>'original_question' "
                             "LIKE 'Show revenue%'")[0].n == 0


def test_drilldown_rejects_values_that_look_like_code(visuals: Visuals) -> None:
    rows = [{"region": "x'; DROP TABLE users; --", "revenue": 1}, {"region": "Goa", "revenue": 2}]
    _, headers, execution_id = visuals.ran(rows)
    response = visuals.drill(execution_id, "region", "x'; DROP TABLE users; --", headers)
    assert response.status_code == 422


def test_monthly_rows_in_order(visuals: Visuals) -> None:
    _, headers, execution_id = visuals.monthly()
    result = visuals.g.ok(visuals.result(execution_id, headers))
    assert [r["month"] for r in result["rows"]] == [r["month"] for r in MONTHLY_ROWS]
