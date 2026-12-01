"""Module 17: usage monitoring is computed from persisted records only, and never invents numbers."""

import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest

from tests.admin.conftest import Admin

pytestmark = pytest.mark.postgres


def _at(hours_ago: float) -> datetime:
    return datetime.now(UTC) - timedelta(hours=hours_ago)


def _q(value: datetime) -> str:
    return value.isoformat().replace("+", "%2B")


def _usage(admin: Admin, *, status: str = "success", tokens: tuple[int | None, int | None, int | None] = (None,) * 3,
           latency: int = 100, hours_ago: float = 1, provider: str = "nvidia", model: str = "m1",
           user: uuid.UUID | None = None) -> None:
    admin.sql("INSERT INTO ai_usage_records (provider, model, operation, status, error_category, input_tokens, "
              "output_tokens, total_tokens, latency_ms, attempts, request_id, user_id, created_at) VALUES "
              "(:p, :m, 'answer_generation', :s, :e, :i, :o, :t, :l, 1, :r, :u, :at)",
              p=provider, m=model, s=status, e="timeout" if status == "failure" else None, i=tokens[0], o=tokens[1],
              t=tokens[2], l=latency, r=uuid.uuid4().hex, u=user, at=_at(hours_ago))


def _execution(admin: Admin, user: uuid.UUID, status: str, *, duration: int | None = None, rows: int | None = None,
               hours_ago: float = 1) -> uuid.UUID:
    execution_id = uuid.uuid4()
    error = None if status in ("pending", "running", "succeeded") else "external_api_unavailable"
    admin.sql("INSERT INTO sql_execution_records (id, user_id, execution_status, error_category, started_at, "
              "completed_at, duration_ms, rows_returned, created_at) VALUES (:id, :u, :s, :e, :at, :done, :d, :r, :at)",
              id=execution_id, u=user, s=status, e=error, at=_at(hours_ago),
              done=None if status in ("pending", "running") else _at(hours_ago), d=duration, r=rows)
    return execution_id


def _summary(admin: Admin, headers: dict[str, str] | None = None, hours: float = 24) -> dict[str, Any]:
    return admin.ok(admin.get(f"/admin/usage/summary?date_from={_q(_at(hours))}", headers))


def test_ai_usage_matches_the_persisted_records(admin: Admin) -> None:
    _usage(admin, tokens=(10, 5, 15), latency=100)
    _usage(admin, tokens=(None, None, None), latency=300)  # the provider reported no usage
    _usage(admin, status="failure", latency=200, model="m2")
    _usage(admin, tokens=(7, 3, None), latency=50, hours_ago=30)  # outside the range

    ai = _summary(admin)["ai"]

    assert (ai["requests"], ai["successful"], ai["failed"]) == (3, 2, 1)
    assert ai["success_rate"] == pytest.approx(2 / 3, abs=1e-3)
    assert ai["avg_latency_ms"] == 200.0
    assert ai["requests_with_usage"] == 1 and ai["token_usage_available"] is True
    assert (ai["input_tokens"], ai["output_tokens"], ai["total_tokens"]) == (10, 5, 15)
    assert ai["token_coverage"] == pytest.approx(1 / 3, abs=1e-3)
    assert ai["cost"] == {"available": False, "reason": ai["cost"]["reason"]}
    by_model = {p["model"]: p for p in ai["by_provider"]}
    assert by_model["m1"]["total_tokens"] == 15 and by_model["m2"]["total_tokens"] is None


def test_missing_token_metadata_is_unavailable_not_zero(admin: Admin) -> None:
    _usage(admin)
    _usage(admin)
    ai = _summary(admin)["ai"]
    assert ai["requests"] == 2 and ai["requests_with_usage"] == 0
    assert ai["token_usage_available"] is False
    assert ai["input_tokens"] is None and ai["output_tokens"] is None and ai["total_tokens"] is None

    # A total computed from reported input and output is reported data, not an estimate.
    _usage(admin, tokens=(4, 6, None))
    assert _summary(admin)["ai"]["total_tokens"] == 10


