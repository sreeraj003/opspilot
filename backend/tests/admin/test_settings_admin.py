"""Module 17: installation settings API (persistence, validation, limits, secrets, access)."""

import json
from typing import Any

import pytest

from tests.admin.conftest import Admin
from tests.ai.conftest import API_KEY, MODEL, completion

pytestmark = pytest.mark.postgres

NEW_KEY = "sk-admin-entered-secret-key-42"


def _values(section: dict[str, Any]) -> dict[str, Any]:
    return {f["key"]: f["value"] for f in section["fields"]}


# --- reading ---------------------------------------------------------------------------------------------------


def test_admin_reads_every_section_without_secrets(admin: Admin) -> None:
    response = admin.get("/admin/settings")
    body = admin.ok(response)

    assert [s["name"] for s in body["sections"]] == ["general", "ai", "query_limits", "retention", "security"]
    assert body["can_manage"] is True
    assert body["encryption_configured"] is True
    assert API_KEY not in response.text
    nvidia = next(c for c in body["credentials"] if c["provider"] == "nvidia")
    assert nvidia == {**nvidia, "source": "environment", "database_key_configured": False,
                      "environment_key_configured": True}
    assert response.headers["cache-control"] == "no-store"
    # Module 14: conversation retention is now a real setting (nothing is reported as unavailable).
    assert body["unavailable"] == []
    retention = _values(next(s for s in body["sections"] if s["name"] == "retention"))
    assert "conversation_retention_days" in retention and retention["conversation_retention_days"] is None
    limits = _values(next(s for s in body["sections"] if s["name"] == "query_limits"))
    assert limits["exec_max_rows"] == 1000  # the environment default


def test_settings_access_is_denied_by_default(admin: Admin) -> None:
    _, nobody = admin.member()
    _, reader = admin.member("settings:read")

    assert admin.client.get("/api/v1/admin/settings").status_code == 401
    assert admin.get("/admin/settings", nobody).status_code == 403
    assert admin.get("/admin/settings/ai", nobody).status_code == 403
    assert admin.put("/admin/settings/query_limits", {"values": {"exec_max_rows": 10}}, nobody).status_code == 403

    assert admin.get("/admin/settings", reader).status_code == 200
    assert admin.ok(admin.get("/admin/settings", reader))["can_manage"] is False
    assert admin.put("/admin/settings/query_limits", {"values": {"exec_max_rows": 10}}, reader).status_code == 403
    assert admin.post("/admin/settings/query_limits/validate", {"values": {}}, reader).status_code == 403
    assert admin.put("/admin/settings/ai/credentials/nvidia", {"api_key": NEW_KEY}, reader).status_code == 403
    assert admin.post("/admin/settings/ai/test", None, reader).status_code == 403
    assert admin.sql("SELECT count(*) FROM application_settings WHERE key LIKE 'installation.%'")[0][0] == 0


def test_permission_denials_are_audited_once_per_minute(admin: Admin) -> None:
    user_id, nobody = admin.member()
    for _ in range(3):
        assert admin.get("/admin/settings", nobody).status_code == 403
    assert admin.get("/admin/audit/records", nobody).status_code == 403

    denials = admin.admin_events("permission_denied")
    assert [(d.actor_user_id, d.resource_id, d.outcome) for d in denials] == [
        (user_id, "settings:read", "denied"), (user_id, "audit.read", "denied")]
    assert denials[0].details == {"method": "GET", "path": "/api/v1/admin/settings"}


def test_denials_are_not_recorded_when_turned_off(admin: Admin) -> None:
    admin.ok(admin.put("/admin/settings/security", {"values": {"record_permission_denials": False}}))
    _, nobody = admin.member()
    assert admin.get("/admin/settings", nobody).status_code == 403
    assert admin.admin_events("permission_denied") == []


# --- limits can only be tightened -------------------------------------------------------------------------------


def test_lowering_a_limit_is_saved_applied_and_audited(admin: Admin) -> None:
    section = admin.ok(admin.put("/admin/settings/query_limits", {"values": {"exec_max_rows": 250}}))

    field = next(f for f in section["fields"] if f["key"] == "exec_max_rows")
    assert field | {"value": 250, "environment_value": 1000, "overridden": True, "source": "override",
                    "maximum": 1000, "env_ceiling": True} == field
    stored = admin.sql("SELECT value FROM application_settings WHERE key = 'installation.query_limits'")
    assert stored[0][0] == {"exec_max_rows": 250}
    assert admin.effective_settings().ai_sql_exec_max_rows == 250

    event = admin.admin_events("settings_updated")[-1]
    assert event.resource_id == "query_limits" and event.outcome == "success"
    assert event.details["changes"] == [{"field": "exec_max_rows", "old": 1000, "new": 250}]


