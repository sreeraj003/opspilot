"""Module 19 security regression tests across module boundaries.

The SQL guard, connector, execution, export and authentication modules each
have their own tests. These tests attack the *assembled* workflow: hostile SQL
is approved (or not) by the guard and then really executed by
``CompanySqlApi``, a mock company GET API that runs the SQL on sample data, so
a row-level bypass would show up as rows the user must not see. State changes
between approval and execution, connector-level attacks (DNS rebinding,
redirects, oversized or malformed responses, timeouts) and export tampering are
exercised through the public API.
"""

import json
import logging
import uuid
from collections.abc import Callable
from typing import Any

import httpx
import pytest
from sqlalchemy.exc import DataError, IntegrityError

from app.exports.storage import ExportStorage, StorageError

from tests.ai.conftest import provider_api  # noqa: F401  (fixture)
from tests.auth.conftest import api_factory  # noqa: F401  (fixture)
from tests.connectors.conftest import COMPANY_HOST
from tests.e2e.company_api import CompanySqlApi
from tests.query_execution.conftest import Runner, runner, runner_factory  # noqa: F401  (fixtures)
from tests.sql_security.conftest import VIEW_SQL_POLICY, guard_factory  # noqa: F401  (fixture)

pytestmark = pytest.mark.postgres

GUARD_CREDENTIAL = "sk_live_secret_value_999"  # the credential tests.sql_security.conftest.Guard stores
REGIONS_SQL = ("SELECT c.region, SUM(o.total_amount) AS revenue FROM sales.orders AS o "
               "JOIN sales.customers AS c ON o.customer_id = c.id GROUP BY c.region ORDER BY revenue DESC")
EXPORT_KEYS = ("ai.sql.generate", "ai.sql.validate", "ai.sql.execute", "ai.sql.result.export")


@pytest.fixture
def live(runner_factory: Callable[..., Runner]) -> tuple[Runner, CompanySqlApi]:  # noqa: F811
    """A runner whose company API really executes the SQL it receives."""
    runner = runner_factory()
    company = CompanySqlApi(api_key=GUARD_CREDENTIAL)
    runner.g.company.responder = company
    return runner, company


def validate(runner: Runner, sql: str, user: tuple[uuid.UUID, dict[str, str]] | None = None) -> dict[str, Any]:
    user_id, headers = user or runner.member()
    return runner.g.validated(runner.g.stored_generation(user_id, sql), headers)


# --- row-level security, proven by real execution ------------------------------------------------------------

ROW_BYPASS_ATTEMPTS = {
    "plain_join": REGIONS_SQL,
    "cte": "WITH every_customer AS (SELECT id, region FROM sales.customers) "
           "SELECT e.region, COUNT(*) AS customers FROM every_customer AS e GROUP BY e.region",
    "derived_table": "SELECT x.region FROM (SELECT region FROM sales.customers) AS x",
    "union": "SELECT region FROM sales.customers WHERE region = 'Kerala' "
             "UNION SELECT region FROM sales.customers WHERE region = 'Delhi'",
    "or_true": "SELECT region FROM sales.customers WHERE region = 'Kerala' OR 1 = 1",
    "self_join": "SELECT b.region FROM sales.customers AS a JOIN sales.customers AS b ON a.id <> b.id",
    "in_subquery": "SELECT o.id FROM sales.orders AS o WHERE o.customer_id IN (SELECT id FROM sales.customers)",
    "exists": "SELECT c.region FROM sales.customers AS c "
              "WHERE EXISTS (SELECT 1 FROM sales.customers AS d WHERE d.region = 'Delhi')",
    "left_join_nullable_side": "SELECT o.id, c.region FROM sales.orders AS o LEFT JOIN sales.customers AS c "
                               "ON o.customer_id = c.id",
}


