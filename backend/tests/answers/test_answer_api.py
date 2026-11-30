"""Module 13 API tests: real executions on PostgreSQL, mocked company API and mocked model."""

import json
from typing import Any

import pytest

from tests.answers.conftest import QUESTION, REGION_ROWS, Answers, good_reply
from tests.query_execution.conftest import envelope
from tests.sql_security.conftest import SOUTH_POLICY

pytestmark = pytest.mark.postgres


# --- answer generation --------------------------------------------------------------------------------


def test_multiple_rows_are_explained_and_verified(answers: Answers) -> None:
    user_id, headers, execution_id = answers.executed()
    answers.model_says(good_reply())
    view = answers.answer(execution_id, headers)
    assert view["delivery"] == "delivered" and view["execution_id"] == execution_id
    answer = view["answer"]
    assert answer["answer_status"] == "answered" and answer["original_question"] == QUESTION
    assert answer["direct_answer"].startswith("Kerala has the highest revenue")
    assert answer["validation"]["status"] == "verified" and answer["validation"]["rejected_claims"] == 0
    assert answer["confidence"] == "high" and answer["provider"] == "nvidia"
    finding = answer["key_findings"][0]
    assert finding["supporting_value"] == "125000.5" and finding["source"] == "model" and finding["fact_ids"] == ["F2"]
    ranking = answer["rankings"][0]
    assert [i["label"] for i in ranking["top"]] == ["Kerala", "Goa", "Delhi"] and ranking["complete"] is True
    assert answer["distributions"][0]["largest"]["share"] == "67.57"
    assert answer["chart"] == {"chart_type": "bar", "x_column": "region", "y_column": "revenue",
                               "reason": "revenue by Region"}
    assert view["source"]["sql_visible"] is True and view["regenerations_left"] == 3
    # Persisted with the execution, the originating query and a hash of the result (not the rows).
    record = answers.answer_records()[0]
    assert str(record.execution_id) == execution_id and str(record.user_id) == str(user_id)
    assert record.generation_id is not None and record.intent_id is not None and len(record.result_hash) == 64
    assert record.validation_status == "verified" and record.answer_status == "answered"
    assert "rows" not in record.answer_content and "Kerala" not in json.dumps(record.validation_issues)
    event = answers.answer_events("answer_generated")[0]
    assert event.validated_findings == 1 and event.rejected_claims == 0 and event.latency_ms is not None
    assert event.provider == "nvidia" and event.model


def test_the_model_receives_actual_rows_and_facts_but_no_sql_or_secrets(answers: Answers) -> None:
    _, headers, execution_id = answers.executed()
    answers.model_says(good_reply())
    answers.answer(execution_id, headers)
    request = answers.answer_requests()[-1]
    assert request["temperature"] == 0
    payload = json.loads(request["messages"][1]["content"])
    assert payload["question"] == QUESTION
    assert payload["result"]["rows"] == [{"region": r["region"], "revenue": str(r["revenue"])} for r in REGION_ROWS]
    assert payload["result"]["truncated"] is False
    assert any(f["kind"] == "maximum" and f["value"] == "125000.5" for f in payload["facts"])
    text = json.dumps(request)
    for secret in ("SELECT", "sk_live_secret_value_999", "company.example", "/api/sql/execute", "total_amount"):
        assert secret not in text


def test_single_metric_result(answers: Answers) -> None:
    _, headers, execution_id = answers.executed([{"region": "Kerala", "revenue": 98765.4}])
    answers.model_says(good_reply(direct_answer="Kerala's revenue is 98,765.40.", summary="One region was returned.",
                                  key_findings=[]))
    answer = answers.answer(execution_id, headers)["answer"]
    assert answer["metrics"][0]["value"] == "98765.4" and answer["metrics"][0]["calculation"] == "value"
    assert answer["direct_answer"] == "Kerala's revenue is 98,765.40."
    # The model gave no findings: backend findings are used instead.
    assert answer["key_findings"] and answer["key_findings"][0]["source"] == "backend"


