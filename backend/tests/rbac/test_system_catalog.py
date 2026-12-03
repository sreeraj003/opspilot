"""Built-in system permissions: code, migration seed and repair stay in step."""

import pytest

from app.authorization.system_catalog import ensure_system_rbac
from app.core.authorization import (
    ADMINISTRATOR_ONLY_PERMISSIONS,
    DELEGABLE_SYSTEM_PERMISSIONS,
    LEGACY_PERMISSION_KEYS,
    SYSTEM_PERMISSIONS,
    Permission,
    system_codes,
)
from tests.rbac.conftest import Rbac

pytestmark = pytest.mark.postgres


def _sync(rbac: Rbac) -> int:
    async def run() -> int:
        async with rbac.client.app.state.database.session() as session:  # type: ignore[attr-defined]
            return await ensure_system_rbac(session)

    return rbac.api.run(run)


def test_every_route_permission_is_classified() -> None:
    assert DELEGABLE_SYSTEM_PERMISSIONS | ADMINISTRATOR_ONLY_PERMISSIONS == {d.key for d in SYSTEM_PERMISSIONS}
    assert not DELEGABLE_SYSTEM_PERMISSIONS & ADMINISTRATOR_ONLY_PERMISSIONS
    # Every code a route checks is granted by some simple permission.
    assert set().union(*(d.grants for d in SYSTEM_PERMISSIONS)) == set(Permission)
    assert set(LEGACY_PERMISSION_KEYS) == {p.value for p in Permission}
    # Anything that changes users, settings, roles, permissions or assignments is administrator-only.
    admin_only = set().union(*(system_codes(k) for k in ADMINISTRATOR_ONLY_PERMISSIONS))
    delegable = set().union(*(system_codes(k) for k in DELEGABLE_SYSTEM_PERMISSIONS))
    for code in ("users:manage", "settings:manage", "roles:manage", "permissions:manage", "access:assign"):
        assert Permission(code) in admin_only and Permission(code) not in delegable


def test_the_simple_permissions_are_few_and_grouped() -> None:
    assert [d.key for d in SYSTEM_PERMISSIONS] == [
        "chat", "sql.view", "results.export", "data_sources.view", "data_sources.manage", "monitoring.view",
        "administration.view", "administration.manage",
    ]
    # Chat covers every step of a question, so nobody is denied halfway through.
    assert {"ai.question.understand", "ai.sql.generate", "ai.sql.validate", "ai.sql.execute", "ai.answer.generate",
            "ai.visualization.use", "ai.chat.use"} <= {c.value for c in system_codes("chat")}


def test_seeded_rows_match_the_code(rbac: Rbac) -> None:
    assert _sync(rbac) == 0


def test_sync_repairs_a_damaged_installation(rbac: Rbac) -> None:
    rbac.api.sql(
        "DELETE FROM role_permissions WHERE permission_id = (SELECT id FROM permissions WHERE key = 'chat')"
    )
    rbac.api.sql("UPDATE roles SET is_active = false WHERE key = 'administrator'")
    assert _sync(rbac) == 2
    assert _sync(rbac) == 0
    admin = next(r for r in rbac.ok(rbac.get("/roles?search=administrator"))["items"])
    assert admin["is_active"] and admin["permission_count"] == len(SYSTEM_PERMISSIONS)
