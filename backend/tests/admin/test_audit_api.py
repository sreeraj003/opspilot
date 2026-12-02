"""Module 17: audit log explorer (search, filters, pagination, redaction, access) and retention."""

import json
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from sqlalchemy.exc import DBAPIError

from tests.admin.conftest import Admin
from tests.auth.conftest import ADMIN_EMAIL

pytestmark = pytest.mark.postgres


def _at(days_ago: float) -> datetime:
    return datetime.now(UTC) - timedelta(days=days_ago)


def _connector_event(admin: Admin, *, days_ago: float = 0, status: str = "success", user: uuid.UUID | None = None,
                     details: dict[str, Any] | None = None, operation: str = "executed") -> str:
    event_id = uuid.uuid4()
    admin.sql("INSERT INTO connector_audit_events (id, requesting_user_id, operation_type, status, duration_ms, "
              "details, created_at) VALUES (:id, :user, :op, :status, 40, CAST(:details AS jsonb), :at)",
              id=event_id, user=user, op=operation, status=status, details=json.dumps(details or {}),
              at=_at(days_ago))
    return f"connector:{event_id}"


def _records(admin: Admin, query: str = "", headers: dict[str, str] | None = None) -> dict[str, Any]:
    return admin.ok(admin.get(f"/admin/audit/records{('?' + query) if query else ''}", headers))


# --- search ----------------------------------------------------------------------------------------------------


def test_search_combines_every_area_newest_first(admin: Admin) -> None:
    admin.api.login("nobody@example.com", "wrong")  # failed sign-in (no such account)
    admin.ok(admin.put("/admin/settings/query_limits", {"values": {"guard_max_joins": 3}}))
    connector = _connector_event(admin, status="failure", user=admin.admin_id)

    page = _records(admin)
    actions = [(i["source"], i["action"], i["outcome"]) for i in page["items"]]

    assert ("administration", "settings_updated", "success") in actions
    assert ("connector", "executed", "failure") in actions
    assert ("authentication", "login_failed", "failure") in actions
    assert ("authentication", "login_succeeded", "success") in actions
    times = [i["occurred_at"] for i in page["items"]]
    assert times == sorted(times, reverse=True)
    assert page["total"] == len(page["items"]) and page["total_is_lower_bound"] is False
    record = next(i for i in page["items"] if i["id"] == connector)
    assert record["actor"] == {"id": str(admin.admin_id), "email": ADMIN_EMAIL, "full_name": "Installation Admin"}


def test_pagination_is_stable_and_bounded(admin: Admin) -> None:
    for days in range(5):
        _connector_event(admin, days_ago=days + 0.5)
    first = _records(admin, "source=connector&limit=2")
    second = _records(admin, "source=connector&limit=2&offset=2")
    third = _records(admin, "source=connector&limit=2&offset=4")

    ids = [i["id"] for p in (first, second, third) for i in p["items"]]
    assert len(ids) == 5 and len(set(ids)) == 5
    assert first["total"] == 5 and third["items"][0]["occurred_at"] < first["items"][0]["occurred_at"]
    assert admin.get("/admin/audit/records?limit=101").status_code == 422
    assert admin.get("/admin/audit/records?offset=10001").status_code == 422


def test_filters(admin: Admin) -> None:
    member_id, _ = admin.member()
    _connector_event(admin, status="failure", user=member_id)
    _connector_event(admin, status="rejected", user=member_id, operation="tested")
    _connector_event(admin, status="success", user=admin.admin_id)
    _connector_event(admin, status="failure", user=member_id, days_ago=20)

    def actions(query: str) -> list[tuple[str, str]]:
        return [(i["action"], i["outcome"]) for i in _records(admin, query)["items"]]

    assert actions(f"source=connector&actor_user_id={member_id}") == [("tested", "denied"), ("executed", "failure")]
    assert actions("source=connector&outcome=failure") == [("executed", "failure")]
    assert actions("category=connector&action=tested") == [("tested", "denied")]
    assert actions("outcome=denied&resource_type=connector") == [("tested", "denied")]
    since = (_at(30)).isoformat()
    assert len(actions(f"source=connector&outcome=failure&date_from={since}".replace("+", "%2B"))) == 2
    assert actions("source=exports") == []