def test_a_limit_cannot_be_raised_above_the_environment(admin: Admin) -> None:
    response = admin.put("/admin/settings/query_limits", {"values": {"exec_max_rows": 5000, "guard_max_joins": 2}})

    assert response.status_code == 422
    problems = response.json()["error"]["details"]
    assert problems == [{"field": "exec_max_rows", "message": problems[0]["message"]}]
    assert "at most 1000" in problems[0]["message"] and "environment" in problems[0]["message"]
    # Nothing was saved, not even the valid part.
    assert admin.sql("SELECT count(*) FROM application_settings WHERE key = 'installation.query_limits'")[0][0] == 0
    assert admin.effective_settings().ai_sql_guard_max_joins == 6


@pytest.mark.parametrize("values", [
    {"exec_max_rows": 0}, {"exec_max_rows": "100"}, {"exec_max_rows": 1.5}, {"exec_max_rows": True},
    {"unknown_limit": 3}, {"temperature": 0.5},
])
def test_invalid_values_are_rejected(admin: Admin, values: dict[str, Any]) -> None:
    assert admin.put("/admin/settings/query_limits", {"values": values}).status_code == 422


def test_validate_reports_changes_without_saving(admin: Admin) -> None:
    result = admin.ok(admin.post("/admin/settings/query_limits/validate",
                                 {"values": {"exec_max_rows": 100, "guard_max_tables": 99}}))

    assert result["valid"] is False
    assert [p["field"] for p in result["problems"]] == ["guard_max_tables"]
    assert result["changes"] == [{"field": "exec_max_rows", "old": 1000, "new": 100}]
    assert admin.sql("SELECT count(*) FROM application_settings WHERE key = 'installation.query_limits'")[0][0] == 0


def test_null_restores_the_environment_value(admin: Admin) -> None:
    admin.ok(admin.put("/admin/settings/query_limits", {"values": {"exec_max_rows": 10, "guard_max_joins": 1}}))
    admin.ok(admin.put("/admin/settings/query_limits", {"values": {"exec_max_rows": None}}))

    assert admin.field("query_limits", "exec_max_rows") | {"value": 1000, "source": "environment"} == \
        admin.field("query_limits", "exec_max_rows")
    assert admin.sql("SELECT value FROM application_settings WHERE key = 'installation.query_limits'")[0][0] == \
        {"guard_max_joins": 1}


def test_a_stored_value_above_a_lowered_environment_limit_is_ignored(admin_factory: Any) -> None:
    admin = admin_factory(ai_sql_exec_max_rows=50)
    admin.sql("INSERT INTO application_settings (id, key, value) VALUES (gen_random_uuid(), "
              "'installation.query_limits', CAST(:v AS jsonb))", v=json.dumps({"exec_max_rows": 400}))

    field = admin.field("query_limits", "exec_max_rows")
    assert field["value"] == 50 and field["ignored_override"] is True and field["overridden"] is False
    assert admin.effective_settings().ai_sql_exec_max_rows == 50


def test_installation_settings_cannot_be_written_through_the_generic_settings_api(admin: Admin) -> None:
    response = admin.put("/settings/installation.query_limits", {"value": {"exec_max_rows": 99999}})
    assert response.status_code == 422
    assert admin.delete("/settings/installation.query_limits").status_code == 422


def test_generic_setting_changes_are_audited_by_key_only(admin: Admin) -> None:
    admin.ok(admin.put("/settings/ui.theme", {"value": "dark"}), 201)
    admin.ok(admin.delete("/settings/ui.theme"), 204)
    events = admin.sql("SELECT event_type, resource_id, details FROM admin_audit_events "
                       "WHERE resource_type = 'application_setting' ORDER BY created_at")
    assert [(e[0], e[1]) for e in events] == [("application_setting_changed", "ui.theme"),
                                              ("application_setting_deleted", "ui.theme")]
    assert "dark" not in json.dumps([e[2] for e in events])