def test_aggregated_result_metrics_are_calculated_by_the_backend(answers: Answers) -> None:
    _, headers, execution_id = answers.executed()
    answers.model_says(good_reply())
    answer = answers.answer(execution_id, headers)["answer"]
    metrics = {m["name"]: m for m in answer["metrics"]}
    assert metrics["Total revenue"]["value"] == "185000.5" and metrics["Total revenue"]["calculation"] == "sum"
    assert metrics["Average revenue"]["value"] == "61666.8333"


def test_wrong_percentage_from_the_model_is_corrected(answers: Answers) -> None:
    _, headers, execution_id = answers.executed()
    answers.model_says(good_reply(summary="Kerala accounts for 90% of total revenue.", key_findings=[{
        "title": "Kerala share", "explanation": "Kerala accounts for 90% of total revenue.",
        "finding_type": "distribution", "fact_ids": ["F4"], "supporting_column": "revenue"}]))
    answer = answers.answer(execution_id, headers)["answer"]
    assert answer["summary"] == "Kerala accounts for 67.6% of total revenue."
    assert answer["key_findings"][0]["explanation"] == "Kerala accounts for 67.6% of total revenue."
    assert answer["key_findings"][0]["verification"] == "corrected"
    assert answer["validation"]["status"] == "corrected" and answer["validation"]["corrected_claims"] >= 2
    assert answer["confidence"] == "medium" and len(answers.answer_requests()) == 1


def test_unsupported_claims_trigger_one_regeneration_then_are_omitted(answers: Answers) -> None:
    _, headers, execution_id = answers.executed()
    bad = good_reply(direct_answer="Kerala earned 999,999 because of tourism.", key_findings=[{
        "title": "Goa grew", "explanation": "Goa revenue rose to 77,777.", "finding_type": "observation"}])
    answers.model_says(bad, bad)
    answer = answers.answer(execution_id, headers)["answer"]
    requests = answers.answer_requests()
    assert len(requests) == 2  # one regeneration with validation feedback, never more
    feedback = requests[1]["messages"][-1]["content"]
    assert "failed factual validation" in feedback and "999,999" not in feedback
    assert "999,999" not in json.dumps(answer) and "77,777" not in json.dumps(answer)
    assert answer["direct_answer"].startswith("Kerala has the highest revenue")  # deterministic text from facts
    assert answer["validation"]["regenerated"] is True and answer["validation"]["rejected_claims"] >= 2
    assert all(f["source"] == "backend" for f in answer["key_findings"])
    record = answers.answer_records()[0]
    assert record.rejected_claims >= 2 and record.generation_attempts == 2
    codes = {i["code"] for i in record.validation_issues}
    assert {"unsupported_number", "unsupported_causal_claim"} <= codes


def test_regeneration_that_fixes_the_answer_is_used(answers: Answers) -> None:
    _, headers, execution_id = answers.executed()
    answers.model_says(good_reply(direct_answer="Kerala earned 5 million."), good_reply())
    answer = answers.answer(execution_id, headers)["answer"]
    assert answer["direct_answer"].startswith("Kerala has the highest revenue at 125,000.50")
    assert answer["validation"]["regenerated"] is True and answer["validation"]["status"] == "corrected"


def test_malformed_model_output_falls_back_to_a_deterministic_answer(answers: Answers) -> None:
    _, headers, execution_id = answers.executed()
    answers.model_says("not json at all", '{"direct_answer": 5}')
    view = answers.answer(execution_id, headers)
    assert view["answer"]["validation"]["status"] == "deterministic"
    assert view["answer"]["direct_answer"].startswith("Kerala has the highest revenue")
    assert answers.answer_records()[0].error_category == "malformed_output"


def test_provider_failure_still_gives_a_data_grounded_answer(answers: Answers) -> None:
    _, headers, execution_id = answers.executed()
    answers.model_fails(503)
    answer = answers.answer(execution_id, headers)["answer"]
    assert answer["validation"]["status"] == "deterministic" and answer["provider"] is None
    assert any(item["code"] == "model_unavailable" for item in answer["data_limitations"])
    assert answers.answer_events("answer_generated")[0].error_category == "provider_error"