@pytest.mark.parametrize("query", [
    "date_from=2026-01-10T00:00:00Z&date_to=2026-01-01T00:00:00Z",
    "date_from=2024-01-01T00:00:00Z&date_to=2026-01-01T00:00:00Z",
    "date_to=2099-01-01T00:00:00Z",
    "source=nonsense",
    "outcome=maybe",
    "actor_user_id=not-a-uuid",
])
def test_invalid_search_parameters_are_rejected(admin: Admin, query: str) -> None:
    assert admin.get(f"/admin/audit/records?{query}").status_code == 422


# --- access ----------------------------------------------------------------------------------------------------


def test_audit_access_needs_audit_read(admin: Admin) -> None:
    _, nobody = admin.member("users:read")
    _, auditor = admin.member("audit.read")
    _, auditor_with_users = admin.member("audit.read", "users:read")
    connector = _connector_event(admin, user=admin.admin_id)

    assert admin.client.get("/api/v1/admin/audit/records").status_code == 401
    for path in ("/admin/audit/records", f"/admin/audit/records/{connector}", "/admin/audit/facets",
                 "/admin/audit/retention"):
        assert admin.get(path, nobody).status_code == 403, path
    assert admin.post("/admin/audit/retention/apply", None, auditor).status_code == 403

    plain = next(i for i in _records(admin, "source=connector", auditor)["items"] if i["id"] == connector)
    assert plain["actor"] == {"id": str(admin.admin_id), "email": None, "full_name": None}
    named = next(i for i in _records(admin, "source=connector", auditor_with_users)["items"] if i["id"] == connector)
    assert named["actor"]["email"] == ADMIN_EMAIL


def test_no_endpoint_changes_or_deletes_audit_records(admin: Admin) -> None:
    connector = _connector_event(admin)
    for method in ("PUT", "PATCH", "DELETE"):
        response = admin.client.request(method, f"/api/v1/admin/audit/records/{connector}", headers=admin.admin)
        assert response.status_code == 405


def test_the_database_refuses_changes_to_audit_records(admin: Admin) -> None:
    _connector_event(admin)
    with pytest.raises(DBAPIError, match="append-only"):
        admin.sql("UPDATE connector_audit_events SET status = 'failure'")
    with pytest.raises(DBAPIError, match="only be removed by audit retention"):
        admin.sql("DELETE FROM connector_audit_events")
    with pytest.raises(DBAPIError, match="only be removed by audit retention"):
        admin.sql("DELETE FROM auth_events")
    # Clearing a reference (ON DELETE SET NULL) still works.
    member_id, _ = admin.member()
    _connector_event(admin, user=member_id)
    admin.sql("DELETE FROM users WHERE id = :id", id=member_id)
    assert admin.sql("SELECT count(*) FROM connector_audit_events WHERE requesting_user_id IS NULL")[0][0] >= 1


# --- detail and redaction ------------------------------------------------------------------------------------------


def test_detail_view_redacts_secrets_sql_literals_and_content(admin: Admin) -> None:
    record = _connector_event(admin, status="failure", details={
        "api_key": "sk-live-should-not-show-0123", "sql": "SELECT * FROM sales WHERE region = 'Karnataka'",
        "step": "SELECT amount FROM sales WHERE region = 'Kerala' AND amount > 5000",
        "note": "header Bearer eyJhbGciOiJIUzI1NiJ9.payload", "changed_fields": ["timeout_seconds"],
    })
    response = admin.get(f"/admin/audit/records/{record}")
    detail = admin.ok(response)

    assert "sk-live-should-not-show" not in response.text and "Karnataka" not in response.text
    assert "Kerala" not in response.text and "5000" not in response.text and "eyJhbGci" not in response.text
    details = detail["metadata"]["details"]
    assert details["api_key"] == "[REDACTED]" and details["sql"] == "[REDACTED]"
    assert details["step"] == "SELECT amount FROM sales WHERE region = '?' AND amount > ?"
    assert details["changed_fields"] == ["timeout_seconds"]
    assert detail["metadata"]["status"] == "failure" and detail["metadata_restricted"] is False