def test_nothing_recorded_gives_zero_counts_and_null_rates(admin: Admin) -> None:
    summary = _summary(admin)
    assert summary["ai"]["requests"] == 0 and summary["ai"]["success_rate"] is None
    assert summary["ai"]["avg_latency_ms"] is None and summary["ai"]["token_coverage"] is None
    assert summary["queries"]["success_rate"] is None and summary["queries"]["avg_duration_ms"] is None
    assert summary["connectors"]["failure_rate"] is None


def test_query_statistics(admin: Admin) -> None:
    member_id, _ = admin.member()
    _execution(admin, member_id, "succeeded", duration=100, rows=40)
    _execution(admin, member_id, "succeeded", duration=300, rows=2)
    _execution(admin, member_id, "failed", duration=500)
    _execution(admin, member_id, "rejected")
    _execution(admin, member_id, "running")
    _execution(admin, member_id, "succeeded", duration=900, hours_ago=48)

    q = _summary(admin)["queries"]
    assert (q["executions"], q["succeeded"], q["failed"], q["rejected"], q["in_progress"]) == (5, 2, 1, 1, 1)
    assert q["success_rate"] == pytest.approx(2 / 3, abs=1e-3)  # rejected never reached the company API
    assert q["avg_duration_ms"] == 300.0 and q["rows_returned"] == 42


def test_connector_and_export_statistics(admin: Admin) -> None:
    member_id, _ = admin.member()
    for status in ("success", "success", "failure", "rejected"):
        admin.sql("INSERT INTO connector_audit_events (operation_type, status, duration_ms) VALUES "
                  "('executed', :s, 80)", s=status)
    admin.sql("INSERT INTO connector_audit_events (operation_type, status) VALUES ('updated', 'success')")
    execution_id = _execution(admin, member_id, "succeeded", duration=10, rows=1)
    for status, fmt in (("failed", "csv"), ("pending", "pdf"), ("cancelled", "csv")):
        admin.sql("INSERT INTO export_jobs (user_id, source_type, export_format, execution_id, status) VALUES "
                  "(:u, 'query_result', :f, :e, :s)", u=member_id, f=fmt, e=execution_id, s=status)
    admin.sql("INSERT INTO export_events (event_type, user_id) VALUES ('export_downloaded', :u)", u=member_id)

    summary = _summary(admin)
    c = summary["connectors"]
    assert (c["requests"], c["failures"], c["rejected"]) == (4, 1, 1)
    assert c["failure_rate"] == 0.25 and c["avg_duration_ms"] == 80.0
    e = summary["exports"]
    assert (e["requested"], e["failed"], e["in_progress"], e["cancelled"], e["downloads"]) == (3, 1, 1, 1, 1)
    assert {f["format"]: (f["requested"], f["failed"]) for f in e["by_format"]} == {"csv": (2, 1), "pdf": (1, 0)}
    assert summary["errors"] == 1 + 1  # one connector failure, one export failure


def test_active_users_count_distinct_people_with_recorded_activity(admin: Admin) -> None:
    member_id, _ = admin.member()  # signs in (login_succeeded)
    other_id, _ = admin.member()
    _usage(admin, user=member_id)
    _execution(admin, other_id, "succeeded", duration=1, rows=1)
    admin.api.login("member1@example.com", "wrong")

    users = _summary(admin)["users"]
    # The administrator and both members signed in.
    assert users["active_users"] == 3
    assert users["sign_ins"] == 3 and users["failed_sign_ins"] == 1
    assert users["accounts"] == 3 and users["active_accounts"] == 3