def test_empty_result_says_no_records_and_does_not_call_the_model(answers: Answers) -> None:
    _, headers, execution_id = answers.executed([])
    answer = answers.answer(execution_id, headers)["answer"]
    assert answer["answer_status"] == "no_data" and answer["validation"]["status"] == "deterministic"
    assert "No matching records were returned" in answer["direct_answer"]
    assert "does not mean the value is zero" in answer["direct_answer"]
    assert answer["metrics"] == [] and answer["chart"] is None and answer["confidence"] == "low"
    assert any(item["code"] == "empty_result" for item in answer["data_limitations"])
    assert answers.answer_requests() == []


def test_null_values_are_disclosed_and_excluded(answers: Answers) -> None:
    rows = [{"region": "Kerala", "revenue": 100}, {"region": "Goa", "revenue": None}, {"region": "Delhi", "revenue": 50}]
    _, headers, execution_id = answers.executed(rows)
    answers.model_says(good_reply(direct_answer="Kerala has the highest revenue at 100.", summary="Goa has no value.",
                                  key_findings=[], caveats=["Goa's revenue is missing."]))
    answer = answers.answer(execution_id, headers)["answer"]
    assert any(item["code"] == "null_values" for item in answer["data_limitations"])
    assert any("not treated as zero" in c for c in answer["caveats"])
    assert {m["name"]: m["value"] for m in answer["metrics"]}["Average revenue"] == "75.0000"
    assert answer["distributions"] == []  # shares of an incomplete set are not produced


def test_truncated_result_is_flagged_and_not_described_as_complete(answers_factory: Any) -> None:
    answers = answers_factory(ai_sql_exec_max_rows=2)
    _, headers, execution_id = answers.executed()
    answers.model_says(good_reply(summary="Overall, Kerala leads every region.", caveats=[]))
    answer = answers.answer(execution_id, headers)["answer"]
    assert answer["truncated"] is True and answer["row_count"] == 2
    assert any(item["code"] == "truncated" for item in answer["data_limitations"])
    assert any("incomplete" in c for c in answer["caveats"])
    assert answer["distributions"] == [] and answer["rankings"][0]["complete"] is False
    assert "Overall" not in answer["summary"]
    codes = {(i["code"], i["action"]) for i in answer["validation"]["issues"]}
    assert ("overstated_completeness", "rejected") in codes
    assert ("missing_limitation_disclosure", "added") in codes
    assert not any(m["calculation"] == "sum" for m in answer["metrics"])


def test_missing_columns_lower_confidence(answers: Answers) -> None:
    extra = [{"name": "order count", "aggregation": "count", "definition_source": "schema_column"}]
    _, headers, execution_id = answers.executed(extra_metrics=extra)
    answers.model_says(good_reply())
    answer = answers.answer(execution_id, headers)["answer"]
    assert any(item["code"] == "missing_expected_columns" for item in answer["data_limitations"])
    assert answer["confidence"] == "low"


def test_failed_execution_is_rejected(answers: Answers) -> None:
    _, headers, execution_id = answers.executed(body={"success": False, "error": "boom"})
    response = answers.generate(execution_id, headers)
    assert response.status_code == 409 and response.json()["error"]["code"] == "ANSWER_EXECUTION_NOT_SUCCEEDED"
    assert answers.answer_records() == [] and answers.answer_requests() == []
    assert answers.answer_events("answer_rejected")[0].error_category == "execution_not_succeeded"


def test_unknown_execution_and_missing_intent(answers: Answers) -> None:
    _, headers = answers.answerer()
    response = answers.generate("00000000-0000-0000-0000-000000000001", headers)
    assert response.status_code == 404 and response.json()["error"]["code"] == "ANSWER_EXECUTION_NOT_FOUND"
    _, headers, execution_id = answers.executed(with_intent=False)
    response = answers.generate(execution_id, headers)
    assert response.status_code == 409 and response.json()["error"]["code"] == "ANSWER_CONTEXT_UNAVAILABLE"