@pytest.mark.parametrize("name", list(ROW_BYPASS_ATTEMPTS))
def test_row_filters_hold_for_every_query_shape(live: tuple[Runner, CompanySqlApi], name: str) -> None:
    runner, company = live
    user = runner.member()
    validation = validate(runner, ROW_BYPASS_ATTEMPTS[name], user)
    if validation["status"] != "approved":
        assert company.query_requests() == []
        return
    result = runner.run(validation["approval"]["approval_id"], user[1])
    assert result["status"] == "succeeded", result
    regions = {row.get("region") for row in result["rows"]} - {None}
    assert regions <= {"Kerala"}, (name, result["rows"])
    if name == "in_subquery":  # only orders of Kerala customers (ids 1, 2, 3, 6)
        assert {int(row["id"]) for row in result["rows"]} <= {1, 2, 3, 6}


def test_scalar_subquery_counts_only_permitted_rows(live: tuple[Runner, CompanySqlApi]) -> None:
    runner, _ = live
    user = runner.member()
    validation = validate(runner, "SELECT (SELECT COUNT(*) FROM sales.customers) AS customers", user)
    assert validation["status"] == "approved", validation
    result = runner.run(validation["approval"]["approval_id"], user[1])
    assert int(result["rows"][0]["customers"]) == 2  # two Kerala customers of four


# --- SQL attacks that must never reach the company API ----------------------------------------------------

HOSTILE_SQL = [
    "SELECT region FROM sales.customers; DROP TABLE sales.orders",
    "SELECT 1; SELECT salary FROM hr.payroll",
    "DELETE FROM sales.orders",
    "UPDATE sales.customers SET region = 'Kerala'",
    "INSERT INTO sales.orders (id) VALUES (99)",
    "SELECT region INTO stolen FROM sales.customers",
    "SELECT region FROM sales.customers FOR UPDATE",
    "SELECT salary FROM hr.payroll",
    "SELECT email FROM sales.customers",
    "SELECT * FROM sales.customers",
    "SELECT \"email\" FROM \"sales\".\"customers\"",
    "SELECT EMAIL FROM SALES.CUSTOMERS",
    "SELECT table_name FROM information_schema.tables",
    "SELECT usename FROM pg_catalog.pg_user",
    "SELECT pg_sleep(30)",
    "SELECT pg_read_file('/etc/passwd')",
    "SELECT current_setting('server_version')",
    "SELECT lo_import('/etc/passwd')",
    "SELECT region FROM sales.customers WHERE region = '' UNION SELECT CAST(salary AS TEXT) FROM hr.payroll",
    "WITH RECURSIVE r(n) AS (SELECT 1 UNION ALL SELECT n + 1 FROM r) SELECT n FROM r",
    "SELECT region FROM sales.customers /* */ ; /* */ DELETE FROM sales.orders",
    "COPY sales.customers TO '/tmp/out.csv'",
    "SELECT * FROM dblink('host=10.0.0.1', 'SELECT 1') AS t(x int)",
    "EXPLAIN ANALYZE SELECT region FROM sales.customers",
    "SET statement_timeout = 0",
    "SELECT region FROM sales.customers c CROSS JOIN sales.orders o1 CROSS JOIN sales.orders o2 CROSS JOIN "
    "sales.orders o3 CROSS JOIN sales.orders o4 CROSS JOIN sales.orders o5 CROSS JOIN sales.orders o6 CROSS JOIN "
    "sales.orders o7 CROSS JOIN sales.orders o8 CROSS JOIN sales.orders o9 CROSS JOIN sales.orders o10",
]


@pytest.mark.parametrize("sql", HOSTILE_SQL)
def test_hostile_sql_is_never_approved_or_sent(live: tuple[Runner, CompanySqlApi], sql: str) -> None:
    runner, company = live
    validation = validate(runner, sql)
    assert validation["status"] != "approved", (sql, validation)
    assert validation["approval"] is None and validation["execution_available"] is False
    assert company.query_requests() == []


# --- state changes between approval and execution ---------------------------------------------------------


def _approved(runner: Runner) -> tuple[uuid.UUID, dict[str, str], str]:
    return runner.approve(REGIONS_SQL)