def test_a_lowered_sign_in_limit_takes_effect(admin: Admin) -> None:
    admin.ok(admin.put("/admin/settings/security", {"values": {"login_max_failed_attempts": 1}}))
    admin.api.create_user("locked@example.com")

    assert admin.api.login("locked@example.com", "wrong password").status_code == 401
    locked = admin.sql("SELECT locked_until FROM users WHERE email = 'locked@example.com'")[0][0]
    assert locked is not None  # one failure locks with the administrator's limit (environment: 5)


def test_a_switch_turned_off_in_the_environment_cannot_be_turned_on(admin_factory: Any) -> None:
    admin = admin_factory(password_reset_admin_links_enabled=False)
    response = admin.put("/admin/settings/security", {"values": {"password_reset_admin_links_enabled": True}})
    assert response.status_code == 422
    assert admin.ok(admin.put("/admin/settings/security",
                              {"values": {"password_reset_admin_links_enabled": False}}))


# --- general ---------------------------------------------------------------------------------------------------


def test_general_settings_use_the_company_convention_settings(admin: Admin) -> None:
    admin.ok(admin.put("/admin/settings/general", {"values": {
        "installation_name": "  Acme Analytics ", "timezone": "Asia/Kolkata", "locale": "en-IN", "currency": "inr"}}))

    stored = dict(admin.sql("SELECT key, value FROM application_settings WHERE key LIKE 'business.%' "
                            "OR key = 'installation.general'"))
    assert stored == {"business.timezone": "Asia/Kolkata", "business.locale": "en-IN", "business.currency": "INR",
                      "installation.general": {"installation_name": "Acme Analytics"}}
    _, member = admin.member()
    assert admin.ok(admin.get("/installation/profile", member)) == {
        "installation_name": "Acme Analytics", "timezone": "Asia/Kolkata", "locale": "en-IN", "currency": "INR"}

    admin.ok(admin.put("/admin/settings/general", {"values": {"timezone": None, "currency": ""}}))
    profile = admin.ok(admin.get("/installation/profile", member))
    assert profile["timezone"] == "UTC" and profile["currency"] is None


@pytest.mark.parametrize("values", [{"timezone": "Mars/Base"}, {"locale": "english"}, {"currency": "DOLLARS"},
                                    {"installation_name": "   "}, {"installation_name": "a\nb"}])
def test_invalid_general_settings_are_rejected(admin: Admin, values: dict[str, Any]) -> None:
    assert admin.put("/admin/settings/general", {"values": values}).status_code == 422


def test_export_retention_is_shared_with_the_export_settings(admin: Admin) -> None:
    admin.ok(admin.put("/admin/settings/retention", {"values": {"export_retention_hours": 6,
                                                                "audit_retention_days": 365}}))

    assert admin.ok(admin.get("/exports/config"))["values"]["retention_hours"] == 6
    assert admin.field("retention", "export_retention_hours")["value"] == 6
    assert admin.field("retention", "audit_retention_days")["value"] == 365
    assert admin.put("/admin/settings/retention", {"values": {"audit_retention_days": 10}}).status_code == 422


# --- AI provider ----------------------------------------------------------------------------------------------


def test_api_keys_are_encrypted_write_only_and_audited(admin: Admin) -> None:
    assert admin.put("/admin/settings/ai/credentials/nvidia", {"api_key": NEW_KEY}).status_code == 204

    ciphertext = admin.sql("SELECT ciphertext FROM installation_secrets WHERE key = 'ai.nvidia.api_key'")[0][0]
    assert ciphertext.startswith("v1:") and NEW_KEY not in ciphertext
    response = admin.get("/admin/settings")
    assert NEW_KEY not in response.text and API_KEY not in response.text
    nvidia = next(c for c in response.json()["credentials"] if c["provider"] == "nvidia")
    assert nvidia["source"] == "database" and nvidia["database_key_readable"] is True
    assert admin.effective_settings().nvidia_api_key.get_secret_value() == NEW_KEY
    event = admin.admin_events("secret_set")[-1]
    assert event.resource_id == "nvidia" and NEW_KEY not in json.dumps(event.details)
    assert NEW_KEY not in admin.get("/admin/audit/records").text

    assert admin.delete("/admin/settings/ai/credentials/nvidia").status_code == 204
    assert admin.effective_settings().nvidia_api_key.get_secret_value() == API_KEY
    assert admin.delete("/admin/settings/ai/credentials/nvidia").status_code == 404


