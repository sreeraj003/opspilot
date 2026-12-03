"""The Chat permission's built-in data access.

Permissions are a fixed set: nobody manages tables or columns by hand. Chat on
its own reaches every active table of every active registered schema, leaves
columns marked sensitive out, and follows schema changes at once.
"""

import uuid

import pytest

from tests.auth.conftest import api  # noqa: F401  (fixture)
from tests.schema_registry.conftest import Registry, registry  # noqa: F401  (fixture)

pytestmark = pytest.mark.postgres


def chat_user(registry: Registry, *keys: str) -> uuid.UUID:  # noqa: F811
    user_id, _ = registry.user("chatter")
    ids = [registry.system_permission_id(k) for k in ("chat", *keys)]
    registry.assign_role(user_id, registry.role_with(f"chat_{registry._users}", *ids))
    return user_id


def test_chat_alone_reaches_every_registered_table_without_sensitive_columns(registry: Registry) -> None:  # noqa: F811
    registry.imported_schema()
    user_id = chat_user(registry)

    context = registry.ai_context(user_id)
    assert context["allowed_tables"] == ["sales.customers", "sales.orders"]
    assert "sales.orders.*" in context["allowed_columns"]
    assert "sales.customers.email" not in context["allowed_columns"]  # marked sensitive
    assert {"sales.customers.id", "sales.customers.name"} <= set(context["allowed_columns"])
    assert context["sql_view_allowed"] is False and context["export_allowed"] is False

    read = registry.authorize(user_id, resource_type="database_data", action="view", tables=("sales.orders",),
                              columns=("sales.orders.total_amount",), operation="aggregate")
    assert read.allowed and read.matched_permissions == ("chat",) and read.row_filters == ()
    hidden = registry.authorize(user_id, resource_type="database_data", action="view", tables=("sales.customers",),
                                columns=("sales.customers.email",), operation="read")
    assert not hidden.allowed


def test_view_sql_and_export_add_to_chat_on_their_own(registry: Registry) -> None:  # noqa: F811
    registry.imported_schema()
    user_id = chat_user(registry, "sql.view", "results.export")
    context = registry.ai_context(user_id)
    assert context["sql_view_allowed"] is True and context["export_allowed"] is True
    decision = registry.authorize(user_id, resource_type="database_data", action="view", tables=("sales.orders",),
                                  operation="read", sql_view=True, export=True)
    assert decision.allowed


def test_chat_follows_schema_changes_at_once(registry: Registry) -> None:  # noqa: F811
    schema = registry.imported_schema()
    user_id = chat_user(registry)
    assert registry.ai_context(user_id)["allowed_tables"] == ["sales.customers", "sales.orders"]

    registry.create_table(schema["id"], "invoices", [{"column_name": "id", "data_type": "integer"}], schema_name="billing")
    assert "billing.invoices" in registry.ai_context(user_id)["allowed_tables"]

    registry.ok(registry.patch(f"/schemas/{schema['id']}", {"is_active": False}))
    assert registry.ai_context(user_id)["allowed_tables"] == []
    assert not registry.authorize(user_id, resource_type="database_data", action="view", tables=("sales.orders",)).allowed


def test_without_chat_there_is_no_data_access(registry: Registry) -> None:  # noqa: F811
    registry.imported_schema()
    user_id, _ = registry.user("viewer")
    registry.assign_role(user_id, registry.role_with("viewer", registry.system_permission_id("data_sources.view")))
    assert registry.ai_context(user_id)["allowed_tables"] == []

    chatter = chat_user(registry)
    registry.ok(registry.grant_direct(chatter, registry.system_permission_id("chat"), assignment_type="deny"), 201)
    assert registry.ai_context(chatter)["allowed_tables"] == []
    assert not registry.authorize(chatter, resource_type="database_data", action="view", tables=("sales.orders",)).allowed