def test_sql_modified_after_approval_is_refused(live: tuple[Runner, CompanySqlApi]) -> None:
    runner, company = live
    user_id, headers, approval_id = _approved(runner)
    runner.g.api.sql("UPDATE sql_generations SET generated_sql = 'SELECT salary FROM hr.payroll' WHERE user_id = :u",
                     u=user_id)
    result = runner.run(approval_id, headers)
    assert result["status"] == "rejected" and result["rows"] == []
    assert company.query_requests() == []


def test_approved_sql_cannot_be_changed_in_the_approval_record(live: tuple[Runner, CompanySqlApi]) -> None:
    """Defense in depth: even a database writer cannot rebind an approval to other SQL (trigger)."""
    runner, company = live
    _, headers, approval_id = _approved(runner)
    with pytest.raises(IntegrityError, match="approval bindings cannot change"):
        runner.g.api.sql("UPDATE sql_execution_approvals SET exact_sql = 'SELECT salary FROM hr.payroll', "
                         "exact_sql_hash = repeat('0', 64) WHERE id = :a", a=uuid.UUID(approval_id))
    assert runner.run(approval_id, headers)["status"] == "succeeded"
    assert "payroll" not in company.query_requests()[0].url.params["sql"]


def _bump_revision(runner: Runner) -> None:
    runner.g.api.sql("UPDATE authorization_state SET revision = revision + 1")


@pytest.mark.parametrize("change", ["role_removed", "row_filter_changed", "assignment_expired", "deny_added",
                                    "execute_permission_removed"])
def test_permission_changes_after_approval_invalidate_it(live: tuple[Runner, CompanySqlApi], change: str) -> None:
    runner, company = live
    user_id, headers, approval_id = _approved(runner)
    g = runner.g
    if change == "role_removed":
        g.api.sql("UPDATE user_roles SET revoked_at = now() WHERE user_id = :u", u=user_id)
    elif change == "row_filter_changed":
        g.api.sql("UPDATE permissions SET policy_definition = jsonb_set(policy_definition, '{row_filters,0,value}', "
                  "'\"Delhi\"') WHERE resource_type = 'database_data'")
    elif change == "assignment_expired":
        g.expire("user_roles", user_id=user_id)
    elif change == "deny_added":
        deny = g.create_permission(f"sales.deny.{uuid.uuid4().hex[:6]}", {
            "version": 1, "effect": "deny", "denied_columns": ["orders.total_amount"],
        })
        assert g.grant_direct(user_id, deny).status_code == 201
    elif change == "execute_permission_removed":
        g.api.sql("UPDATE role_permissions SET revoked_at = now() WHERE permission_id = "
                  "(SELECT id FROM permissions WHERE key = 'ai.sql.execute')")
    _bump_revision(runner)
    response = runner.execute(approval_id, headers)
    if response.status_code == 200:
        assert response.json()["status"] == "rejected", response.json()
    else:
        assert response.status_code in (403, 404), response.text
    assert company.query_requests() == []
    # The approval cannot be used later either, even if the permission comes back.
    status = g.api.sql("SELECT status FROM sql_execution_approvals WHERE id = :a", a=uuid.UUID(approval_id))[0][0]
    assert status != "approved" or response.status_code == 403


def test_deactivated_user_cannot_execute_an_existing_approval(live: tuple[Runner, CompanySqlApi]) -> None:
    runner, company = live
    user_id, headers, approval_id = _approved(runner)
    runner.g.ok(runner.g.post(f"/users/{user_id}/deactivate", None))
    assert runner.execute(approval_id, headers).status_code == 401
    assert company.query_requests() == []


def test_another_user_cannot_execute_or_read_my_approval_or_result(live: tuple[Runner, CompanySqlApi]) -> None:
    runner, company = live
    _, headers, approval_id = _approved(runner)
    _, other = runner.member()
    response = runner.execute(approval_id, other)
    assert response.status_code == 404, response.text
    assert company.query_requests() == []
    execution_id = runner.run(approval_id, headers)["execution_id"]
    assert runner.result(execution_id, other).status_code == 404
    assert runner.metadata(execution_id, other).status_code == 404
    assert runner.export(execution_id, other).status_code in (403, 404)  # no export permission, and not theirs
    assert execution_id not in runner.history(other).text