@pytest.mark.parametrize("key", ["short", "has space inside", "x" * 600])
def test_invalid_api_keys_are_rejected_without_echoing_them(admin: Admin, key: str) -> None:
    response = admin.put("/admin/settings/ai/credentials/nvidia", {"api_key": key})
    assert response.status_code == 422
    assert key not in response.text


def test_api_keys_need_encryption(admin_factory: Any) -> None:
    admin = admin_factory(connector_encryption_key=None)
    response = admin.put("/admin/settings/ai/credentials/nvidia", {"api_key": NEW_KEY})
    assert response.status_code == 503
    assert admin.sql("SELECT count(*) FROM installation_secrets")[0][0] == 0


def test_model_and_provider_selection(admin: Admin) -> None:
    admin.ok(admin.put("/admin/settings/ai", {"values": {"nvidia_model": "meta/llama-3.3-70b", "temperature": 0.5}}))
    effective = admin.effective_settings()
    assert effective.nvidia_model == "meta/llama-3.3-70b" and effective.ai_temperature == 0.5

    # The OpenAI-compatible provider has no model, URL or key: it cannot become active.
    response = admin.put("/admin/settings/ai", {"values": {"active_provider": "openai_compatible"}})
    assert response.status_code == 422
    assert "not fully configured" in response.json()["error"]["details"][0]["message"]
    assert admin.put("/admin/settings/ai", {"values": {"nvidia_model": "bad model!"}}).status_code == 422
    assert admin.put("/admin/settings/ai", {"values": {"max_output_tokens": 999_999}}).status_code == 422


def test_the_environment_key_is_never_sent_to_a_url_entered_here(admin_factory: Any) -> None:
    admin = admin_factory(openai_compatible_api_key="sk-environment-key-000000",
                          openai_compatible_base_url="https://llm.example.com/v1", openai_compatible_model="m1")
    other = {"openai_compatible_base_url": "https://attacker.example.net/v1"}

    response = admin.put("/admin/settings/ai", {"values": other})
    assert response.status_code == 422 and "API key" in response.json()["error"]["details"][0]["message"]

    admin.ok(admin.put("/admin/settings/ai/credentials/openai_compatible", {"api_key": NEW_KEY}), 204)
    admin.ok(admin.put("/admin/settings/ai", {"values": other}))
    effective = admin.effective_settings()
    assert effective.openai_compatible_base_url == "https://attacker.example.net/v1"
    assert effective.openai_compatible_api_key.get_secret_value() == NEW_KEY

    # Removing the entered key leaves the foreign URL without a key, never with the environment's.
    admin.ok(admin.delete("/admin/settings/ai/credentials/openai_compatible"), 204)
    assert admin.effective_settings().openai_compatible_api_key is None


def test_ai_configuration_test_uses_unsaved_values_and_saves_nothing(admin: Admin) -> None:
    admin.provider.reply(200, completion("OK", model="meta/llama-3.3-70b"))
    result = admin.ok(admin.post("/admin/settings/ai/test", {"values": {"nvidia_model": "meta/llama-3.3-70b"}}))

    assert result["status"] == "passed" and result["model"] == "meta/llama-3.3-70b"
    sent = admin.provider.last_json()
    assert sent["model"] == "meta/llama-3.3-70b"
    assert admin.provider.last.headers["authorization"] == f"Bearer {API_KEY}"
    assert admin.sql("SELECT count(*) FROM application_settings WHERE key = 'installation.ai'")[0][0] == 0
    assert admin.sql("SELECT count(*) FROM auth_events WHERE event_type = 'ai_provider_tested'")[0][0] == 1
    assert admin.sql("SELECT model FROM ai_usage_records")[0][0] == "meta/llama-3.3-70b"


def test_ai_configuration_test_rejects_invalid_values(admin: Admin) -> None:
    response = admin.post("/admin/settings/ai/test", {"values": {"temperature": 5}})
    assert response.status_code == 422
    assert admin.provider.requests == []


def test_saved_model_is_what_ai_features_use(admin: Admin) -> None:
    admin.ok(admin.put("/admin/settings/ai", {"values": {"nvidia_model": "custom/model-1"}}))
    providers = admin.ok(admin.get("/ai/providers"))
    nvidia = next(p for p in providers["items"] if p["name"] == "nvidia")
    assert nvidia["model"] == "custom/model-1"
    assert MODEL != "custom/model-1"