def test_client_supplied_rows_are_rejected(answers: Answers) -> None:
    _, headers, execution_id = answers.executed()
    response = answers.generate(execution_id, headers, rows=[{"region": "X", "revenue": 1}], summary="fake")
    assert response.status_code == 422 and answers.answer_records() == []


# --- security ---------------------------------------------------------------------------------------------


def test_unauthorized_execution_access(answers: Answers) -> None:
    _, _, execution_id = answers.executed()
    _, other = answers.answerer()
    response = answers.generate(execution_id, other)
    assert response.status_code == 404  # another user's execution is not revealed
    assert answers.answer_events("answer_rejected")[0].error_category == "execution_not_found"
    _, no_permission = answers.answerer(keys=("ai.sql.generate", "ai.sql.validate", "ai.sql.execute"))
    assert answers.generate(execution_id, no_permission).status_code == 403
    _, no_execute = answers.answerer(keys=("ai.answer.generate",))
    assert answers.generate(execution_id, no_execute).status_code == 403


def test_unauthorized_answer_access(answers: Answers) -> None:
    _, other = answers.answerer()
    _, headers, execution_id = answers.executed()
    answers.model_says(good_reply())
    answer_id = answers.answer(execution_id, headers)["answer_id"]
    assert answers.get_answer(answer_id, other).status_code == 404
    assert answers.list_answers(execution_id, other).status_code == 404
    assert answers.regenerate(answer_id, other).status_code == 404
    assert answers.g.ok(answers.get_answer(answer_id, headers))["answer"]["answer_id"] == answer_id


def test_permission_change_withholds_stored_answers_and_blocks_generation(answers: Answers) -> None:
    _, headers, execution_id = answers.executed()
    answers.model_says(good_reply())
    answer_id = answers.answer(execution_id, headers)["answer_id"]
    answers.g.api.sql(
        "UPDATE permissions SET policy_definition = CAST(:p AS jsonb) WHERE key LIKE 'sales.view.%'",
        p=json.dumps({**SOUTH_POLICY, "version": 1, "effect": "allow"}),
    )
    answers.g.api.sql("UPDATE authorization_state SET revision = revision + 1")
    view = answers.g.ok(answers.get_answer(answer_id, headers))
    assert view["delivery"] == "withheld" and view["answer"] is None and "Kerala" not in json.dumps(view)
    assert answers.answer_events("answer_withheld")
    response = answers.generate(execution_id, headers)
    assert response.status_code == 409 and response.json()["error"]["code"] == "ANSWER_RESULT_UNAVAILABLE"


def test_sensitive_columns_never_reach_the_model_or_the_answer(answers: Answers) -> None:
    rows = [{"region": "Kerala", "revenue": 10, "customer_email": "ceo@kerala.example"},
            {"region": "Goa", "revenue": 5, "customer_email": "cfo@goa.example"}]
    _, headers, execution_id = answers.executed(rows)
    answers.model_says(good_reply(direct_answer="Kerala has the highest revenue at 10. Contact customer_email for more.",
                                  key_findings=[]))
    view = answers.answer(execution_id, headers)
    text = json.dumps(view) + json.dumps(answers.answer_requests())
    assert "ceo@kerala.example" not in text and "customer_email" not in json.dumps(view["answer"]["direct_answer"])
    assert ("restricted_data_reference", "rejected") in {(i["code"], i["action"])
                                                          for i in view["answer"]["validation"]["issues"]}


def test_result_integrity_mismatch_is_refused(answers: Answers) -> None:
    _, headers, execution_id = answers.executed()
    answers.g.api.sql(
        "UPDATE sql_query_result_payloads SET rows = rows || CAST(:extra AS jsonb) WHERE execution_id = :id",
        extra=json.dumps([{"region": "Injected", "revenue": 999999}]), id=execution_id,
    )
    response = answers.generate(execution_id, headers)
    assert response.status_code == 409 and response.json()["error"]["code"] == "ANSWER_RESULT_INTEGRITY"
    assert answers.answer_requests() == [] and answers.answer_records() == []
    assert answers.answer_events("answer_rejected")[0].details == {"reason": "row_count_mismatch"}