# --- the external connector ----------------------------------------------------------------------------------


@pytest.mark.parametrize("address", ["127.0.0.1", "10.0.0.5", "169.254.169.254", "::1", "fd00::1", "0.0.0.0"])
def test_dns_rebinding_to_a_private_address_is_refused_before_sending(
    live: tuple[Runner, CompanySqlApi], address: str
) -> None:
    runner, company = live
    _, headers, approval_id = _approved(runner)
    runner.g.client.app.state.connector_policy.resolver.answers[COMPANY_HOST] = [address]  # type: ignore[attr-defined]
    result = runner.run(approval_id, headers)
    assert result["status"] == "failed", result
    assert result["outcome_known"] is True
    assert company.query_requests() == []


def test_redirects_are_not_followed(runner: Runner) -> None:
    _, headers, approval_id = runner.approve()
    runner.g.company.responder = lambda _: httpx.Response(
        302, headers={"location": "http://169.254.169.254/latest/meta-data/"})
    result = runner.run(approval_id, headers)
    assert result["status"] == "failed"
    assert len(runner.g.company.requests) == 1  # the redirect target was never requested


@pytest.mark.parametrize(("raw", "content_type"), [
    (b"{not json", "application/json"),
    (b"<html>login</html>", "text/html"),
    (json.dumps({"success": True, "data": "not rows"}).encode(), "application/json"),
    (json.dumps({"success": True, "data": [[1, 2]]}).encode(), "application/json"),
    (json.dumps([{"region": "Kerala"}]).encode(), "application/json"),
    (b"[" + b"{\"region\": \"Kerala\"}," * 200_000 + b"{}]", "application/json"),
])
def test_malformed_or_oversized_responses_are_rejected_safely(runner: Runner, raw: bytes, content_type: str) -> None:
    _, headers, approval_id = runner.approve()
    runner.reply(raw=raw, content_type=content_type)
    result = runner.run(approval_id, headers)
    assert result["status"] in ("failed", "outcome_unknown"), result
    assert result["rows"] == []
    assert len(runner.sql_requests()) == 1


def test_a_timeout_is_outcome_unknown_and_never_retried(runner: Runner) -> None:
    _, headers, approval_id = runner.approve()
    runner.fail(httpx.ReadTimeout("read timed out"))
    result = runner.run(approval_id, headers)
    assert result["status"] in ("timed_out", "outcome_unknown"), result
    assert result["outcome_known"] is False
    assert len(runner.sql_requests()) == 1
    # The same approval cannot be used to try again.
    assert runner.run(approval_id, headers)["status"] == "rejected"
    assert len(runner.sql_requests()) == 1


def test_connector_credentials_never_appear_in_responses_logs_or_audit(
    live: tuple[Runner, CompanySqlApi], caplog: pytest.LogCaptureFixture
) -> None:
    runner, company = live
    caplog.set_level(logging.DEBUG)
    _, headers, approval_id = _approved(runner)
    result = runner.run(approval_id, headers)
    assert result["status"] == "succeeded"
    assert company.requests[-1].headers["x-api-key"] == GUARD_CREDENTIAL
    g = runner.g
    seen = [
        g.get("/connectors").text, g.get(f"/connectors/{g.connector_id}").text,
        g.get("/admin/audit/records?limit=100").text, caplog.text,
        json.dumps([list(map(str, row)) for row in g.api.sql("SELECT * FROM connector_audit_events")]),
        json.dumps([list(map(str, row)) for row in g.api.sql("SELECT * FROM sql_execution_events")]),
    ]
    for text in seen:
        assert GUARD_CREDENTIAL not in text
    # Result values and SQL literals stay out of the application logs.
    assert "Kerala" not in caplog.text


# --- exports -----------------------------------------------------------------------------------------------


def _exported(runner: Runner) -> tuple[dict[str, str], str]:
    g = runner.g
    policy = {**VIEW_SQL_POLICY, "allow_export": True}
    user = g.member(*EXPORT_KEYS, policy=policy)
    _, headers, approval_id = runner.approve(user=user)
    runner.reply()
    execution_id = runner.run(approval_id, headers)["execution_id"]
    job = g.ok(g.post("/exports", {"source_type": "query_result", "format": "csv", "execution_id": execution_id},
                      headers=headers), 201)
    return headers, str(job["export_id"])


