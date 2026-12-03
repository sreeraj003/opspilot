"""End-to-end: the complete business-question workflow through the public HTTP API (Module 19).

One test walks the whole product as a real installation would be used:

1. the administrator signs in and configures the installation;
2. creates a user, a role and a dynamic data permission (row filter, hidden column);
3. registers the external schema and its relationships;
4. configures, tests and activates the external GET SQL API connector;
5. configures and tests the AI provider (key stored encrypted through the API);
6. the user asks a business question;
7. the AI extracts the intent from the registered schema;
8. the AI generates SQL (without the user's row filter: the guard must add it);
9. the SQL guard validates and approves it with the user's current permissions;
10. the approved SQL runs once through the GET API (``CompanySqlApi`` really executes it);
11. the result is validated and normalised (only the user's rows come back);
12. the AI writes a factual answer, checked against the result;
13. visualizations are generated for the result;
14. the user exports the result and downloads it;
15. audit records and usage metrics show what happened.

Only the AI provider and the company API are simulated (``httpx.MockTransport``);
everything else is the real application on PostgreSQL. No direct database
access to the company data is needed or possible.
"""

import csv
import io
import json
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi import FastAPI

from tests.ai.conftest import MODEL, FakeProvider, completion, provider_api  # noqa: F401  (fixture)
from tests.auth.conftest import Api, api_factory  # noqa: F401  (fixture)
from tests.connectors.conftest import COMPANY_HOST, ENCRYPTION_KEY, FakeDns
from tests.e2e.company_api import CompanySqlApi
from tests.rbac.conftest import Rbac
from tests.understanding.conftest import SCHEMA_DOCUMENT, metric
from tests.understanding.helpers import interpretation

pytestmark = pytest.mark.postgres

COMPANY_KEY = "company-api-key-for-opspilot-123456"
AI_KEY = "nvapi-administrator-entered-key-0987654321"
QUESTION = "Which regions have the highest revenue?"
# What a well-behaved model writes: it does not know about the user's row filter.
MODEL_SQL = ("SELECT c.region, SUM(o.total_amount) AS revenue FROM sales.orders AS o "
             "JOIN sales.customers AS c ON o.customer_id = c.id GROUP BY c.region ORDER BY revenue DESC LIMIT 5")
ANALYST_POLICY: dict[str, Any] = {
    "allowed_tables": ["orders", "customers", "products"],
    "allowed_columns": ["orders.*", "customers.id", "customers.name", "customers.region", "products.*"],
    "allowed_operations": ["aggregate", "read"],
    "row_filters": [{"column": "customers.region", "operator": "equals", "value": "Kerala"}],
    "allow_export": True,
    "allow_sql_view": True,
}
# What an analyst role needs, in the permissions an administrator sees.
ANALYST_KEYS = ("chat", "sql.view", "results.export")


class Installation(Rbac):
    def __init__(self, api: Api, provider: FakeProvider, company: CompanySqlApi, storage: Path) -> None:
        super().__init__(api)
        self.provider = provider
        self.company = company
        self.storage = storage

    def model_replies(self, *contents: dict[str, Any] | str) -> None:
        self.provider.queue.clear()
        for content in contents:
            self.provider.reply(200, completion(content if isinstance(content, str) else json.dumps(content)))


@pytest.fixture
def installation(api_factory: Callable[..., Api], provider_api: FakeProvider, tmp_path: Path) -> Installation:  # noqa: F811
    company = CompanySqlApi(api_key=COMPANY_KEY)

    def prepare(app: FastAPI) -> None:
        app.state.ai_transport = httpx.MockTransport(provider_api)
        app.state.connector_transport = httpx.MockTransport(company)
        app.state.connector_policy.resolver = FakeDns()

    storage = tmp_path / "exports"

    def start() -> Api:
        return api_factory(
            prepare=prepare, connector_encryption_key=ENCRYPTION_KEY, connector_allowed_hosts=[COMPANY_HOST],
            nvidia_api_key=None, nvidia_model=MODEL, ai_max_retries=0, ai_retry_max_wait_seconds=0,
            export_storage_dir=str(storage), export_cleanup_interval_seconds=0,
        )

    api = start()
    inst = Installation(api, provider_api, company, storage)
    inst.restart = start  # type: ignore[attr-defined]
    yield inst
    api.sql("DELETE FROM application_settings WHERE key LIKE 'installation.%' OR key LIKE 'business.%' "
            "OR key = 'exports.config'")
    api.sql("DELETE FROM installation_secrets")


