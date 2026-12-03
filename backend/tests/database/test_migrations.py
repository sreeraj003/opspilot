"""Alembic configuration and migrations.

The upgrade/downgrade cycle runs in a brand-new database created next to the
test database (``<test db>_migrations``) and dropped afterwards, so it starts
truly empty and cannot disturb other tests.
"""

import json
import uuid
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from alembic import command
from alembic.autogenerate import compare_metadata
from alembic.migration import MigrationContext
from alembic.script import ScriptDirectory
from sqlalchemy import Engine, create_engine, inspect, text
from sqlalchemy.engine import make_url
from sqlalchemy.exc import ProgrammingError

from app.database.base import Base
from tests.conftest import BACKEND_DIR, alembic_config

MIGRATIONS_DIR = BACKEND_DIR / "migrations" / "versions"
AUTH_TABLES = {"users", "user_sessions", "retired_refresh_tokens", "password_reset_tokens", "auth_events"}
RBAC_TABLES = {
    "roles",
    "permissions",
    "role_permissions",
    "user_roles",
    "user_permissions",
    "rbac_audit_events",
    "authorization_state",
}
SCHEMA_REGISTRY_TABLES = {
    "schema_sources",
    "schema_tables",
    "schema_columns",
    "schema_relationships",
    "schema_change_events",
}
CONNECTOR_TABLES = {"external_api_connectors", "connector_audit_events"}
AI_TABLES = {"ai_usage_records"}
UNDERSTANDING_TABLES = {"business_terms", "question_understanding_events"}
SQL_GENERATION_TABLES = {"business_intents", "sql_generations", "sql_generation_events"}
SQL_SECURITY_TABLES = {"sql_security_validations", "sql_execution_approvals", "sql_security_events"}
QUERY_EXECUTION_TABLES = {"sql_execution_records", "sql_query_result_metadata", "sql_query_result_payloads", "sql_execution_events"}
ANSWER_TABLES = {"ai_answer_records", "ai_answer_events"}
VISUALIZATION_TABLES = {"ai_visualizations", "ai_visualization_events"}
EXPORT_TABLES = {"export_jobs", "export_events"}
ADMIN_TABLES = {"admin_audit_events", "installation_secrets"}
CHAT_TABLES = {"chat_sessions", "chat_messages", "chat_message_artifacts", "chat_message_events", "chat_events"}


def test_alembic_ini_contains_no_database_url() -> None:
    assert "sqlalchemy.url" not in (BACKEND_DIR / "alembic.ini").read_text()


def test_single_linear_history_starting_with_application_settings() -> None:
    script = ScriptDirectory.from_config(alembic_config("postgresql://unused@localhost/unused_test"))

    assert script.get_heads() == ["0018"]
    revisions = list(script.walk_revisions())
    assert revisions[0].down_revision == "0017"
    assert revisions[1].down_revision == "0016"
    revisions = revisions[2:]
    assert [r.revision for r in revisions] == ["0016", "0015", "0014", "0013", "0012", "0011", "0010", "0009", "0008", "0007", "0006", "0005", "0004", "0003", "0002", "0001"]
    assert revisions[0].down_revision == "0015"
    assert revisions[1].down_revision == "0014"
    revisions = revisions[2:]
    assert revisions[0].down_revision == "0013"
    assert revisions[1].down_revision == "0012"
    assert revisions[2].down_revision == "0011"
    assert revisions[3].down_revision == "0010"
    assert revisions[4].down_revision == "0009"
    assert revisions[5].down_revision == "0008"
    assert revisions[6].down_revision == "0007"
    assert revisions[7].down_revision == "0006"
    assert revisions[8].down_revision == "0005"
    assert revisions[9].down_revision == "0004"
    assert revisions[10].down_revision == "0003"
    assert revisions[11].down_revision == "0002"
    assert revisions[12].down_revision == "0001"
    assert revisions[13].down_revision is None


def test_migration_files_follow_the_naming_scheme() -> None:
    files = sorted(Path(MIGRATIONS_DIR).glob("*.py"))

    assert [f.name for f in files] == [
        "2026_11_25_0001_create_application_settings.py",
        "2026_11_25_0002_create_authentication_tables.py",
        "2026_11_25_0003_create_rbac_tables.py",
        "2026_11_26_0004_create_schema_registry_tables.py",
        "2026_11_26_0005_create_external_api_connector_tables.py",
        "2026_11_26_0006_create_ai_usage_records.py",
        "2026_11_26_0007_create_business_terms_and_question_understanding.py",
        "2026_11_27_0008_create_sql_generation_tables.py",
        "2026_11_27_0009_create_sql_security_tables.py",
        "2026_11_27_0010_create_query_execution_tables.py",
        "2026_11_30_0011_create_answer_generation_tables.py",
        "2026_11_30_0012_create_visualization_tables.py",
        "2026_12_01_0013_create_export_tables.py",
        "2026_12_01_0014_create_admin_audit_and_settings_tables.py",
        "2026_12_01_0015_create_conversation_tables.py",
        "2026_12_02_0016_allow_conversational_understanding.py",
        "2026_12_03_0017_simplify_system_permissions.py",
        "2026_12_03_0018_fixed_permission_set.py",
    ]


