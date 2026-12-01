"""Module 17 unit tests: redaction, date ranges, field rules and effective settings (no database)."""

from datetime import UTC, datetime, timedelta

import pytest
from pydantic import SecretStr

from app.admin.audit.redaction import mask_sql_literals, redact_metadata
from app.admin.ranges import DateRangeError, resolve_range
from app.admin.settings.fields import SECTION_SPECS
from app.admin.settings.overrides import StoredOverrides, build_effective_settings, validate_section
from tests.conftest import make_settings

NOW = datetime(2026, 12, 1, 12, tzinfo=UTC)


def test_redaction_hides_credentials_content_and_tokens() -> None:
    value = {
        "password": "hunter2", "client_secret": "abc", "Authorization": "Bearer x", "sql": "SELECT 1",
        "rows": [[1, 2]], "question": "revenue of Acme", "nested": {"api_key": "k", "fields": ["timeout"]},
        "message": "failed with Bearer abc.def.ghi and sk-ABCDEFGHIJKLMNOP1234",
        "empty_token": None, "count": 3,
    }
    redacted = redact_metadata(value)
    assert redacted["password"] == redacted["client_secret"] == redacted["Authorization"] == "[REDACTED]"
    assert redacted["sql"] == redacted["rows"] == redacted["question"] == "[REDACTED]"
    assert redacted["nested"] == {"api_key": "[REDACTED]", "fields": ["timeout"]}
    assert "abc.def" not in redacted["message"] and "sk-ABCD" not in redacted["message"]
    assert redacted["empty_token"] is None and redacted["count"] == 3


def test_sql_literals_are_masked_but_the_shape_stays() -> None:
    sql = "SELECT name FROM customers WHERE city = 'O''Neil town' AND total > 1500.25 LIMIT 10"
    assert mask_sql_literals(sql) == "SELECT name FROM customers WHERE city = '?' AND total > ? LIMIT ?"
    assert redact_metadata({"step": sql})["step"].count("?") == 3
    # Ordinary text with numbers is left alone.
    assert redact_metadata({"note": "retried 3 times"})["note"] == "retried 3 times"


def test_redaction_bounds_size_and_depth() -> None:
    deep = {"a": {"b": {"c": {"d": {"e": 1}}}}}
    assert redact_metadata(deep)["a"]["b"]["c"]["d"] == "[…]"
    assert len(redact_metadata({"long": "x" * 1000})["long"]) <= 301
    assert redact_metadata(list(range(80)))[-1] == "… 30 more"


def test_date_ranges() -> None:
    default = resolve_range(None, None, default_days=7, max_days=366, now=NOW)
    assert default.end == NOW and default.start == NOW - timedelta(days=7)
    naive = resolve_range(datetime(2026, 11, 1), datetime(2026, 11, 2), default_days=7, max_days=366, now=NOW)
    assert naive.start.tzinfo is UTC
    with pytest.raises(DateRangeError):
        resolve_range(NOW, NOW - timedelta(hours=1), default_days=7, max_days=366, now=NOW)
    with pytest.raises(DateRangeError):
        resolve_range(NOW - timedelta(days=400), NOW, default_days=7, max_days=366, now=NOW)
    with pytest.raises(DateRangeError):
        resolve_range(None, NOW + timedelta(days=3), default_days=7, max_days=366, now=NOW)


def test_environment_values_are_ceilings() -> None:
    base = make_settings(ai_sql_exec_max_rows=200)
    rows = SECTION_SPECS["query_limits"].get("exec_max_rows")
    assert rows is not None
    assert rows.bounds(base) == (1, 200)
    assert rows.problem(200, base) is None
    assert "settings can only tighten" in (rows.problem(201, base) or "")
    assert rows.problem(0, base) is not None


def test_invalid_stored_members_are_ignored_and_never_applied() -> None:
    base = make_settings(ai_sql_exec_max_rows=200)
    values, ignored = validate_section("query_limits", {"exec_max_rows": 5000, "guard_max_joins": 2, "x": 1}, base)
    assert values == {"guard_max_joins": 2} and sorted(ignored) == ["exec_max_rows", "x"]
    assert validate_section("query_limits", ["not", "an", "object"], base) == ({}, ["*"])

    effective = build_effective_settings(base, StoredOverrides(sections={"query_limits": values}))
    assert effective.ai_sql_exec_max_rows == 200 and effective.ai_sql_guard_max_joins == 2
    assert base.ai_sql_guard_max_joins == 6  # the environment object is never modified


def test_no_overrides_returns_the_environment_object() -> None:
    base = make_settings()
    assert build_effective_settings(base, StoredOverrides()) is base


def test_environment_ai_key_stays_with_the_environment_url() -> None:
    base = make_settings(openai_compatible_base_url="https://llm.example.com/v1",
                         openai_compatible_api_key=SecretStr("sk-environment-key-000000"))
    same = build_effective_settings(base, StoredOverrides(sections={"ai": {
        "openai_compatible_base_url": "https://llm.example.com/v1"}}))
    assert same.openai_compatible_api_key is not None
    moved = build_effective_settings(base, StoredOverrides(sections={"ai": {
        "openai_compatible_base_url": "https://elsewhere.example.com/v1"}}))
    assert moved.openai_compatible_api_key is None
    keyed = build_effective_settings(base, StoredOverrides(
        sections={"ai": {"openai_compatible_base_url": "https://elsewhere.example.com/v1"}},
        secrets={"ai.openai_compatible.api_key": "sk-entered-key-111111"}))
    assert keyed.openai_compatible_api_key.get_secret_value() == "sk-entered-key-111111"  # type: ignore[union-attr]


def test_plain_http_base_urls_are_refused_in_production() -> None:
    spec = SECTION_SPECS["ai"].get("openai_compatible_base_url")
    assert spec is not None
    development = make_settings()
    production = make_settings(app_env="production", secret_key="s" * 40,
                               database_url="postgresql+psycopg://u:p@db/opspilot")
    assert spec.problem("http://localhost:11434/v1", development) is None
    assert spec.problem("http://localhost:11434/v1", production) is not None
    assert spec.problem("https://user:pw@host/v1", development) is not None
    assert spec.problem("https://host/v1?key=1", development) is not None