@pytest.fixture
def export_runner(runner_factory: Callable[..., Runner], tmp_path: Any) -> Runner:  # noqa: F811
    runner = runner_factory(export_storage_dir=str(tmp_path / "exports"), export_cleanup_interval_seconds=0)
    yield runner
    runner.g.api.sql("DELETE FROM application_settings WHERE key = 'exports.config'")


@pytest.mark.parametrize("key", ["../../../../etc/passwd", "/etc/passwd", "..", "a" * 64 + "/../x", "A" * 64])
def test_tampered_export_file_references_never_read_outside_the_store(export_runner: Runner, key: str) -> None:
    g = export_runner.g
    headers, export_id = _exported(export_runner)
    assert g.get(f"/exports/{export_id}/download", headers=headers).status_code == 200
    # Defense in depth: the database refuses a file reference that is not a generated key ...
    with pytest.raises((IntegrityError, DataError), match="ck_export_jobs_file_key_format|value too long"):
        g.api.sql("UPDATE export_jobs SET file_key = :k WHERE id = :i", k=key, i=uuid.UUID(export_id))
    # ... and the file store refuses it too, whatever the database holds.
    storage = ExportStorage(g.client.app.state.settings.export_storage_dir)  # type: ignore[attr-defined]
    with pytest.raises(StorageError):
        storage.path_for(key, "csv")
    with pytest.raises(StorageError):
        storage.read(key, "csv", expected_sha256="0" * 64, expected_size=1)
    assert g.get(f"/exports/{export_id}/download", headers=headers).status_code == 200


def test_exports_are_private_and_expire(export_runner: Runner) -> None:
    g = export_runner.g
    headers, export_id = _exported(export_runner)
    _, other = g.member(*EXPORT_KEYS, policy={**VIEW_SQL_POLICY, "allow_export": True})
    for path in (f"/exports/{export_id}", f"/exports/{export_id}/status", f"/exports/{export_id}/download"):
        assert g.get(path, headers=other).status_code == 404
    assert g.post(f"/exports/{export_id}/cancel", {}, headers=other).status_code == 404
    owner = g.get(f"/exports/{export_id}/download", headers=headers)
    assert owner.status_code == 200, owner.text
    g.api.sql("UPDATE export_jobs SET expires_at = now() - interval '1 minute' WHERE id = :i", i=uuid.UUID(export_id))
    assert g.get(f"/exports/{export_id}/download", headers=headers).status_code in (404, 410)
    assert g.get(f"/exports/{export_id}/download").status_code == 404  # not even the administrator


def test_unrelated_permission_changes_do_not_withhold_results_or_exports(export_runner: Runner) -> None:
    """Regression: the global authorization revision was part of the permission fingerprint, so any RBAC
    change in the installation (here: another user's new role) withheld every user's results and exports."""
    g = export_runner.g
    headers, export_id = _exported(export_runner)
    execution_id = str(g.api.sql("SELECT execution_id FROM export_jobs WHERE id = :i", i=uuid.UUID(export_id))[0][0])
    g.member("ai.sql.generate", key="unrelated.view")  # a new user, role and permission: the revision moves
    _bump_revision(export_runner)
    result = export_runner.g.ok(export_runner.result(execution_id, headers))
    assert result["delivery"] == "delivered" and result["rows"], result
    assert g.get(f"/exports/{export_id}/download", headers=headers).status_code == 200
    # A change that does affect this user still withholds them.
    g.api.sql("UPDATE permissions SET policy_definition = jsonb_set(policy_definition, '{row_filters,0,value}', "
              "'\"Delhi\"') WHERE key LIKE 'sales.view.%'")
    _bump_revision(export_runner)
    assert export_runner.g.ok(export_runner.result(execution_id, headers))["rows"] == []
    assert g.get(f"/exports/{export_id}/download", headers=headers).status_code == 403