def wait_for_export(inst: Installation, export_id: str, headers: dict[str, str]) -> dict[str, Any]:
    end = time.monotonic() + 30
    while time.monotonic() < end:
        body = inst.ok(inst.get(f"/exports/{export_id}/status", headers))
        if body["status"] not in ("pending", "running"):
            return body
        time.sleep(0.05)
    raise AssertionError("export did not finish")


def test_complete_business_question_workflow(installation: Installation) -> None:
    inst = installation

    # 1. The administrator (signed in by the harness through POST /auth/login) configures the installation.
    me = inst.ok(inst.get("/auth/me"))
    assert me["email"] == "admin@example.com"
    inst.ok(inst.put("/admin/settings/general", {"values": {"installation_name": "Acme OpsPilot",
                                                             "timezone": "Asia/Kolkata", "currency": "INR"}}))
    assert inst.ok(inst.get("/installation/profile"))["installation_name"] == "Acme OpsPilot"

    # 2. Users, roles and dynamic permissions, all through the API.
    user = inst.ok(inst.post("/users", {"email": "analyst@example.com", "full_name": "Asha Analyst",
                                        "password": "analyst password 2026!"}), 201)
    data_permission = inst.create_permission("sales.kerala.view", ANALYST_POLICY)
    role_id = inst.role_with("regional_analyst", data_permission,
                             *(inst.system_permission_id(key) for key in ANALYST_KEYS))
    inst.assign_role(user["id"], role_id)

    # 3. The external schema and its relationships.
    schema = inst.ok(inst.post("/schemas", {"name": "Sales DB", "database_type": "postgresql"}), 201)
    inst.ok(inst.post(f"/schemas/{schema['id']}/import", {"strategy": "create_only", "dry_run": False,
                                                          "document": SCHEMA_DOCUMENT}))
    relationships = inst.ok(inst.get(f"/schemas/{schema['id']}/relationships"))
    assert len(relationships["items"] if isinstance(relationships, dict) else relationships) == 2

    # 4. The GET SQL API connector: created, tested against the company API, activated.
    connector = inst.ok(inst.post("/connectors", {
        "name": "Company SQL API", "schema_source_id": schema["id"], "base_url": f"https://{COMPANY_HOST}",
        "endpoint_path": "/api/sql/execute", "authentication_type": "api_key", "credential": COMPANY_KEY,
    }), 201)
    assert COMPANY_KEY not in json.dumps(connector)
    test = inst.ok(inst.post(f"/connectors/{connector['id']}/test", None))
    assert test["status"] == "passed", test
    inst.ok(inst.patch(f"/connectors/{connector['id']}/status", {"is_active": True}))

    # 5. The AI provider: the key is entered through the API (none in the environment) and tested.
    assert inst.put("/admin/settings/ai/credentials/nvidia", {"api_key": AI_KEY}).status_code == 204
    inst.model_replies("OK")
    tested = inst.ok(inst.post("/admin/settings/ai/test", None))
    assert tested["status"] == "passed", tested
    assert inst.provider.last.headers["authorization"] == f"Bearer {AI_KEY}"

    # 6-8. The analyst signs in, asks a question; the model interprets it and writes SQL.
    analyst = inst.api.bearer(inst.api.token_for("analyst@example.com", "analyst password 2026!"))
    inst.api.clear_cookies()
    inst.model_replies(interpretation(
        intent_type="ranking", normalized_question=QUESTION,
        metrics=[metric("revenue", table="sales.orders", column="total_amount", aggregation="sum")],
        dimensions=[{"concept": "region", "business_term": None, "table": "sales.customers", "column": "region",
                     "time_granularity": None}],
        sorting=[{"target": "revenue", "direction": "desc"}], limit=5,
    ))
    understood = inst.ok(inst.post("/ai/understand", {"question": QUESTION, "schema_source_id": schema["id"]}, analyst))
    assert understood["status"] == "understood", understood
    understanding_prompt = inst.provider.last_json()["messages"]
    assert "sales.orders" in json.dumps(understanding_prompt)
    assert "hr.payroll" not in json.dumps(understanding_prompt)  # unauthorized tables never reach the model
    assert "email" not in json.dumps(understanding_prompt)  # nor unauthorized columns

    inst.model_replies({
        "status": "generated", "sql": MODEL_SQL, "referenced_tables": ["sales.orders", "sales.customers"],
        "referenced_columns": ["sales.orders.total_amount", "sales.customers.region"],
        "joins_used": [{"from": "sales.orders.customer_id", "to": "sales.customers.id"}],
        "assumptions": ["Revenue is the sum of order totals."],
        "explanation": "Sums order totals per region.", "clarification_question": None,
    })
    generation = inst.ok(inst.post("/ai/sql/generate", {"intent_id": understood["intent_id"],
                                                         "schema_source_id": schema["id"]}, analyst))
    assert generation["status"] == "generated", generation

    # 9. The guard validates with the current permissions and adds the row filter the model left out.
    validation = inst.ok(inst.post(f"/ai/sql/generations/{generation['generation_id']}/validate", None, analyst))
    assert validation["status"] == "approved", validation
    approval_id = validation["approval"]["approval_id"]
    assert "Kerala" in validation["approved_sql"]

    # 10-11. Executed once through the GET API; only the analyst's rows come back, normalised.
    result = inst.ok(inst.post(f"/ai/sql/approvals/{approval_id}/execute", None, analyst))
    assert result["status"] == "succeeded", result
    assert len(inst.company.query_requests()) == 1
    sent = inst.company.query_requests()[0]
    assert sent.method == "GET" and sent.headers["x-api-key"] == COMPANY_KEY
    assert "Kerala" in sent.url.params["sql"]
    assert [row["region"] for row in result["rows"]] == ["Kerala"]
    assert result["rows"][0]["revenue"] in ("4800.75", 4800.75)  # every Kerala order (the policy has no status filter)
    execution_id = result["execution_id"]
    # Approval replay: the same approval can never run again.
    replay = inst.ok(inst.post(f"/ai/sql/approvals/{approval_id}/execute", None, analyst))
    assert replay["status"] == "rejected" and replay["rows"] == [], replay
    assert len(inst.company.query_requests()) == 1

    # 12. A factual answer, validated against the result.
    inst.model_replies({
        "status": "answered", "direct_answer": "Kerala has the highest revenue at 4,800.75.",
        "summary": "One region was returned for your data access.", "caveats": [],
        "key_findings": [{"title": "Kerala", "explanation": "Kerala revenue is 4,800.75.", "finding_type": "ranking",
                          "statement_type": "observed", "fact_ids": [], "supporting_column": "revenue",
                          "metric": "revenue", "row_refs": [0]}],
    })
    answer = inst.ok(inst.post("/ai/answers/generate", {"execution_id": execution_id}, analyst))
    assert answer["delivery"] == "delivered", answer
    assert answer["answer"]["validation"], answer
    assert "4,800.75" in answer["answer"]["direct_answer"], answer

    # 13. Visualizations for the result (the same chart recommendation a conversation reply references).
    visuals = inst.ok(inst.post("/ai/visualizations/generate", {"execution_id": execution_id}, analyst))
    assert visuals["execution_id"] == execution_id

    # 14. Export and download; another user cannot download it.
    job = inst.ok(inst.post("/exports", {"source_type": "query_result", "format": "csv", "execution_id": execution_id},
                            analyst), 201)
    assert wait_for_export(inst, job["export_id"], analyst)["status"] == "completed"
    download = inst.get(f"/exports/{job['export_id']}/download", analyst)
    assert download.status_code == 200
    rows = list(csv.reader(io.StringIO(download.content.decode("utf-8-sig"))))
    assert any("Kerala" in row for row in rows) and not any("Delhi" in row for row in rows)
    _, other = inst.user("intruder")
    assert inst.get(f"/exports/{job['export_id']}/download", other).status_code == 404

    # 15. The audit log and usage metrics reflect what happened.
    audit = inst.ok(inst.get("/admin/audit/records?limit=100"))
    actions = {(record["source"], record["action"]) for record in audit["items"]}
    expected = {
        ("authentication", "login_succeeded"), ("administration", "settings_updated"), ("administration", "secret_set"),
        ("authentication", "account_created"), ("access", "permission_created"), ("access", "role_created"),
        ("access", "user_role_assigned"), ("schema", "schema_imported"), ("connector", "created"),
        ("connector", "tested"), ("connector", "activated"), ("authentication", "ai_provider_tested"),
        ("question_understanding", "question_understood"), ("sql_generation", "sql_generated"),
        ("sql_security", "approval_created"), ("sql_security", "execution_authorized"),
        ("sql_security", "execution_rejected"), ("connector", "executed"), ("query_execution", "execution_succeeded"),
        ("answers", "answer_generated"), ("visualizations", "visualizations_generated"),
        ("exports", "export_generated"), ("exports", "export_downloaded"), ("exports", "download_denied"),
    }
    assert expected <= actions, sorted(expected - actions)
    serialized = json.dumps(audit)
    for secret in (COMPANY_KEY, AI_KEY, "analyst password 2026!"):
        assert secret not in serialized
    usage = inst.ok(inst.get("/admin/usage/summary"))
    assert usage["queries"]["executions"] == 2 and usage["queries"]["succeeded"] == 1, usage["queries"]
    assert usage["queries"]["rejected"] == 1, usage["queries"]  # the replayed approval
    assert usage["queries"]["rows_returned"] == 1, usage["queries"]
    assert usage["ai"]["requests"] >= 4, usage["ai"]
    assert usage["exports"]["requested"] == 1 and usage["exports"]["downloads"] == 1, usage["exports"]
    assert usage["connectors"]["active"] == 1, usage["connectors"]

    # Restart: a new application process on the same database and export store keeps everything,
    # and the analyst's existing access token still works (same signing key, session still live).
    restarted = inst.restart()  # type: ignore[attr-defined]
    again = restarted.client.get(f"/api/v1/ai/sql/executions/{execution_id}", headers=analyst)
    assert again.status_code == 200 and again.json()["delivery"] == "delivered", again.text
    assert [row["region"] for row in again.json()["rows"]] == ["Kerala"]
    stored_answer = restarted.client.get(f"/api/v1/ai/answers/{answer['answer_id']}", headers=analyst)
    assert stored_answer.status_code == 200 and stored_answer.json()["delivery"] == "delivered"
    assert restarted.client.get(f"/api/v1/exports/{job['export_id']}/download", headers=analyst).status_code == 200
    profile = restarted.client.get("/api/v1/installation/profile", headers=analyst)
    assert profile.json()["installation_name"] == "Acme OpsPilot"
    # The AI key entered through the API is still usable after the restart (decrypted from the database).
    inst.model_replies("OK")
    assert restarted.client.post("/api/v1/admin/settings/ai/test", headers=inst.admin).json()["status"] == "passed"