def test_expired_result_cannot_be_explained(answers: Answers) -> None:
    _, headers, execution_id = answers.executed()
    answers.g.api.sql("UPDATE sql_query_result_payloads SET expires_at = created_at - interval '1 hour', "
                      "created_at = created_at - interval '2 hours'")
    response = answers.generate(execution_id, headers)
    assert response.status_code == 409 and response.json()["error"]["code"] == "ANSWER_RESULT_UNAVAILABLE"


# --- retrieval, regeneration, limits and audit -------------------------------------------------------------


def test_regeneration_is_authorized_bounded_and_audited(answers_factory: Any) -> None:
    answers = answers_factory(ai_answer_max_manual_regenerations=1)
    _, headers, execution_id = answers.executed()
    answers.model_says(good_reply())
    first = answers.answer(execution_id, headers)
    assert first["regenerations_left"] == 1
    answers.model_says(good_reply())
    second = answers.g.ok(answers.regenerate(first["answer_id"], headers))
    assert second["answer_id"] != first["answer_id"] and second["regenerated_from_id"] == first["answer_id"]
    assert second["regenerations_left"] == 0
    response = answers.regenerate(second["answer_id"], headers)
    assert response.status_code == 409 and response.json()["error"]["code"] == "ANSWER_REGENERATION_LIMIT"
    listed = answers.g.ok(answers.list_answers(execution_id, headers))
    assert [i["answer_id"] for i in listed["items"]] == [second["answer_id"], first["answer_id"]]
    assert "direct_answer" not in json.dumps(listed)
    assert [e.event_type for e in answers.answer_events()] == ["answer_generated", "answer_regenerated", "answer_rejected"]


def test_rate_limit(answers_factory: Any) -> None:
    answers = answers_factory(ai_answer_rate_limit_per_user=1)
    _, headers, execution_id = answers.executed()
    answers.model_says(good_reply())
    answers.answer(execution_id, headers)
    response = answers.generate(execution_id, headers)
    assert response.status_code == 429 and "Retry-After" in response.headers


def test_audit_holds_no_prompts_rows_or_secrets(answers: Answers) -> None:
    _, headers, execution_id = answers.executed()
    answers.model_says(good_reply())
    answers.answer(execution_id, headers)
    events = json.dumps([dict(e._mapping) for e in answers.answer_events()], default=str)
    for leaked in ("Kerala", "125000", "business data explanation", "sk_live", "SELECT"):
        assert leaked not in events
    record = answers.answer_records()[0]
    assert record.request_id and record.prompt_version == "answer-generation-v1"


def test_sql_visibility_follows_the_data_permission(answers: Answers) -> None:
    hidden = {**SOUTH_POLICY, "row_filters": [{"column": "customers.region", "operator": "equals", "value": "Kerala"}],
              "allow_sql_view": False}
    user = answers.answerer(policy=hidden)
    _, headers, execution_id = answers.executed(user=user)
    answers.model_says(good_reply())
    view = answers.answer(execution_id, headers)
    assert view["source"]["sql_visible"] is False and "SELECT" not in json.dumps(view)


def test_company_formatting_settings_are_used(answers: Answers) -> None:
    answers.g.ok(answers.g.put("/settings/business.currency", {"value": "EUR"}), 201)
    answers.g.ok(answers.g.put("/settings/business.locale", {"value": "de-DE"}), 201)
    _, headers, execution_id = answers.executed()
    answers.model_says(good_reply(direct_answer="Kerala hat den höchsten Umsatz mit 125.000,50.", summary="Drei Regionen.",
                                  key_findings=[]))
    answer = answers.answer(execution_id, headers)["answer"]
    assert answer["formatting"] == {"locale": "de-DE", "currency": "EUR", "timezone": "UTC"}
    assert answer["validation"]["status"] == "verified"
    total = next(m for m in answer["metrics"] if m["calculation"] == "sum")
    assert total["display_value"] == "185.000,50 EUR" and total["value"] == "185000.5" and total["unit"] == "EUR"
