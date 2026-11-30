"""Module 12 API tests: approval lifecycle, concurrency, connector failures, results, history and security."""

import asyncio
import uuid
from typing import Any

import httpx
import pytest

from tests.query_execution.conftest import EXECUTE, Runner, envelope
from tests.sql_security.conftest import SOUTH_POLICY, VIEW_SQL_POLICY

pytestmark = pytest.mark.postgres


# --- approval lifecycle -----------------------------------------------------------------------------


def test_valid_approval_executes_once_and_returns_a_normalised_result(runner: Runner) -> None:
    user_id, headers, approval_id = runner.approve()
    runner.reply(envelope([{"region": "Kerala", "revenue": 125000.10}, {"region": "Kerala", "revenue": 142000}]))
    body = runner.run(approval_id, headers)
    assert body["status"] == "succeeded" and body["outcome_known"] is True and body["delivery"] == "delivered"
    assert body["columns"] == [
        {"name": "region", "data_type": "string", "nullable": False, "timezone": None, "type_source": "inferred"},
        {"name": "revenue", "data_type": "decimal", "nullable": False, "timezone": None, "type_source": "inferred"},
    ]
    # Exact decimal text, never a rounded float.
    assert body["rows"] == [{"region": "Kerala", "revenue": "125000.1"}, {"region": "Kerala", "revenue": "142000"}]
    assert body["row_count"] == 2 and body["truncated"] is False and body["external_execution_time_ms"] == 45
    # The exact approved SQL (with the row restriction) went out once, by GET, with a correlation header.
    requests = runner.sql_requests()
    assert len(requests) == 1 and requests[0].method == "GET"
    assert "Kerala" in requests[0].url.params["sql"]
    assert requests[0].headers["X-OpsPilot-Execution-Id"] == body["correlation_id"]
    record = runner.records()[0]
    assert record.execution_status == "succeeded" and str(record.user_id) == str(user_id)
    assert record.rows_returned == 2 and record.query_hash and record.duration_ms is not None
    assert [e.event_type for e in runner.events()] == [
        "execution_requested", "execution_dispatched", "execution_succeeded", "result_delivered"]
    assert runner.g.approvals()[0].status == "executed"


def test_execution_takes_no_sql_from_the_client(runner: Runner) -> None:
    _, headers, approval_id = runner.approve()
    response = runner.g.client.post(
        f"/api/v1/ai/sql/approvals/{approval_id}/execute", headers=headers,
        json={"sql": "SELECT * FROM sales.orders", "url": "https://evil.example.com"},
    )
    assert response.status_code == 200, response.text
    sent = runner.sql_requests()[0]
    assert "evil" not in str(sent.url) and "SELECT * FROM" not in sent.url.params["sql"]


def test_consumed_approval_cannot_run_again(runner: Runner) -> None:
    _, headers, approval_id = runner.approve()
    runner.run(approval_id, headers)
    again = runner.run(approval_id, headers)
    assert again["status"] == "rejected" and again["error"]["category"] == "approval_consumed"
    assert again["rows"] == [] and len(runner.sql_requests()) == 1


def test_expired_approval_is_rejected(runner: Runner) -> None:
    _, headers, approval_id = runner.approve()
    runner.g.clock.advance(301)
    body = runner.run(approval_id, headers)
    assert body["status"] == "rejected" and body["error"]["category"] == "approval_expired"
    assert runner.sql_requests() == []


def test_revoked_approval_is_rejected(runner: Runner) -> None:
    _, headers, approval_id = runner.approve()
    runner.g.ok(runner.g.revoke(approval_id, headers))
    body = runner.run(approval_id, headers)
    assert body["status"] == "rejected" and body["error"]["category"] == "approval_revoked"
    assert runner.sql_requests() == []