@pytest.fixture
def empty_database(postgres_url: str) -> Iterator[str]:
    url = make_url(postgres_url)
    name = f"{url.database}_migrations_{uuid.uuid4().hex[:8]}"
    admin = create_engine(url, isolation_level="AUTOCOMMIT")
    try:
        with admin.connect() as connection:
            connection.execute(text(f'CREATE DATABASE "{name}"'))
    except ProgrammingError:
        admin.dispose()
        pytest.skip("The test database user cannot CREATE DATABASE; migration cycle test skipped")
    try:
        yield url.set(database=name).render_as_string(hide_password=False)
    finally:
        with admin.connect() as connection:
            connection.execute(text(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)'))
        admin.dispose()


def _tables(engine: Engine) -> set[str]:
    return set(inspect(engine).get_table_names())


def _current_revision(engine: Engine) -> str | None:
    with engine.connect() as connection:
        return MigrationContext.configure(connection).get_current_revision()


@pytest.mark.postgres
def test_upgrade_downgrade_and_upgrade_again(empty_database: str) -> None:
    config = alembic_config(empty_database)
    engine = create_engine(empty_database)
    try:
        assert _tables(engine) == set()

        command.upgrade(config, "head")
        assert _tables(engine) == {
            "alembic_version", "application_settings", *AUTH_TABLES, *RBAC_TABLES, *SCHEMA_REGISTRY_TABLES,
            *CONNECTOR_TABLES, *AI_TABLES, *UNDERSTANDING_TABLES, *SQL_GENERATION_TABLES, *SQL_SECURITY_TABLES,
            *QUERY_EXECUTION_TABLES, *ANSWER_TABLES, *VISUALIZATION_TABLES, *EXPORT_TABLES, *ADMIN_TABLES,
            *CHAT_TABLES,
        }
        assert _current_revision(engine) == "0018"
        _assert_simple_permissions(engine)

        # 0018 only retires custom permissions; 0017 replaces the fine-grained system permissions; its downgrade brings them back.
        command.downgrade(config, "0016")
        assert _current_revision(engine) == "0016"
        _assert_application_settings_structure(engine)
        _assert_auth_structure(engine)
        _assert_rbac_structure_and_seed(engine)
        _assert_schema_registry_structure(engine)
        _assert_connector_structure(engine)
        _assert_ai_structure(engine)
        _assert_understanding_structure(engine)
        _assert_sql_generation_structure(engine)
        _assert_sql_security_structure(engine)
        _assert_query_execution_structure(engine)
        _assert_answer_structure(engine)
        _assert_visualization_structure(engine)
        _assert_export_structure(engine)
        _assert_admin_structure(engine)
        _assert_chat_structure(engine)

        # 0016 only widens the understanding outcome check; its downgrade restores the earlier list.
        command.downgrade(config, "0015")
        assert _current_revision(engine) == "0015"

        # 0015 (Module 14) removes the conversation tables, their triggers and the ai.chat.use permission.
        command.downgrade(config, "0014")
        assert _tables(engine) == {
            "alembic_version", "application_settings", *AUTH_TABLES, *RBAC_TABLES, *SCHEMA_REGISTRY_TABLES,
            *CONNECTOR_TABLES, *AI_TABLES, *UNDERSTANDING_TABLES, *SQL_GENERATION_TABLES, *SQL_SECURITY_TABLES,
            *QUERY_EXECUTION_TABLES, *ANSWER_TABLES, *VISUALIZATION_TABLES, *EXPORT_TABLES, *ADMIN_TABLES,
        }
        with engine.connect() as connection:
            assert connection.execute(
                text("SELECT count(*) FROM permissions WHERE key = 'ai.chat.use'")).scalar_one() == 0

        # 0014 (Module 17) removes its permissions, triggers and installation.* settings on downgrade.
        with engine.connect() as connection:
            connection.execute(text("INSERT INTO application_settings (id, key, value) VALUES "
                                    "(gen_random_uuid(), 'installation.query_limits', '{}'::jsonb)"))
            connection.commit()
        command.downgrade(config, "0013")
        assert _tables(engine) == {
            "alembic_version", "application_settings", *AUTH_TABLES, *RBAC_TABLES, *SCHEMA_REGISTRY_TABLES,
            *CONNECTOR_TABLES, *AI_TABLES, *UNDERSTANDING_TABLES, *SQL_GENERATION_TABLES, *SQL_SECURITY_TABLES,
            *QUERY_EXECUTION_TABLES, *ANSWER_TABLES, *VISUALIZATION_TABLES, *EXPORT_TABLES,
        }
        with engine.connect() as connection:
            assert connection.execute(
                text("SELECT count(*) FROM pg_proc WHERE proname = 'audit_records_protect'")).scalar_one() == 0
            assert connection.execute(
                text("SELECT count(*) FROM application_settings WHERE key LIKE 'installation.%'")).scalar_one() == 0
            assert connection.execute(
                text("SELECT count(*) FROM permissions WHERE key IN ('audit.read', 'audit.manage', 'usage.read')")
            ).scalar_one() == 0

        # 0013 (exports) adds no permission: it reuses ai.sql.result.export and the settings permissions.
        with engine.connect() as connection:
            connection.execute(text("INSERT INTO application_settings (id, key, value) VALUES "
                                    "(gen_random_uuid(), 'exports.config', '{}'::jsonb)"))
            connection.commit()
        command.downgrade(config, "0012")
        assert _tables(engine) == {
            "alembic_version", "application_settings", *AUTH_TABLES, *RBAC_TABLES, *SCHEMA_REGISTRY_TABLES,
            *CONNECTOR_TABLES, *AI_TABLES, *UNDERSTANDING_TABLES, *SQL_GENERATION_TABLES, *SQL_SECURITY_TABLES,
            *QUERY_EXECUTION_TABLES, *ANSWER_TABLES, *VISUALIZATION_TABLES,
        }
        with engine.connect() as connection:
            assert connection.execute(
                text("SELECT count(*) FROM pg_proc WHERE proname LIKE 'export_%'")
            ).scalar_one() == 0
            assert connection.execute(
                text("SELECT count(*) FROM application_settings WHERE key = 'exports.config'")
            ).scalar_one() == 0

        command.downgrade(config, "0011")
        assert _tables(engine) == {
            "alembic_version", "application_settings", *AUTH_TABLES, *RBAC_TABLES, *SCHEMA_REGISTRY_TABLES,
            *CONNECTOR_TABLES, *AI_TABLES, *UNDERSTANDING_TABLES, *SQL_GENERATION_TABLES, *SQL_SECURITY_TABLES,
            *QUERY_EXECUTION_TABLES, *ANSWER_TABLES,
        }
        with engine.connect() as connection:
            assert connection.execute(
                text("SELECT count(*) FROM permissions WHERE key = 'ai.visualization.use'")
            ).scalar_one() == 0
            assert connection.execute(text("SELECT revision FROM authorization_state")).scalar_one() == 19
            assert connection.execute(
                text("SELECT count(*) FROM pg_proc WHERE proname LIKE 'ai_visualization%'")
            ).scalar_one() == 0

        command.downgrade(config, "0010")
        assert _tables(engine) == {
            "alembic_version", "application_settings", *AUTH_TABLES, *RBAC_TABLES, *SCHEMA_REGISTRY_TABLES,
            *CONNECTOR_TABLES, *AI_TABLES, *UNDERSTANDING_TABLES, *SQL_GENERATION_TABLES, *SQL_SECURITY_TABLES,
            *QUERY_EXECUTION_TABLES,
        }
        with engine.connect() as connection:
            assert connection.execute(
                text("SELECT count(*) FROM permissions WHERE key = 'ai.answer.generate'")
            ).scalar_one() == 0
            assert connection.execute(text("SELECT revision FROM authorization_state")).scalar_one() == 20
            assert connection.execute(
                text("SELECT count(*) FROM pg_proc WHERE proname LIKE 'ai_answer%'")
            ).scalar_one() == 0

        command.downgrade(config, "0009")
        assert _tables(engine) == {
            "alembic_version", "application_settings", *AUTH_TABLES, *RBAC_TABLES, *SCHEMA_REGISTRY_TABLES,
            *CONNECTOR_TABLES, *AI_TABLES, *UNDERSTANDING_TABLES, *SQL_GENERATION_TABLES, *SQL_SECURITY_TABLES,
        }
        with engine.connect() as connection:
            assert connection.execute(
                text("SELECT count(*) FROM permissions WHERE key IN ('ai.sql.execute', 'ai.sql.execution.read_all', "
                     "'ai.sql.result.export')")
            ).scalar_one() == 0
            assert connection.execute(text("SELECT revision FROM authorization_state")).scalar_one() == 21
            assert connection.execute(
                text("SELECT count(*) FROM pg_proc WHERE proname LIKE 'sql_execution_records%' "
                     "OR proname LIKE 'sql_execution_events%'")
            ).scalar_one() == 0

        command.downgrade(config, "0008")
        assert _tables(engine) == {
            "alembic_version", "application_settings", *AUTH_TABLES, *RBAC_TABLES, *SCHEMA_REGISTRY_TABLES,
            *CONNECTOR_TABLES, *AI_TABLES, *UNDERSTANDING_TABLES, *SQL_GENERATION_TABLES,
        }
        with engine.connect() as connection:
            assert connection.execute(
                text("SELECT count(*) FROM permissions WHERE key IN ('ai.sql.validate', 'ai.sql.security.audit')")
            ).scalar_one() == 0
            assert connection.execute(text("SELECT revision FROM authorization_state")).scalar_one() == 22
            assert connection.execute(
                text("SELECT count(*) FROM pg_proc WHERE proname LIKE 'sql_%approvals_guard' OR proname LIKE 'sql_security%'")
            ).scalar_one() == 0

        command.downgrade(config, "0007")
        assert _tables(engine) == {
            "alembic_version", "application_settings", *AUTH_TABLES, *RBAC_TABLES, *SCHEMA_REGISTRY_TABLES,
            *CONNECTOR_TABLES, *AI_TABLES, *UNDERSTANDING_TABLES,
        }
        with engine.connect() as connection:
            assert connection.execute(text("SELECT count(*) FROM permissions WHERE key = 'ai.sql.generate'")).scalar_one() == 0
            assert connection.execute(text("SELECT revision FROM authorization_state")).scalar_one() == 23

        command.downgrade(config, "0006")
        assert _tables(engine) == {
            "alembic_version", "application_settings", *AUTH_TABLES, *RBAC_TABLES, *SCHEMA_REGISTRY_TABLES,
            *CONNECTOR_TABLES, *AI_TABLES,
        }
        with engine.connect() as connection:
            assert connection.execute(
                text("SELECT count(*) FROM permissions WHERE key LIKE 'business_term.%' OR key LIKE 'ai.question.%'")
            ).scalar_one() == 0
            assert connection.execute(text("SELECT revision FROM authorization_state")).scalar_one() == 24

        command.downgrade(config, "0005")
        assert _tables(engine) == {
            "alembic_version", "application_settings", *AUTH_TABLES, *RBAC_TABLES, *SCHEMA_REGISTRY_TABLES, *CONNECTOR_TABLES
        }
        with engine.connect() as connection:
            assert connection.execute(text("SELECT count(*) FROM permissions WHERE key LIKE 'ai.%'")).scalar_one() == 0
            assert connection.execute(text("SELECT revision FROM authorization_state")).scalar_one() == 25

        command.downgrade(config, "0004")
        assert _tables(engine) == {
            "alembic_version", "application_settings", *AUTH_TABLES, *RBAC_TABLES, *SCHEMA_REGISTRY_TABLES
        }
        with engine.connect() as connection:
            assert connection.execute(text("SELECT count(*) FROM permissions WHERE key LIKE 'connector.%'")).scalar_one() == 0
            assert connection.execute(text("SELECT revision FROM authorization_state")).scalar_one() == 26

        command.downgrade(config, "0003")
        assert _tables(engine) == {"alembic_version", "application_settings", *AUTH_TABLES, *RBAC_TABLES}
        with engine.connect() as connection:
            assert connection.execute(text("SELECT count(*) FROM permissions WHERE key LIKE 'schema.%'")).scalar_one() == 0

        command.downgrade(config, "0002")
        assert _tables(engine) == {"alembic_version", "application_settings", *AUTH_TABLES}

        command.downgrade(config, "0001")
        assert _tables(engine) == {"alembic_version", "application_settings"}

        command.downgrade(config, "base")
        assert _tables(engine) == {"alembic_version"}
        assert _current_revision(engine) is None

        command.upgrade(config, "0016")
        assert _current_revision(engine) == "0016"
        _assert_application_settings_structure(engine)
        _assert_auth_structure(engine)
        _assert_rbac_structure_and_seed(engine, revision=12)
        _assert_schema_registry_structure(engine)
        _assert_connector_structure(engine)
        _assert_ai_structure(engine)
        _assert_understanding_structure(engine)
        _assert_sql_generation_structure(engine)
        _assert_sql_security_structure(engine)
        _assert_query_execution_structure(engine)
        _assert_answer_structure(engine)
        _assert_visualization_structure(engine)
        _assert_export_structure(engine)
        _assert_admin_structure(engine)
        command.upgrade(config, "head")
        _assert_simple_permissions(engine)
    finally:
        engine.dispose()


@pytest.mark.postgres
def test_0017_gives_roles_and_users_the_simple_permission_that_covers_their_access(empty_database: str) -> None:
    config = alembic_config(empty_database)
    engine = create_engine(empty_database)
    try:
        command.upgrade(config, "0016")
        with engine.begin() as connection:
            def run(sql: str, **params: Any) -> Any:
                return connection.execute(text(sql), params)

            def role(key: str, *permission_keys: str) -> Any:
                role_id = run("INSERT INTO roles (key, name) VALUES (:k, :k) RETURNING id", k=key).scalar_one()
                for permission_key in permission_keys:
                    run("INSERT INTO role_permissions (role_id, permission_id) SELECT :r, id FROM permissions "
                        "WHERE key = :k", r=role_id, k=permission_key)
                return role_id

            for key, flags in (("sales.view", {"allow_sql_view": True, "allow_export": True}),
                               ("hr.view", {"allow_sql_view": False, "allow_export": False})):
                policy = {"version": 1, "effect": "allow", "allowed_tables": ["t"], "allowed_columns": ["t.*"],
                          "allowed_operations": ["read"], "row_filters": [], **flags}
                run("INSERT INTO permissions (key, name, resource_type, action, policy_definition) VALUES "
                    "(:k, :k, 'database_data', 'view', CAST(:p AS jsonb))", k=key, p=json.dumps(policy))
            role("analyst", "ai.sql.execute", "ai.sql.result.export", "sales.view")
            role("hr_reader", "ai.question.understand", "ai.sql.result.export", "hr.view")
            role("steward", "schema.read", "connector.update")
            role("auditor", "audit.read", "users:read")
            user = run("INSERT INTO users (email, full_name, password_hash) VALUES ('u@example.com', 'U', 'x') "
                       "RETURNING id").scalar_one()
            run("INSERT INTO user_roles (user_id, role_id) SELECT :u, id FROM roles WHERE key = 'hr_reader'", u=user)
            run("INSERT INTO user_permissions (user_id, permission_id, assignment_type) SELECT :u, id, 'grant' "
                "FROM permissions WHERE key = 'sales.view'", u=user)
            run("INSERT INTO user_permissions (user_id, permission_id, assignment_type) SELECT :u, id, 'deny' "
                "FROM permissions WHERE key = 'schema.read'", u=user)

        command.upgrade(config, "0017")
        with engine.connect() as connection:
            def held(role_key: str) -> set[str]:
                return set(connection.execute(text(
                    "SELECT p.key FROM role_permissions rp JOIN roles r ON r.id = rp.role_id JOIN permissions p "
                    "ON p.id = rp.permission_id WHERE r.key = :k AND rp.revoked_at IS NULL"), {"k": role_key}).scalars())

            assert held("analyst") == {"chat", "sql.view", "results.export", "sales.view"}
            assert held("hr_reader") == {"chat", "hr.view"}  # export needed the data permission's flag too
            assert held("steward") == {"data_sources.view", "data_sources.manage"}
            assert held("auditor") == {"monitoring.view", "administration.view"}
            direct = set(connection.execute(text(
                "SELECT p.key, up.assignment_type FROM user_permissions up JOIN permissions p ON p.id = up.permission_id "
                "WHERE up.revoked_at IS NULL")).all())
            # Their role gives export (ai.sql.result.export) and the direct data permission the export flag.
            assert direct == {("sales.view", "grant"), ("sql.view", "grant"), ("results.export", "grant"),
                              ("data_sources.view", "deny")}
            assert connection.execute(text(
                "SELECT count(*) FROM permissions WHERE key = 'ai.sql.execute' AND deleted_at IS NULL")).scalar_one() == 0

        command.downgrade(config, "0016")
        with engine.connect() as connection:
            assert held("analyst") == {"ai.sql.execute", "ai.sql.result.export", "sales.view"}
            assert held("steward") == {"schema.read", "connector.update"}
    finally:
        engine.dispose()


@pytest.mark.postgres
def test_0018_retires_custom_permissions_and_keeps_built_in_ones(empty_database: str) -> None:
    config = alembic_config(empty_database)
    engine = create_engine(empty_database)
    try:
        command.upgrade(config, "0017")
        with engine.begin() as connection:
            def run(sql: str, **params: Any) -> Any:
                return connection.execute(text(sql), params)

            policy = {"version": 1, "effect": "allow", "allowed_tables": ["t"], "allowed_columns": ["t.*"],
                      "allowed_operations": ["read"], "row_filters": []}
            run("INSERT INTO permissions (key, name, resource_type, action, policy_definition) VALUES "
                "('sales.view', 'Sales', 'database_data', 'view', CAST(:p AS jsonb))", p=json.dumps(policy))
            role = run("INSERT INTO roles (key, name) VALUES ('analyst', 'Analyst') RETURNING id").scalar_one()
            run("INSERT INTO role_permissions (role_id, permission_id) SELECT :r, id FROM permissions "
                "WHERE key IN ('chat', 'sql.view', 'sales.view') AND deleted_at IS NULL", r=role)
            user = run("INSERT INTO users (email, full_name, password_hash) VALUES ('u@example.com', 'U', 'x') "
                       "RETURNING id").scalar_one()
            run("INSERT INTO user_permissions (user_id, permission_id, assignment_type) SELECT :u, id, 'grant' "
                "FROM permissions WHERE key = 'sales.view'", u=user)

        def held() -> tuple[set[str], set[str], int]:
            with engine.connect() as connection:
                roles = set(connection.execute(text(
                    "SELECT p.key FROM role_permissions rp JOIN permissions p ON p.id = rp.permission_id "
                    "WHERE rp.role_id = :r AND rp.revoked_at IS NULL"), {"r": role}).scalars())
                direct = set(connection.execute(text(
                    "SELECT p.key FROM user_permissions up JOIN permissions p ON p.id = up.permission_id "
                    "WHERE up.user_id = :u AND up.revoked_at IS NULL"), {"u": user}).scalars())
                live = connection.execute(text(
                    "SELECT count(*) FROM permissions WHERE NOT is_system AND deleted_at IS NULL")).scalar_one()
                return roles, direct, live

        command.upgrade(config, "0018")
        assert held() == ({"chat", "sql.view"}, set(), 0)
        with engine.connect() as connection:
            description = connection.execute(text(
                "SELECT description FROM permissions WHERE key = 'chat' AND deleted_at IS NULL")).scalar_one()
            assert "every connected data source" in description

        command.downgrade(config, "0017")
        assert held() == ({"chat", "sql.view", "sales.view"}, {"sales.view"}, 1)
    finally:
        engine.dispose()


@pytest.mark.postgres
def test_migrations_match_the_models(migrated_database: str) -> None:
    """Autogenerate finds nothing to do: no model change is missing a migration."""
    engine = create_engine(migrated_database)
    try:
        with engine.connect() as connection:
            context = MigrationContext.configure(
                connection,
                opts={
                    "compare_type": True,
                    "compare_server_default": True,
                    # Ignore the test-only tables other tests create in this database.
                    "include_name": lambda name, type_, _: type_ != "table" or not name.startswith("test_"),
                },
            )
            assert compare_metadata(context, Base.metadata) == []
    finally:
        engine.dispose()


def _assert_application_settings_structure(engine: Engine) -> None:
    inspector = inspect(engine)
    columns = {column["name"]: column for column in inspector.get_columns("application_settings")}

    assert list(columns) == ["id", "key", "value", "description", "created_at", "updated_at"]
    assert str(columns["id"]["type"]) == "UUID"
    assert str(columns["key"]["type"]) == "VARCHAR(128)"
    assert str(columns["value"]["type"]) == "JSONB"
    assert str(columns["description"]["type"]) == "TEXT"
    assert str(columns["created_at"]["type"]) == "TIMESTAMP"  # reflected generically; timezone checked below
    assert columns["created_at"]["type"].timezone is True  # type: ignore[attr-defined]
    assert columns["updated_at"]["type"].timezone is True  # type: ignore[attr-defined]
    assert {name for name, column in columns.items() if column["nullable"]} == {"description"}
    assert "gen_random_uuid()" in str(columns["id"]["default"])
    assert "now()" in str(columns["created_at"]["default"])

    assert inspector.get_pk_constraint("application_settings")["name"] == "pk_application_settings"
    assert [(u["name"], u["column_names"]) for u in inspector.get_unique_constraints("application_settings")] == [
        ("uq_application_settings_key", ["key"])
    ]
    assert {c["name"] for c in inspector.get_check_constraints("application_settings")} == {
        "ck_application_settings_key_format",
        "ck_application_settings_description_length",
        "ck_application_settings_value_size",
        "ck_application_settings_value_not_null",
    }
    assert inspector.get_foreign_keys("application_settings") == []


def _assert_auth_structure(engine: Engine) -> None:
    inspector = inspect(engine)
    user_columns = {column["name"] for column in inspector.get_columns("users")}
    assert {"email", "password_hash", "is_active", "is_superuser", "failed_login_attempts", "locked_until"} <= user_columns
    assert "password" not in user_columns
    indexes = {index["name"]: index for index in inspector.get_indexes("users")}
    assert indexes["ix_users_email_live"]["unique"]
    assert indexes["ix_users_username_live"]["unique"]

    session_columns = {column["name"] for column in inspector.get_columns("user_sessions")}
    assert "refresh_token_hash" in session_columns
    assert not any(name in session_columns for name in ("refresh_token", "token"))
    assert {fk["referred_table"]: fk["options"].get("ondelete") for fk in inspector.get_foreign_keys("user_sessions")} == {
        "users": "CASCADE"
    }
    assert {index["name"] for index in inspector.get_indexes("user_sessions")} >= {
        "ix_user_sessions_user_id",
        "ix_user_sessions_expires_at",
    }
    reset_columns = {column["name"] for column in inspector.get_columns("password_reset_tokens")}
    assert "token_hash" in reset_columns and "token" not in reset_columns


def _assert_simple_permissions(engine: Engine) -> None:
    from app.core.authorization import SYSTEM_PERMISSIONS

    with engine.connect() as connection:
        live = set(connection.execute(text(
            "SELECT key FROM permissions WHERE is_system AND resource_type = 'system' AND deleted_at IS NULL")).scalars())
        assert live == {d.key for d in SYSTEM_PERMISSIONS}
        admin = set(connection.execute(text(
            "SELECT p.key FROM role_permissions rp JOIN roles r ON r.id = rp.role_id JOIN permissions p ON "
            "p.id = rp.permission_id WHERE r.key = 'administrator' AND rp.revoked_at IS NULL")).scalars())
        assert admin == live
        assert "schema_source_id" in {c["name"] for c in inspect(engine).get_columns("permissions")}


def _assert_rbac_structure_and_seed(engine: Engine, revision: int = 16) -> None:
    """At revision 0016 (after 0017 was downgraded): the fine-grained system permissions."""
    from app.core.authorization import LEGACY_PERMISSION_KEYS

    legacy = set(LEGACY_PERMISSION_KEYS) - {"ai.sql.view"}  # ai.sql.view is new in 0017 and was never a row

    inspector = inspect(engine)
    for table, index in (
        ("role_permissions", "ix_role_permissions_active_pair"),
        ("user_roles", "ix_user_roles_active_pair"),
        ("user_permissions", "ix_user_permissions_active_pair"),
        ("roles", "ix_roles_key_live"),
        ("permissions", "ix_permissions_key_live"),
    ):
        indexes = {i["name"]: i for i in inspector.get_indexes(table)}
        assert indexes[index]["unique"], (table, index)
    with engine.connect() as connection:
        keys = set(connection.execute(text(
            "SELECT key FROM permissions WHERE is_system AND resource_type = 'system' AND deleted_at IS NULL")).scalars())
        assert keys == legacy
        admin_permissions = connection.execute(
            text(
                "SELECT count(*) FROM role_permissions rp JOIN roles r ON r.id = rp.role_id "
                "WHERE r.key = 'administrator' AND r.is_system AND rp.revoked_at IS NULL"
            )
        ).scalar_one()
        assert admin_permissions == len(legacy)
        # 1 from 0003, incremented by 0004 (schema), 0005 (connector), 0006 (AI), 0007 (understanding)
        # 0008 (SQL generation), 0009 (SQL security), 0010 (query execution), 0011 (answer generation) and 0012 (visualizations);
        # 0013 (exports) adds no permission; 0014 (admin, audit and usage) and 0015 (conversations) increment it again.
        # 12 at 0016; upgrading to 0018 and downgrading again increments it four times more.
        assert connection.execute(text("SELECT revision FROM authorization_state")).scalar_one() == revision
        # Only built-in rows: no business roles or permissions are hard-coded.
        assert connection.execute(text("SELECT count(*) FROM roles WHERE NOT is_system")).scalar_one() == 0
        assert connection.execute(text("SELECT count(*) FROM permissions WHERE NOT is_system")).scalar_one() == 0


def _assert_schema_registry_structure(engine: Engine) -> None:
    inspector = inspect(engine)
    for table, index in (
        ("schema_sources", "ix_schema_sources_name_live"),
        ("schema_tables", "ix_schema_tables_name_live"),
        ("schema_columns", "ix_schema_columns_name_live"),
        ("schema_relationships", "ix_schema_relationships_pair_live"),
    ):
        indexes = {i["name"]: i for i in inspector.get_indexes(table)}
        assert indexes[index]["unique"], (table, index)
    source_columns = {c["name"] for c in inspector.get_columns("schema_sources")}
    # Metadata only: nothing that could hold connection details or credentials.
    assert not source_columns & {"host", "port", "username", "password", "connection_string", "url", "dsn"}
    with engine.connect() as connection:
        # No business schema is seeded.
        assert connection.execute(text("SELECT count(*) FROM schema_sources")).scalar_one() == 0


def _assert_connector_structure(engine: Engine) -> None:
    inspector = inspect(engine)
    indexes = {i["name"]: i for i in inspector.get_indexes("external_api_connectors")}
    for name in (
        "ix_external_api_connectors_name_live",
        "ix_external_api_connectors_endpoint_live",
        "ix_external_api_connectors_active_source",
    ):
        assert indexes[name]["unique"], name
    columns = {c["name"] for c in inspector.get_columns("external_api_connectors")}
    # Secrets only as ciphertext; nothing that could hold database credentials.
    assert "encrypted_credentials" in columns
    assert not columns & {"password", "api_key", "token", "credentials", "connection_string", "dsn", "username"}
    checks = {c["name"] for c in inspector.get_check_constraints("external_api_connectors")}
    assert {"ck_external_api_connectors_http_method_get", "ck_external_api_connectors_credentials_encrypted"} <= checks
    audit_columns = {c["name"] for c in inspector.get_columns("connector_audit_events")}
    assert {"sql_fingerprint", "sql_length", "error_category", "execution_reference"} <= audit_columns
    assert not audit_columns & {"sql", "exact_sql", "credential", "headers"}
    with engine.connect() as connection:
        assert connection.execute(text("SELECT count(*) FROM external_api_connectors")).scalar_one() == 0
        keys = set(connection.execute(text("SELECT key FROM permissions WHERE key LIKE 'connector.%'")).scalars())
        assert keys == {"connector.read", "connector.create", "connector.update", "connector.delete", "connector.test",
                        "connector.activate"}


def _assert_ai_structure(engine: Engine) -> None:
    inspector = inspect(engine)
    columns = {c["name"]: c for c in inspector.get_columns("ai_usage_records")}
    assert {"provider", "model", "status", "input_tokens", "output_tokens", "total_tokens", "latency_ms"} <= set(columns)
    # Token counts are nullable: a provider that reports nothing leaves them NULL (never estimated).
    assert all(columns[name]["nullable"] for name in ("input_tokens", "output_tokens", "total_tokens"))
    # No prompt, answer, credential or price is stored.
    assert not set(columns) & {"prompt", "messages", "content", "response", "api_key", "credential", "cost", "price"}
    assert {fk["referred_table"]: fk["options"].get("ondelete") for fk in inspector.get_foreign_keys("ai_usage_records")} == {
        "users": "SET NULL"
    }
    with engine.connect() as connection:
        assert connection.execute(text("SELECT count(*) FROM ai_usage_records")).scalar_one() == 0
        keys = set(connection.execute(text("SELECT key FROM permissions WHERE key LIKE 'ai.%'")).scalars())
        assert keys == {"ai.provider.read", "ai.provider.test", "ai.usage.read", "ai.question.understand", "ai.question.preview",
                        "ai.sql.generate", "ai.sql.validate", "ai.sql.security.audit", "ai.sql.execute",
                        "ai.sql.execution.read_all", "ai.sql.result.export", "ai.answer.generate",
                        "ai.visualization.use", "ai.chat.use"}


def _assert_understanding_structure(engine: Engine) -> None:
    inspector = inspect(engine)
    terms = {c["name"] for c in inspector.get_columns("business_terms")}
    assert {"schema_source_id", "name", "description", "kind", "synonyms", "related_tables", "related_columns",
            "default_aggregation", "aggregation_guidance", "is_active", "deleted_at"} <= terms
    events = {c["name"] for c in inspector.get_columns("question_understanding_events")}
    assert {"request_id", "user_id", "schema_source_id", "schema_version", "provider", "model", "latency_ms",
            "intent_type", "confidence", "status", "requires_clarification", "validation_outcome", "error_category"} <= events
    # Outcome metadata only: no question text, prompt, answer or credential.
    assert not events & {"question", "prompt", "messages", "content", "response", "api_key", "credential", "permissions"}
    with engine.connect() as connection:
        keys = set(connection.execute(
            text("SELECT key FROM permissions WHERE key LIKE 'business_term.%' OR key LIKE 'ai.question.%'")
        ).scalars())
        assert keys == {"ai.question.understand", "ai.question.preview", "business_term.read", "business_term.manage"}


def _assert_sql_generation_structure(engine: Engine) -> None:
    inspector = inspect(engine)
    generations = {c["name"] for c in inspector.get_columns("sql_generations")}
    assert {"user_id", "schema_source_id", "schema_version", "intent_id", "dialect", "generated_sql", "sql_sha256",
            "generation_status", "validation_status", "security_status", "trust_level", "model_name",
            "generation_attempts", "created_at"} <= generations
    # No prompt or credential is stored with the SQL.
    assert not generations & {"prompt", "messages", "api_key", "credential", "connector_id"}
    checks = {c["name"] for c in inspector.get_check_constraints("sql_generations")}
    assert {"ck_sql_generations_trust_level_untrusted", "ck_sql_generations_security_status_valid",
            "ck_sql_generations_sql_present_when_generated"} <= checks
    events = {c["name"] for c in inspector.get_columns("sql_generation_events")}
    assert {"generation_id", "user_id", "intent_id", "schema_source_id", "schema_version", "provider", "model",
            "latency_ms", "retry_count", "validation_outcome", "failure_category"} <= events
    # The audit trail is kept apart from SQL content.
    assert not events & {"sql", "generated_sql", "prompt", "question", "messages", "credential"}
    with engine.connect() as connection:
        assert set(connection.execute(text("SELECT key FROM permissions WHERE key LIKE 'ai.sql.%'")).scalars()) >= {
            "ai.sql.generate"
        }


def _assert_sql_security_structure(engine: Engine) -> None:
    inspector = inspect(engine)
    approvals = {c["name"] for c in inspector.get_columns("sql_execution_approvals")}
    assert {"validation_id", "generation_id", "user_id", "connector_id", "schema_source_id", "schema_version",
            "permission_version", "permission_fingerprint", "exact_sql_hash", "dialect", "approved_at", "expires_at",
            "consumed_at", "status", "execution_reference"} <= approvals
    validations = {c["name"] for c in inspector.get_columns("sql_security_validations")}
    assert {"generation_id", "approved", "status", "user_errors", "internal_reasons", "warnings", "referenced_tables",
            "referenced_columns", "detected_functions", "applied_row_restrictions", "schema_version",
            "permission_version", "query_hash", "validated_at"} <= validations
    assert not validations & {"sql", "exact_sql", "generated_sql"}
    events = {c["name"] for c in inspector.get_columns("sql_security_events")}
    assert not events & {"sql", "exact_sql", "generated_sql", "credential", "headers"}
    checks = {c["name"] for c in inspector.get_check_constraints("sql_security_validations")}
    assert "ck_sql_security_validations_approved_matches_status" in checks
    with engine.connect() as connection:
        triggers = set(connection.execute(text("SELECT tgname FROM pg_trigger WHERE NOT tgisinternal")).scalars())
        assert {"trg_sql_security_validations_append_only", "trg_sql_execution_approvals_guard"} <= triggers
        assert set(connection.execute(text("SELECT key FROM permissions WHERE key LIKE 'ai.sql.%'")).scalars()) == {
            "ai.sql.generate", "ai.sql.validate", "ai.sql.security.audit", "ai.sql.execute", "ai.sql.execution.read_all",
            "ai.sql.result.export",
        }


def _assert_query_execution_structure(engine: Engine) -> None:
    inspector = inspect(engine)
    records = {c["name"] for c in inspector.get_columns("sql_execution_records")}
    assert {"approval_id", "generation_id", "user_id", "connector_id", "schema_source_id", "schema_version",
            "query_hash", "execution_status", "started_at", "completed_at", "duration_ms", "rows_returned",
            "response_size_bytes", "error_category", "created_at", "execution_reference"} <= records
    # Audit and execution records never hold SQL text or result values.
    assert not records & {"sql", "exact_sql", "rows", "result", "credential", "headers"}
    events = {c["name"] for c in inspector.get_columns("sql_execution_events")}
    assert not events & {"sql", "exact_sql", "rows", "result", "credential", "headers"}
    metadata = {c["name"] for c in inspector.get_columns("sql_query_result_metadata")}
    assert {"execution_id", "columns", "row_count", "rows_received", "truncated", "created_at"} <= metadata
    assert not metadata & {"rows"}
    indexes = {i["name"]: i for i in inspector.get_indexes("sql_execution_records")}
    assert indexes["ix_sql_execution_records_one_dispatch_per_approval"]["unique"]
    with engine.connect() as connection:
        triggers = set(connection.execute(text("SELECT tgname FROM pg_trigger WHERE NOT tgisinternal")).scalars())
        assert {"trg_sql_execution_records_guard", "trg_sql_execution_events_append_only"} <= triggers


def _assert_answer_structure(engine: Engine) -> None:
    inspector = inspect(engine)
    records = {c["name"] for c in inspector.get_columns("ai_answer_records")}
    assert {"execution_id", "generation_id", "intent_id", "user_id", "regenerated_from_id", "answer_status",
            "validation_status", "confidence", "answer_content", "result_hash", "query_hash", "row_count", "truncated",
            "provider", "model_name", "prompt_version", "generation_attempts", "latency_ms", "validated_findings",
            "rejected_claims", "corrected_claims", "validation_issues", "error_category", "created_at"} <= records
    # The answer is kept; the prompt, the model's raw reply, SQL and result rows are not.
    assert not records & {"prompt", "messages", "raw_response", "response", "sql", "exact_sql", "rows", "result", "credential"}
    events = {c["name"] for c in inspector.get_columns("ai_answer_events")}
    assert not events & {"prompt", "messages", "response", "sql", "rows", "result", "answer_content", "credential"}
    with engine.connect() as connection:
        triggers = set(connection.execute(text("SELECT tgname FROM pg_trigger WHERE NOT tgisinternal")).scalars())
        assert {"trg_ai_answer_records_immutable", "trg_ai_answer_events_append_only"} <= triggers
        assert connection.execute(text("SELECT count(*) FROM ai_answer_records")).scalar_one() == 0


def _assert_visualization_structure(engine: Engine) -> None:
    inspector = inspect(engine)
    saved = {c["name"] for c in inspector.get_columns("ai_visualizations")}
    assert {"execution_id", "user_id", "answer_id", "chart_type", "title", "config", "created_at", "updated_at"} <= saved
    # A saved visualization is a presentation configuration only: no rows, SQL or credentials.
    assert not saved & {"rows", "result", "sql", "exact_sql", "credential", "headers"}
    events = {c["name"] for c in inspector.get_columns("ai_visualization_events")}
    assert not events & {"rows", "result", "sql", "exact_sql", "config", "credential"}
    with engine.connect() as connection:
        triggers = set(connection.execute(text("SELECT tgname FROM pg_trigger WHERE NOT tgisinternal")).scalars())
        assert {"trg_ai_visualizations_fixed_references", "trg_ai_visualization_events_append_only"} <= triggers
        assert connection.execute(text("SELECT count(*) FROM ai_visualizations")).scalar_one() == 0


def _assert_export_structure(engine: Engine) -> None:
    inspector = inspect(engine)
    jobs = {c["name"] for c in inspector.get_columns("export_jobs")}
    assert {"user_id", "source_type", "export_format", "execution_id", "status", "file_key", "file_sha256",
            "expires_at", "download_count"} <= jobs
    # A job records metadata only: no rows, SQL, file paths or credentials.
    assert not jobs & {"rows", "result", "sql", "exact_sql", "file_path", "path", "credential", "headers"}
    events = {c["name"] for c in inspector.get_columns("export_events")}
    assert not events & {"rows", "result", "sql", "exact_sql", "file_path", "credential"}
    with engine.connect() as connection:
        triggers = set(connection.execute(text("SELECT tgname FROM pg_trigger WHERE NOT tgisinternal")).scalars())
        assert {"trg_export_jobs_fixed_references", "trg_export_events_append_only"} <= triggers
        assert connection.execute(text("SELECT count(*) FROM export_jobs")).scalar_one() == 0


def _assert_admin_structure(engine: Engine) -> None:
    inspector = inspect(engine)
    events = {c["name"] for c in inspector.get_columns("admin_audit_events")}
    assert {"event_type", "actor_user_id", "resource_type", "resource_id", "outcome", "details"} <= events
    assert not events & {"value", "secret", "api_key", "password", "token", "sql"}
    secrets = {c["name"] for c in inspector.get_columns("installation_secrets")}
    # Ciphertext only: no column can hold a plaintext secret.
    assert secrets == {"id", "key", "ciphertext", "updated_by", "created_at", "updated_at"}
    assert {i["name"] for i in inspector.get_indexes("sql_execution_records")} >= {"ix_sql_execution_records_created_at"}
    assert {i["name"] for i in inspector.get_indexes("export_jobs")} >= {"ix_export_jobs_created_at"}
    with engine.connect() as connection:
        triggers = set(connection.execute(text("SELECT tgname FROM pg_trigger WHERE NOT tgisinternal")).scalars())
        for table in ("auth_events", "rbac_audit_events", "connector_audit_events", "export_events",
                      "sql_execution_events", "admin_audit_events"):
            assert f"trg_{table}_protect_delete" in triggers
        assert "trg_auth_events_protect_update" in triggers


def _assert_chat_structure(engine: Engine) -> None:
    inspector = inspect(engine)
    messages = {i["name"] for i in inspector.get_indexes("chat_messages")}
    assert {"uq_chat_messages_session_client_id", "uq_chat_messages_one_active_per_session",
            "ix_chat_messages_content_fts"} <= messages
    events = {c["name"] for c in inspector.get_columns("chat_events")}
    assert not events & {"content", "question", "answer", "sql", "prompt", "rows"}
    with engine.connect() as connection:
        triggers = set(connection.execute(text("SELECT tgname FROM pg_trigger WHERE NOT tgisinternal")).scalars())
        assert {"trg_chat_events_protect_delete", "trg_chat_events_protect_update"} <= triggers
        assert connection.execute(text(
            "SELECT count(*) FROM role_permissions rp JOIN permissions p ON p.id = rp.permission_id "
            "JOIN roles r ON r.id = rp.role_id WHERE p.key = 'ai.chat.use' AND r.key = 'administrator'")).scalar_one() == 1


# --- Module 18: migration status and the migration lock ------------------------------------------------------------


def test_migration_status_distinguishes_pending_current_and_newer_schemas(
    empty_database: str, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    from app.cli import operations

    monkeypatch.setattr(operations, "_sync_database_url", lambda: empty_database)

    empty = operations.read_migration_state(empty_database)
    assert empty.current == () and empty.known and not empty.up_to_date
    assert operations.migration_status() == operations.MigrationExit.PENDING

    command.upgrade(alembic_config(empty_database), "head")
    assert operations.read_migration_state(empty_database).up_to_date
    assert operations.migration_status() == operations.MigrationExit.CURRENT

    # A schema written by a newer release: this release must refuse to run on it.
    engine = create_engine(empty_database)
    try:
        with engine.begin() as connection:
            connection.execute(text("UPDATE alembic_version SET version_num = '9999'"))
    finally:
        engine.dispose()
    assert not operations.read_migration_state(empty_database).known
    assert operations.migration_status() == operations.MigrationExit.UNKNOWN_REVISION
    output = capsys.readouterr()
    assert "newer OpsPilot release" in output.err
    assert make_url(empty_database).password not in output.out + output.err


def test_concurrent_migration_runs_wait_for_the_lock(empty_database: str) -> None:
    import re
    import threading

    env_source = (BACKEND_DIR / "migrations" / "env.py").read_text(encoding="utf-8")
    match = re.search(r"_MIGRATION_LOCK_KEY = ([0-9_]+)", env_source)
    assert match is not None
    key = int(match.group(1).replace("_", ""))

    holder = create_engine(empty_database)
    errors: list[BaseException] = []

    def migrate() -> None:
        try:
            command.upgrade(alembic_config(empty_database), "head")
        except BaseException as exc:  # pragma: no cover - reported below
            errors.append(exc)

    try:
        with holder.connect() as connection:
            connection.execute(text("SELECT pg_advisory_lock(:key)"), {"key": key})
            runner = threading.Thread(target=migrate, daemon=True)
            runner.start()
            runner.join(timeout=2)
            assert runner.is_alive(), "the migration must wait while another run holds the lock"
            inspector_engine = create_engine(empty_database)
            try:
                assert "users" not in _tables(inspector_engine)
            finally:
                inspector_engine.dispose()
            connection.execute(text("SELECT pg_advisory_unlock(:key)"), {"key": key})
        runner.join(timeout=60)
        assert not runner.is_alive() and not errors
    finally:
        holder.dispose()
    engine = create_engine(empty_database)
    try:
        assert "users" in _tables(engine)
    finally:
        engine.dispose()