def test_a_user_with_only_chat_asks_a_question_and_gets_an_answer(installation: Installation) -> None:
    """Permissions are a fixed set: Chat alone reaches the connected data, no data permission is set up."""
    inst = installation
    user = inst.ok(inst.post("/users", {"email": "chatter@example.com", "full_name": "Chat Only",
                                        "password": "chat only password 2026!"}), 201)
    inst.assign_role(user["id"], inst.role_with("chat_only", inst.system_permission_id("chat")))
    schema = inst.ok(inst.post("/schemas", {"name": "Sales DB", "database_type": "postgresql"}), 201)
    document = json.loads(json.dumps(SCHEMA_DOCUMENT))
    customers = next(t for t in document["tables"] if t["table_name"] == "customers")
    next(c for c in customers["columns"] if c["column_name"] == "email")["is_sensitive"] = True
    inst.ok(inst.post(f"/schemas/{schema['id']}/import", {"strategy": "create_only", "dry_run": False, "document": document}))
    connector = inst.ok(inst.post("/connectors", {
        "name": "Company SQL API", "schema_source_id": schema["id"], "base_url": f"https://{COMPANY_HOST}",
        "endpoint_path": "/api/sql/execute", "authentication_type": "api_key", "credential": COMPANY_KEY,
    }), 201)
    inst.ok(inst.patch(f"/connectors/{connector['id']}/status", {"is_active": True}))
    assert inst.put("/admin/settings/ai/credentials/nvidia", {"api_key": AI_KEY}).status_code == 204

    chatter = inst.api.bearer(inst.api.token_for("chatter@example.com", "chat only password 2026!"))
    inst.api.clear_cookies()
    inst.model_replies(interpretation(
        intent_type="ranking", normalized_question=QUESTION,
        metrics=[metric("revenue", table="sales.orders", column="total_amount", aggregation="sum")],
        dimensions=[{"concept": "region", "business_term": None, "table": "sales.customers", "column": "region",
                     "time_granularity": None}],
        sorting=[{"target": "revenue", "direction": "desc"}], limit=5,
    ))
    understood = inst.ok(inst.post("/ai/understand", {"question": QUESTION, "schema_source_id": schema["id"]}, chatter))
    assert understood["status"] == "understood", understood
    assert "email" not in json.dumps(inst.provider.last_json()["messages"])  # sensitive columns never reach the model

    inst.model_replies({
        "status": "generated", "sql": MODEL_SQL, "referenced_tables": ["sales.orders", "sales.customers"],
        "referenced_columns": ["sales.orders.total_amount", "sales.customers.region"],
        "joins_used": [{"from": "sales.orders.customer_id", "to": "sales.customers.id"}],
        "assumptions": [], "explanation": "Sums order totals per region.", "clarification_question": None,
    })
    generation = inst.ok(inst.post("/ai/sql/generate", {"intent_id": understood["intent_id"],
                                                         "schema_source_id": schema["id"]}, chatter))
    assert generation["status"] == "generated", generation
    validation = inst.ok(inst.post(f"/ai/sql/generations/{generation['generation_id']}/validate", None, chatter))
    assert validation["status"] == "approved", validation
    assert validation["approved_sql"] is None  # seeing SQL needs View SQL

    result = inst.ok(inst.post(f"/ai/sql/approvals/{validation['approval']['approval_id']}/execute", None, chatter))
    assert result["status"] == "succeeded", result
    assert len({row["region"] for row in result["rows"]}) > 1  # every region: Chat has no row filter

    top = result["rows"][0]
    inst.model_replies({
        "status": "answered", "direct_answer": f"{top['region']} has the highest revenue.",
        "summary": "Revenue by region.", "caveats": [],
        "key_findings": [{"title": str(top["region"]), "explanation": f"{top['region']} leads on revenue.",
                          "finding_type": "ranking", "statement_type": "observed", "fact_ids": [],
                          "supporting_column": "revenue", "metric": "revenue", "row_refs": [0]}],
    })
    answer = inst.ok(inst.post("/ai/answers/generate", {"execution_id": result["execution_id"]}, chatter))
    assert answer["delivery"] == "delivered", answer
    assert str(top["region"]) in answer["answer"]["direct_answer"]

    # Export needs Export results.
    refused = inst.post("/exports", {"source_type": "query_result", "format": "csv", "execution_id": result["execution_id"]},
                        chatter)
    assert refused.status_code in (403, 422), refused.text