def test_another_users_approval_is_not_found(runner: Runner) -> None:
    _, _, approval_id = runner.approve()
    _, other = runner.member()
    response = runner.execute(approval_id, other)
    assert response.status_code == 404 and response.json()["error"]["code"] == "SQL_APPROVAL_NOT_FOUND"
    assert runner.execute(str(uuid.uuid4()), other).status_code == 404
    assert runner.records() == [] and runner.sql_requests() == []
    assert runner.events("execution_rejected")[0].error_category == "approval_not_found"
    assert runner.g.approvals()[0].status == "approved"  # not burned by someone else's attempt


def test_inactive_connector_is_rejected_without_burning_the_approval(runner: Runner) -> None:
    _, headers, approval_id = runner.approve()
    runner.g.api.sql("UPDATE external_api_connectors SET is_active = false")
    body = runner.run(approval_id, headers)
    assert body["status"] == "rejected" and body["error"]["category"] == "connector_inactive"
    assert runner.g.approvals()[0].status == "approved" and runner.sql_requests() == []


def test_modified_generation_sql_is_rejected(runner: Runner) -> None:
    _, headers, approval_id = runner.approve()
    generation_id = runner.g.approvals()[0].generation_id
    runner.g.api.sql("UPDATE sql_generations SET generated_sql = generated_sql || ' ' WHERE id = :g", g=generation_id)
    body = runner.run(approval_id, headers)
    assert body["status"] == "rejected" and runner.sql_requests() == []
    assert body["error"]["category"] in ("approval_invalidated", "sql_mismatch")


def test_schema_version_change_is_rejected(runner: Runner) -> None:
    _, headers, approval_id = runner.approve()
    runner.g.api.sql("UPDATE schema_sources SET schema_version = schema_version + 1 WHERE id = :s", s=runner.g.schema_id)
    body = runner.run(approval_id, headers)
    assert body["status"] == "rejected" and body["error"]["category"] == "schema_changed"
    assert runner.sql_requests() == []


def test_permission_change_before_execution_is_rejected(runner: Runner) -> None:
    _, headers, approval_id = runner.approve()
    # A new row restriction changes the permission fingerprint the approval is bound to.
    runner.g.api.sql(
        "UPDATE permissions SET policy_definition = CAST(:p AS jsonb) WHERE key LIKE 'sales.view.%'",
        p=__import__("json").dumps({**SOUTH_POLICY, "version": 1, "effect": "allow"}),
    )
    runner.g.api.sql("UPDATE authorization_state SET revision = revision + 1")
    body = runner.run(approval_id, headers)
    assert body["status"] == "rejected" and body["error"]["category"] == "permission_changed"
    assert runner.sql_requests() == []


def test_execute_needs_the_execute_permission(runner: Runner) -> None:
    _, headers, approval_id = runner.approve(keys=("ai.sql.generate", "ai.sql.validate"))
    assert runner.execute(approval_id, headers).status_code == 403
    assert runner.sql_requests() == []


# --- concurrency ------------------------------------------------------------------------------------


def test_two_simultaneous_requests_execute_the_approval_once(runner: Runner) -> None:
    from app.ai.query_execution.services.execution_service import QueryExecutionService

    user_id, _, approval_id = runner.approve()
    app = runner.g.client.app

    async def one() -> Any:
        async with app.state.database.session() as session:  # type: ignore[attr-defined]
            validation, _, connectors = runner.g._services(session)
            service = QueryExecutionService(session, settings=app.state.settings, validation=validation,  # type: ignore[attr-defined]
                                            authority=app.state.execution_authority, connectors=connectors)  # type: ignore[attr-defined]
            return await service.execute_approved_query(uuid.UUID(approval_id), user_id)

    async def both() -> list[Any]:
        return await asyncio.gather(one(), one())

    results = runner.g.api.run(both)
    statuses = sorted(r.status.value for r in results)
    assert statuses == ["rejected", "succeeded"], statuses
    assert len(runner.sql_requests()) == 1
    rejected = next(r for r in results if r.status.value == "rejected")
    assert rejected.error.category.value == "approval_consumed"