def test_sql_security_metadata_needs_the_security_audit_permission(admin: Admin) -> None:
    event_id = uuid.uuid4()
    admin.sql("INSERT INTO sql_security_events (id, event_type, status, rejection_category, violation_codes, "
              "user_id) VALUES (:id, 'validation_completed', 'rejected', 'schema_reference', "
              "'[\"unknown_table\"]'::jsonb, :user)", id=event_id, user=admin.admin_id)
    _, auditor = admin.member("audit.read")

    restricted = admin.ok(admin.get(f"/admin/audit/records/sql_security:{event_id}", auditor))
    assert restricted["metadata"] == {} and restricted["metadata_restricted"] is True
    assert restricted["outcome"] == "denied" and restricted["action"] == "validation_completed"
    full = admin.ok(admin.get(f"/admin/audit/records/sql_security:{event_id}"))
    assert full["metadata"]["violation_codes"] == ["unknown_table"]


def test_unknown_records_are_not_found(admin: Admin) -> None:
    assert admin.get(f"/admin/audit/records/connector:{uuid.uuid4()}").status_code == 404
    assert admin.get(f"/admin/audit/records/nonsense:{uuid.uuid4()}").status_code == 404
    assert admin.get("/admin/audit/records/connector:123").status_code == 422


def test_facets_list_sources_and_actions(admin: Admin) -> None:
    facets = admin.ok(admin.get("/admin/audit/facets"))
    names = {s["name"] for s in facets["sources"]}
    assert {"authentication", "access", "schema", "connector", "sql_security", "query_execution", "exports",
            "administration", "question_understanding", "sql_generation", "answers", "visualizations", "conversations"} == names
    admin_source = next(s for s in facets["sources"] if s["name"] == "administration")
    assert "settings_updated" in admin_source["actions"] and "permission_denied" in admin_source["actions"]
    assert facets["max_range_days"] == 366


# --- retention -----------------------------------------------------------------------------------------------------


def test_retention_removes_only_expired_records_and_is_audited(admin: Admin) -> None:
    old = _connector_event(admin, days_ago=200)
    recent = _connector_event(admin, days_ago=10)
    admin.sql("INSERT INTO ai_usage_records (provider, model, operation, status, latency_ms, attempts, request_id, "
              "created_at) VALUES ('nvidia', 'm', 'x', 'success', 5, 1, 'r1', :at), "
              "('nvidia', 'm', 'x', 'success', 5, 1, 'r2', :now)", at=_at(100), now=_at(1))

    status = admin.ok(admin.get("/admin/audit/retention"))
    assert status["audit_retention_days"] is None and all(t["expired_records"] == 0 for t in status["tables"])
    nothing = admin.ok(admin.post("/admin/audit/retention/apply"))
    assert nothing["deleted"] == {}

    admin.ok(admin.put("/admin/settings/retention", {"values": {"audit_retention_days": 90,
                                                                "usage_retention_days": 30}}))
    status = admin.ok(admin.get("/admin/audit/retention"))
    expired = {t["table"]: t["expired_records"] for t in status["tables"]}
    assert expired["connector_audit_events"] == 1 and expired["ai_usage_records"] == 1

    result = admin.ok(admin.post("/admin/audit/retention/apply"))
    assert result["deleted"] == {"connector_audit_events": 1, "ai_usage_records": 1} and result["complete"] is True
    ids = {i["id"] for i in _records(admin, f"source=connector&date_from={_at(300).isoformat()}".replace("+", "%2B"))["items"]}
    assert recent in ids and old not in ids
    assert admin.sql("SELECT count(*) FROM ai_usage_records")[0][0] == 1
    run = admin.admin_events("audit_retention_applied")[-1]
    assert run.actor_user_id == admin.admin_id and run.details["deleted"] == result["deleted"]
    assert admin.ok(admin.get("/admin/audit/retention"))["last_run_at"] is not None