def test_timeseries_buckets_and_unavailable_values(admin: Admin) -> None:
    _usage(admin, tokens=(1, 1, 2), hours_ago=2.2)
    _usage(admin, hours_ago=2.1)
    _usage(admin, hours_ago=0.1)
    start = (datetime.now(UTC) - timedelta(hours=5)).replace(minute=0, second=0, microsecond=0)
    query = f"interval=hour&timezone=UTC&date_from={_q(start)}"

    requests = admin.ok(admin.get(f"/admin/usage/timeseries?metric=ai_requests&{query}"))
    values = [p["value"] for p in requests["points"]]
    assert sum(values) == 3 and values.count(0.0) >= 3 and requests["unit"] == "requests"
    tokens = admin.ok(admin.get(f"/admin/usage/timeseries?metric=ai_tokens&{query}"))
    token_values = [p["value"] for p in tokens["points"]]
    assert 2.0 in token_values
    # The latest bucket had a request without reported tokens: unavailable, not zero.
    assert token_values[-1] is None and 0.0 not in token_values


@pytest.mark.parametrize("query", [
    "metric=ai_requests&interval=hour&date_from=2026-01-01T00:00:00Z&date_to=2026-02-01T00:00:00Z",
    "metric=ai_requests&date_from=2024-01-01T00:00:00Z&date_to=2026-01-01T00:00:00Z",
    "metric=unknown",
    "metric=ai_requests&timezone=Mars/Base",
    "metric=ai_requests&interval=minute",
])
def test_timeseries_ranges_are_bounded(admin: Admin, query: str) -> None:
    assert admin.get(f"/admin/usage/timeseries?{query}").status_code == 422


def test_summary_range_is_bounded(admin: Admin) -> None:
    assert admin.get("/admin/usage/summary?date_from=2020-01-01T00:00:00Z").status_code == 422
    assert admin.get("/admin/usage/connectors?date_from=2027-01-01T00:00:00Z&date_to=2026-01-01T00:00:00Z"
                     ).status_code == 422


def test_usage_needs_usage_read(admin: Admin) -> None:
    _, nobody = admin.member("audit.read")
    _, viewer = admin.member("usage.read")
    for path in ("/admin/usage/summary", "/admin/usage/timeseries?metric=ai_requests", "/admin/usage/connectors",
                 "/admin/usage/health"):
        assert admin.get(path, nobody).status_code == 403, path
        assert admin.get(path, viewer).status_code == 200, path
    assert admin.client.get("/api/v1/admin/usage/summary").status_code == 401


def test_connector_health_and_system_health(admin: Admin) -> None:
    source_id = uuid.uuid4()
    connector_id = uuid.uuid4()
    admin.sql("INSERT INTO schema_sources (id, name, database_type, dialect) VALUES (:id, 'Sales', 'postgresql', "
              "'postgres')", id=source_id)
    admin.sql("INSERT INTO external_api_connectors (id, name, schema_source_id, base_url, endpoint_path, is_active, "
              "last_test_status, last_error_category) VALUES (:id, 'Sales API', :s, 'https://api.example.com', "
              "'/sql', true, 'failed', 'timeout')", id=connector_id, s=source_id)
    for status in ("success", "failure", "failure"):
        admin.sql("INSERT INTO connector_audit_events (connector_id, operation_type, status, duration_ms) VALUES "
                  "(:c, 'executed', :s, 30)", c=connector_id, s=status)

    items = admin.ok(admin.get("/admin/usage/connectors"))["items"]
    assert len(items) == 1
    item = items[0]
    assert (item["name"], item["requests"], item["failures"]) == ("Sales API", 3, 2)
    assert item["failure_rate"] == pytest.approx(2 / 3, abs=1e-3) and item["last_error_category"] == "timeout"

    _, viewer = admin.member("usage.read")
    health = admin.ok(admin.get("/admin/usage/health", viewer))
    components = {c["name"]: c["status"] for c in health["components"]}
    assert components == {"database": "ok", "ai_provider": "ok", "connectors": "degraded", "encryption": "ok",
                          "export_worker": "ok"}
    assert health["errors_last_24h"] >= 2
    error = health["recent_errors"][0]
    # Recent errors never carry actors or metadata (those need audit.read).
    assert set(error) == {"source", "source_label", "action", "outcome", "occurred_at", "resource_type", "record_id"}