def test_concurrency_limit_per_user(runner_factory: Any) -> None:
    runner = runner_factory(ai_sql_exec_max_concurrent_per_user=1)
    user_id, headers, approval_id = runner.approve()
    # An execution of this user is still in flight.
    runner.g.api.sql(
        "INSERT INTO sql_execution_records (id, user_id, execution_status, started_at) VALUES (:id, :u, 'running', now())",
        id=uuid.uuid4(), u=user_id,
    )
    response = runner.execute(approval_id, headers)
    assert response.status_code == 429 and response.json()["error"]["code"] == "SQL_EXECUTION_CONCURRENCY_LIMIT"
    assert runner.sql_requests() == [] and runner.g.approvals()[0].status == "approved"


def test_stale_in_flight_execution_becomes_outcome_unknown_not_failed(runner: Runner) -> None:
    user_id, headers, _ = runner.approve()
    stale = uuid.uuid4()
    runner.g.api.sql(
        "INSERT INTO sql_execution_records (id, user_id, execution_status, started_at, created_at) "
        "VALUES (:id, :u, 'running', now() - interval '1 hour', now() - interval '1 hour')", id=stale, u=user_id)
    page = runner.g.ok(runner.history(headers))
    item = next(i for i in page["items"] if i["execution_id"] == str(stale))
    assert item["status"] == "outcome_unknown" and item["outcome_known"] is False
    assert runner.events("execution_outcome_unknown")[0].details["retried"] is False


def test_database_failure_while_claiming_sends_nothing(runner: Runner, monkeypatch: pytest.MonkeyPatch) -> None:
    from sqlalchemy.exc import OperationalError

    from app.ai.sql_security.services import execution_service as guard_module

    _, headers, approval_id = runner.approve()

    async def broken(*args: Any, **kwargs: Any) -> bool:
        raise OperationalError("UPDATE", {}, Exception("connection lost"))

    monkeypatch.setattr(guard_module, "consume", broken)
    body = runner.run(approval_id, headers)
    assert body["status"] == "cancelled" and body["error"]["category"] == "internal_error"
    assert runner.sql_requests() == [] and runner.g.approvals()[0].status == "approved"


# --- connector --------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("setup", "status", "category"),
    [
        (lambda r: r.reply({"error": "no"}, status=401), "failed", "connector_auth_failed"),
        (lambda r: r.reply({"error": "down"}, status=503), "failed", "external_api_unavailable"),
        (lambda r: r.fail(httpx.ConnectError("refused")), "failed", "external_api_unavailable"),
        (lambda r: r.fail(httpx.ConnectTimeout("slow connect")), "failed", "external_api_timeout"),
        (lambda r: r.fail(httpx.ReadTimeout("no answer")), "timed_out", "external_api_timeout"),
        (lambda r: r.fail(httpx.RemoteProtocolError("connection lost")), "outcome_unknown", "outcome_unknown"),
        (lambda r: r.reply(raw=b"{not json"), "failed", "invalid_json"),
        (lambda r: r.reply({"success": True, "rows": []}), "failed", "invalid_response_structure"),
        (lambda r: r.reply({"success": False, "error": {"code": "SYNTAX"}}), "failed", "external_api_error"),
        (lambda r: r.reply(raw=b"<html></html>", content_type="text/html"), "failed", "invalid_response_structure"),
    ],
)
def test_connector_failures_are_categorised_and_never_retried(runner: Runner, setup: Any, status: str, category: str) -> None:
    _, headers, approval_id = runner.approve()
    setup(runner)
    body = runner.run(approval_id, headers)
    assert body["status"] == status and body["error"]["category"] == category
    assert body["rows"] == [] and body["delivery"] == "none"
    assert body["outcome_known"] is (status == "failed")
    assert len(runner.sql_requests()) == 1  # sent once, never retried
    text = str(body)
    assert "sk_live" not in text and "Traceback" not in text and "SELECT" not in text


def test_outcome_unknown_is_audited_and_the_approval_stays_spent(runner: Runner) -> None:
    _, headers, approval_id = runner.approve()
    runner.fail(httpx.ReadError("reset after send"))
    body = runner.run(approval_id, headers)
    assert body["status"] == "outcome_unknown"
    event = runner.events("execution_outcome_unknown")[0]
    assert event.details["retried"] is False and event.execution_reference is not None
    # The record cannot later be turned into a success.
    with pytest.raises(Exception):
        runner.g.api.sql("UPDATE sql_execution_records SET execution_status = 'succeeded', error_category = NULL")
    again = runner.run(approval_id, headers)
    assert again["error"]["category"] == "approval_consumed" and len(runner.sql_requests()) == 1


def test_url_too_long_is_refused_before_sending(runner_factory: Any) -> None:
    runner = runner_factory(connector_max_url_length=512)
    long_sql = ("SELECT c.region, SUM(o.total_amount) AS revenue FROM sales.orders AS o JOIN sales.customers AS c "
                f"ON o.customer_id = c.id WHERE c.name <> '{'x' * 400}' GROUP BY c.region LIMIT 5")
    _, headers, approval_id = runner.approve(long_sql)
    body = runner.run(approval_id, headers)
    assert body["status"] == "failed" and body["error"]["category"] == "url_too_long"
    assert runner.sql_requests() == []


def test_disallowed_destination_is_refused(runner: Runner) -> None:
    _, headers, approval_id = runner.approve()
    runner.g.company  # the host now resolves to a private address
    from tests.connectors.conftest import COMPANY_HOST

    runner.g.client.app.state.connector_policy.resolver.answers[COMPANY_HOST] = ["10.9.9.9"]  # type: ignore[attr-defined]
    body = runner.run(approval_id, headers)
    assert body["status"] == "failed" and body["error"]["category"] == "destination_rejected"
    assert runner.sql_requests() == []


def test_oversized_response_is_refused(runner_factory: Any) -> None:
    runner = runner_factory(ai_sql_exec_max_response_bytes=1024)
    _, headers, approval_id = runner.approve()
    runner.reply(envelope([{"region": "x" * 100, "revenue": i} for i in range(50)]))
    body = runner.run(approval_id, headers)
    assert body["status"] == "failed" and body["error"]["category"] == "response_too_large"


# --- response validation and normalisation ---------------------------------------------------------------


def test_empty_result_is_a_success_with_no_rows(runner: Runner) -> None:
    _, headers, approval_id = runner.approve()
    runner.reply(envelope([], columns=[{"name": "region", "type": "varchar"}, {"name": "revenue", "type": "numeric"}]))
    body = runner.run(approval_id, headers)
    assert body["status"] == "succeeded" and body["rows"] == [] and body["row_count"] == 0
    assert [c["data_type"] for c in body["columns"]] == ["string", "decimal"]


def test_inconsistent_rows_are_rejected_not_padded(runner: Runner) -> None:
    _, headers, approval_id = runner.approve()
    runner.reply(envelope([{"region": "A", "revenue": 1}, {"region": "B"}]))
    body = runner.run(approval_id, headers)
    assert body["status"] == "failed" and body["error"]["category"] == "invalid_response_structure"


def test_declared_types_dates_nulls_and_large_integers(runner: Runner) -> None:
    sql = ("SELECT c.region, SUM(o.total_amount) AS revenue FROM sales.orders AS o JOIN sales.customers AS c "
           "ON o.customer_id = c.id GROUP BY c.region LIMIT 5")
    _, headers, approval_id = runner.approve(sql)
    runner.reply(envelope(
        [{"region": None, "revenue": 9007199254740993}, {"region": "2026-10-01", "revenue": None}],
        columns=[{"name": "region", "type": "date"}, {"name": "revenue", "type": "bigint"}],
    ))
    body = runner.run(approval_id, headers)
    assert body["status"] == "succeeded", body
    assert body["rows"] == [{"region": None, "revenue": "9007199254740993"}, {"region": "2026-10-01", "revenue": None}]
    assert [(c["data_type"], c["nullable"], c["type_source"]) for c in body["columns"]] == [
        ("date", True, "declared"), ("integer", True, "declared")]


def test_unselected_columns_from_the_api_are_withheld(runner: Runner) -> None:
    _, headers, approval_id = runner.approve()
    runner.reply(envelope([{"region": "Kerala", "revenue": 5, "customer_email": "a@b.c"}]))
    body = runner.run(approval_id, headers)
    assert body["status"] == "succeeded"
    assert [c["name"] for c in body["columns"]] == ["region", "revenue"]
    assert body["rows"] == [{"region": "Kerala", "revenue": 5}] and body["withheld_columns_count"] == 1
    assert "customer_email" not in str(body) and runner.events("columns_withheld")


def test_row_limit_truncation_is_explicit(runner_factory: Any) -> None:
    runner = runner_factory(ai_sql_exec_max_rows=2)
    _, headers, approval_id = runner.approve()
    runner.reply(envelope([{"region": f"R{i}", "revenue": i} for i in range(5)]))
    body = runner.run(approval_id, headers)
    assert body["status"] == "succeeded" and body["truncated"] is True
    assert body["row_count"] == 2 and body["rows_received"] == 5 and body["truncation_reasons"] == ["row_limit"]
    assert body["limit_reached"] is True and body["query_row_limit"] == 5  # the SQL's own LIMIT 5 was reached
    meta = runner.g.ok(runner.metadata(body["execution_id"], headers))
    assert meta["truncated"] is True and meta["rows_received"] == 5 and meta["row_count"] == 2


# --- result security --------------------------------------------------------------------------------


def test_results_are_only_for_the_requesting_user(runner: Runner) -> None:
    _, headers, approval_id = runner.approve()
    execution_id = runner.run(approval_id, headers)["execution_id"]
    _, other = runner.member()
    assert runner.result(execution_id, other).status_code == 404
    assert runner.metadata(execution_id, other).status_code == 404
    assert runner.result(str(uuid.uuid4()), headers).status_code == 404
    assert runner.g.ok(runner.history(other))["items"] == []


def test_auditor_sees_metadata_but_never_rows(runner: Runner) -> None:
    _, headers, approval_id = runner.approve()
    execution_id = runner.run(approval_id, headers)["execution_id"]
    auditor = runner.g.admin  # ai.sql.execution.read_all is administrator-only
    body = runner.g.ok(runner.result(execution_id, auditor))
    assert body["delivery"] == "restricted" and body["rows"] == [] and body["sql"] is None
    assert body["requested_by"]["user_id"]
    page = runner.g.ok(runner.history(auditor, "?scope=all"))
    assert any(i["execution_id"] == execution_id and i["is_own"] is False for i in page["items"])
    _, plain = runner.member()
    assert runner.history(plain, "?scope=all").status_code == 422


def test_permission_change_after_execution_withholds_the_result(runner: Runner) -> None:
    _, headers, approval_id = runner.approve()
    body = runner.run(approval_id, headers)
    assert body["delivery"] == "delivered"
    runner.g.api.sql(
        "UPDATE permissions SET policy_definition = CAST(:p AS jsonb) WHERE key LIKE 'sales.view.%'",
        p=__import__("json").dumps({**SOUTH_POLICY, "version": 1, "effect": "allow"}),
    )
    runner.g.api.sql("UPDATE authorization_state SET revision = revision + 1")
    later = runner.g.ok(runner.result(body["execution_id"], headers))
    assert later["delivery"] == "withheld" and later["rows"] == []
    assert runner.events("result_withheld")
    assert runner.g.api.sql("SELECT count(*) AS n FROM sql_query_result_payloads")[0].n == 0


def test_sql_text_follows_sql_view_permission(runner: Runner) -> None:
    no_view = {**VIEW_SQL_POLICY, "allow_sql_view": False}
    _, headers, approval_id = runner.approve(policy=no_view)
    body = runner.run(approval_id, headers)
    assert body["sql"] is None and body["sql_visible"] is False
    _, headers2, approval2 = runner.approve()
    body2 = runner.run(approval2, headers2)
    assert body2["sql_visible"] is True and "Kerala" in body2["sql"]
    page = runner.g.ok(runner.history(headers2))
    assert "sql" not in page["items"][0]


def test_export_needs_both_permissions(runner: Runner) -> None:
    _, headers, approval_id = runner.approve(policy={**VIEW_SQL_POLICY, "allow_export": False}, )
    execution_id = runner.run(approval_id, headers)["execution_id"]
    assert runner.export(execution_id, headers).status_code == 403  # no ai.sql.result.export
    _, headers2, approval2 = runner.approve(policy={**VIEW_SQL_POLICY, "allow_export": False}, )
    user = runner.member("ai.sql.result.export", policy={**VIEW_SQL_POLICY, "allow_export": False})
    _, headers3, approval3 = runner.approve(user=user)
    execution3 = runner.run(approval3, headers3)["execution_id"]
    denied = runner.export(execution3, headers3)
    assert denied.status_code == 403 and denied.json()["error"]["code"] == "SQL_RESULT_EXPORT_DENIED"
    user4 = runner.member("ai.sql.result.export", policy={**VIEW_SQL_POLICY, "allow_export": True})
    _, headers4, approval4 = runner.approve(user=user4)
    runner.reply(envelope([{"region": "=HYPERLINK(1)", "revenue": -5}]))
    execution4 = runner.run(approval4, headers4)
    assert execution4["can_export"] is True
    csv = runner.export(execution4["execution_id"], headers4)
    assert csv.status_code == 200 and csv.headers["content-type"].startswith("text/csv")
    assert csv.text.splitlines() == ["region,revenue", "'=HYPERLINK(1),-5"]
    assert runner.events("result_exported")


def test_expired_result_keeps_metadata_only(runner: Runner) -> None:
    _, headers, approval_id = runner.approve()
    execution_id = runner.run(approval_id, headers)["execution_id"]
    runner.g.clock.advance(61 * 60)
    body = runner.g.ok(runner.result(execution_id, headers))
    assert body["delivery"] == "expired" and body["rows"] == [] and body["row_count"] == 1


# --- history ----------------------------------------------------------------------------------------


def test_history_pagination_and_filters(runner: Runner) -> None:
    user = runner.member()
    for _ in range(3):
        _, headers, approval_id = runner.approve(user=user)
        runner.run(approval_id, headers)
    _, headers, approval_id = runner.approve(user=user)
    runner.fail(httpx.ConnectError("down"))
    runner.run(approval_id, headers)
    page = runner.g.ok(runner.history(headers, "?limit=2"))
    assert page["total"] == 4 and len(page["items"]) == 2
    failed = runner.g.ok(runner.history(headers, "?status=failed"))
    assert failed["total"] == 1 and failed["items"][0]["status"] == "failed"
    future = runner.g.ok(runner.history(headers, "?from=2999-01-01T00:00:00Z"))
    assert future["total"] == 0
    assert runner.history(headers, "?from=2026-02-01T00:00:00Z&to=2026-01-01T00:00:00Z").status_code == 422


def test_secrets_and_sql_never_reach_the_audit_log(runner: Runner) -> None:
    _, headers, approval_id = runner.approve()
    runner.run(approval_id, headers)
    for event in runner.events():
        text = str(dict(event._mapping))
        assert "sk_live" not in text and "SELECT" not in text and "Kerala" not in text


EXECUTE_KEYS = EXECUTE
