"""simplify system permissions

Revision ID: 0017
Revises: 0016
Create Date: 2026-12-03 06:00:00

Administrators used to assign 43 fine-grained system permissions (ask
questions, generate SQL, validate SQL, run SQL, ...), and a user missing any one
of them got "access denied" halfway through a question. They now assign eight
simple permissions grouped by use case. Each one grants a fixed set of the old
codes (``app.core.authorization.SYSTEM_PERMISSIONS``), which routes still check.

Upgrade:

* Adds the eight simple system permissions (literal copy below) and grants all
  of them to the protected ``administrator`` role.
* Every role, and every user's direct permissions, get the simple permission
  that covers what they held: for example a role with ``ai.sql.execute`` gets
  ``chat``. "View SQL" goes to holders of a data permission that allowed SQL
  viewing; "Export results" to holders of ``ai.sql.result.export`` and a data
  permission that allowed export (both were needed before). A direct deny of an
  old permission becomes a deny of the simple permission that covers it.
* Revokes the old assignments (kept as history) and soft-deletes the old
  permissions.
* Adds ``permissions.schema_source_id``: the data source (imported schema) a
  data permission's tables come from, so it can be shown and changed later.
* Increments the authorization revision so cached access is recomputed.

Data permissions (tables, columns, row filters, deny rules) are untouched.

Downgrade restores the old permissions, gives every holder of a simple
permission all the old permissions it covered, removes the simple permissions
and drops the column.
"""

from collections.abc import Sequence
from typing import Any

import sqlalchemy as sa
from alembic import op

revision: str = '0017'
down_revision: str | Sequence[str] | None = '0016'
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_CHAT = [
    'ai.chat.use', 'ai.question.understand', 'ai.question.preview', 'ai.sql.generate', 'ai.sql.validate',
    'ai.sql.execute', 'ai.answer.generate', 'ai.visualization.use', 'business_term.read',
]
_DATA_VIEW = ['schema.read', 'schema.export', 'connector.read', 'business_term.read']
_DATA_MANAGE = _DATA_VIEW + [
    'schema.create', 'schema.update', 'schema.delete', 'schema.import', 'schema.relationship.manage',
    'connector.create', 'connector.update', 'connector.delete', 'connector.test', 'connector.activate',
    'business_term.manage',
]
_MONITORING = ['ai.provider.read', 'ai.provider.test', 'ai.usage.read', 'audit.read', 'usage.read']
_ADMIN_VIEW = ['users:read', 'roles:read', 'permissions:read', 'settings:read', 'access:review']
_ADMIN_MANAGE = _ADMIN_VIEW + [
    'users:manage', 'roles:manage', 'permissions:manage', 'settings:manage', 'access:assign', 'audit.manage',
    'ai.sql.security.audit', 'ai.sql.execution.read_all',
]

# Literal copy of app.core.authorization.SYSTEM_PERMISSIONS at revision 0017:
# (key, name, description, old permissions it covers).
_SIMPLE: list[tuple[str, str, str, list[str]]] = [
    ('chat', 'Chat',
     "Ask questions in chat and get answers, tables and charts. Only data the user's data permissions allow is used.",
     _CHAT),
    ('sql.view', 'View SQL', 'See the SQL query behind each answer.', []),
    ('results.export', 'Export results', 'Download answers and results as CSV, Excel or PDF.',
     ['ai.sql.result.export']),
    ('data_sources.view', 'View data sources',
     'See imported schemas, connectors (never their credentials) and business terms.', _DATA_VIEW),
    ('data_sources.manage', 'Manage data sources',
     'Import and edit schemas, set up and test connectors, and edit business terms.', _DATA_MANAGE),
    ('monitoring.view', 'View monitoring',
     "See the audit log, usage, and the AI provider's status, and run its test.", _MONITORING),
    ('administration.view', 'View users and access',
     'See users, roles, permissions and settings, and check what a user can access.', _ADMIN_VIEW),
    ('administration.manage', 'Administer OpsPilot',
     'Manage users, roles, permissions and settings. Only the Administrator role has this.', _ADMIN_MANAGE),
]
_SIMPLE_KEYS = [key for key, _, _, _ in _SIMPLE]
_LEGACY_KEYS = sorted({old for _, _, _, olds in _SIMPLE for old in olds})
# Which simple permission an old one turns into: the narrowest that covers it.
_UPGRADE: dict[str, str] = {}
for _key, _, _, _olds in _SIMPLE:
    for _old in _olds:
        _UPGRADE.setdefault(_old, _key)


def _in(keys: Sequence[str]) -> str:
    return ", ".join(f"'{k}'" for k in keys)


def _bundles(held: list[dict[str, Any]]) -> set[str]:
    """Simple permissions for a set of held permissions (rows of key/resource_type/policy)."""
    keys = {h['key'] for h in held}
    data_allows = [h['policy'] or {} for h in held if h['resource_type'] != 'system'
                   and (h['policy'] or {}).get('effect', 'allow') == 'allow']
    result = {_UPGRADE[k] for k in keys if k in _UPGRADE and k != 'ai.sql.result.export'}
    if any(p.get('allow_sql_view') for p in data_allows):
        result.add('sql.view')
    if 'ai.sql.result.export' in keys and any(p.get('allow_export') for p in data_allows):
        result.add('results.export')
    return result


def upgrade() -> None:
    op.add_column('permissions', sa.Column('schema_source_id', sa.Uuid(), nullable=True))
    op.create_foreign_key(op.f('fk_permissions_schema_source_id_schema_sources'), 'permissions', 'schema_sources',
                          ['schema_source_id'], ['id'], ondelete='SET NULL')
    op.create_index(op.f('ix_permissions_schema_source_id'), 'permissions', ['schema_source_id'], unique=False)

    conn = op.get_bind()
    insert = sa.text(
        "INSERT INTO permissions (key, name, description, resource_type, action, policy_definition, is_system) "
        "SELECT CAST(:key AS varchar), :name, :description, 'system', CAST(:key AS varchar), '{\"version\": 1, \"effect\": \"allow\"}'::jsonb, true "
        "WHERE NOT EXISTS (SELECT 1 FROM permissions WHERE key = CAST(:key AS varchar) AND deleted_at IS NULL)"
    )
    for key, name, description, _ in _SIMPLE:
        conn.execute(insert, {"key": key, "name": name, "description": description})
    ids = dict(conn.execute(sa.text(
        f"SELECT key, id FROM permissions WHERE key IN ({_in(_SIMPLE_KEYS)}) AND deleted_at IS NULL")).all())

    # What every live role holds today.
    role_held: dict[Any, list[dict[str, Any]]] = {}
    for role_id, key, resource_type, policy in conn.execute(sa.text(
        "SELECT rp.role_id, p.key, p.resource_type, p.policy_definition FROM role_permissions rp "
        "JOIN permissions p ON p.id = rp.permission_id JOIN roles r ON r.id = rp.role_id "
        "WHERE rp.revoked_at IS NULL AND p.deleted_at IS NULL AND r.deleted_at IS NULL"
    )).all():
        role_held.setdefault(role_id, []).append({'key': key, 'resource_type': resource_type, 'policy': policy})
    role_bundles = {role_id: _bundles(held) for role_id, held in role_held.items()}
    for role_id in conn.execute(sa.text(
            "SELECT id FROM roles WHERE key = 'administrator' AND is_system AND deleted_at IS NULL")).scalars():
        role_bundles[role_id] = set(_SIMPLE_KEYS)
    grant_role = sa.text(
        "INSERT INTO role_permissions (role_id, permission_id) SELECT CAST(:role_id AS uuid), CAST(:permission_id AS uuid) "
        "WHERE NOT EXISTS (SELECT 1 FROM role_permissions WHERE role_id = :role_id "
        "AND permission_id = :permission_id AND revoked_at IS NULL)"
    )
    for role_id, bundles in role_bundles.items():
        for key in sorted(bundles):
            conn.execute(grant_role, {"role_id": role_id, "permission_id": ids[key]})

    # Users' direct permissions. A direct grant is only added for what their roles do not already give.
    user_roles: dict[Any, set[Any]] = {}
    for user_id, role_id in conn.execute(sa.text(
            "SELECT user_id, role_id FROM user_roles WHERE revoked_at IS NULL")).all():
        user_roles.setdefault(user_id, set()).add(role_id)
    direct: dict[Any, list[dict[str, Any]]] = {}
    for user_id, key, resource_type, policy, kind, expires_at in conn.execute(sa.text(
        "SELECT up.user_id, p.key, p.resource_type, p.policy_definition, up.assignment_type, up.expires_at "
        "FROM user_permissions up JOIN permissions p ON p.id = up.permission_id "
        "WHERE up.revoked_at IS NULL AND p.deleted_at IS NULL"
    )).all():
        direct.setdefault(user_id, []).append(
            {'key': key, 'resource_type': resource_type, 'policy': policy, 'kind': kind, 'expires_at': expires_at})
    add_direct = sa.text(
        "INSERT INTO user_permissions (user_id, permission_id, assignment_type, expires_at) "
        "VALUES (:user_id, :permission_id, :kind, :expires_at)"
    )
    for user_id, rows in direct.items():
        denied: dict[str, Any] = {}
        for row in rows:
            if row['kind'] == 'deny' and row['key'] in _UPGRADE:
                bundle = _UPGRADE[row['key']]
                denied[bundle] = _latest(denied.get(bundle, 'unset'), row['expires_at'])
        grants = [r for r in rows if r['kind'] == 'grant']
        via_roles = [h for role_id in user_roles.get(user_id, ()) for h in role_held.get(role_id, [])]
        needed = _bundles(grants + via_roles)
        needed -= set().union(*(role_bundles.get(r, set()) for r in user_roles.get(user_id, ())))
        needed -= set(denied)
        needed.discard('administration.manage')  # administrator-only: never granted directly
        for key in sorted(needed):
            expiry = 'unset'
            for row in grants:
                if _UPGRADE.get(row['key']) == key or row['resource_type'] != 'system':
                    expiry = _latest(expiry, row['expires_at'])
            conn.execute(add_direct, {"user_id": user_id, "permission_id": ids[key], "kind": "grant",
                                      "expires_at": None if expiry == 'unset' else expiry})
        for key, expiry in sorted(denied.items()):
            conn.execute(add_direct, {"user_id": user_id, "permission_id": ids[key], "kind": "deny",
                                      "expires_at": None if expiry == 'unset' else expiry})

    legacy = _in(_LEGACY_KEYS)
    op.execute(f"UPDATE role_permissions SET revoked_at = now() WHERE revoked_at IS NULL AND permission_id IN "
               f"(SELECT id FROM permissions WHERE key IN ({legacy}) AND is_system)")
    op.execute(f"UPDATE user_permissions SET revoked_at = now() WHERE revoked_at IS NULL AND permission_id IN "
               f"(SELECT id FROM permissions WHERE key IN ({legacy}) AND is_system)")
    op.execute(f"UPDATE permissions SET deleted_at = now(), updated_at = now() "
               f"WHERE key IN ({legacy}) AND is_system AND deleted_at IS NULL")
    op.execute("UPDATE authorization_state SET revision = revision + 1, updated_at = now() WHERE id = 1")


def _latest(current: Any, expires_at: Any) -> Any:
    """Latest expiry, where None means "never" and 'unset' means nothing seen yet."""
    if current == 'unset':
        return expires_at
    if current is None or expires_at is None:
        return None
    return max(current, expires_at)


def downgrade() -> None:
    conn = op.get_bind()
    legacy = _in(_LEGACY_KEYS)
    # Bring the old permissions back (the newest soft-deleted row of each key).
    op.execute(
        f"UPDATE permissions p SET deleted_at = NULL, updated_at = now() WHERE p.id IN ("
        f"SELECT DISTINCT ON (key) id FROM permissions WHERE key IN ({legacy}) AND is_system "
        f"AND deleted_at IS NOT NULL ORDER BY key, deleted_at DESC) "
        f"AND NOT EXISTS (SELECT 1 FROM permissions q WHERE q.key = p.key AND q.deleted_at IS NULL)"
    )
    old_ids = dict(conn.execute(sa.text(
        f"SELECT key, id FROM permissions WHERE key IN ({legacy}) AND deleted_at IS NULL")).all())
    covers = {key: olds for key, _, _, olds in _SIMPLE}
    old_in = _in([str(i) for i in old_ids.values()]) if old_ids else "NULL"
    simple_in = _in(_SIMPLE_KEYS)
    for table, pair in (("role_permissions", "role_id"), ("user_permissions", "user_id")):
        # Assignments this migration revoked share one timestamp (the latest revocation of an old
        # permission, since nothing can revoke them later): give them back exactly as they were.
        moment = conn.execute(sa.text(
            f"SELECT max(revoked_at) FROM {table} WHERE permission_id IN ({old_in})")).scalar()
        if moment is not None:
            conn.execute(sa.text(
                f"UPDATE {table} t SET revoked_at = NULL, revoked_by = NULL WHERE permission_id IN ({old_in}) "
                f"AND revoked_at = :moment AND NOT EXISTS (SELECT 1 FROM {table} u WHERE u.{pair} = t.{pair} "
                f"AND u.permission_id = t.permission_id AND u.revoked_at IS NULL)"), {"moment": moment})
        # Simple permissions assigned after the upgrade become the old permissions they cover.
        extra = "AND t.assignment_type IS NOT NULL " if table == "user_permissions" else ""
        kind = "t.assignment_type, t.expires_at" if table == "user_permissions" else "NULL, NULL"
        rows = conn.execute(sa.text(
            f"SELECT t.{pair}, p.key, {kind} FROM {table} t JOIN permissions p ON p.id = t.permission_id "
            f"WHERE t.revoked_at IS NULL AND p.key IN ({simple_in}) AND p.is_system {extra}"
            f"AND (CAST(:moment AS timestamptz) IS NULL OR t.assigned_at > :moment)"), {"moment": moment}).all()
        for holder, key, assignment_type, expires_at in rows:
            for old in covers[key]:
                if old not in old_ids:
                    continue
                exists = conn.execute(sa.text(
                    f"SELECT 1 FROM {table} WHERE {pair} = :holder AND permission_id = :pid AND revoked_at IS NULL"),
                    {"holder": holder, "pid": old_ids[old]}).first()
                if exists:
                    continue
                if table == "role_permissions":
                    conn.execute(sa.text("INSERT INTO role_permissions (role_id, permission_id) VALUES (:holder, :pid)"),
                                 {"holder": holder, "pid": old_ids[old]})
                else:
                    conn.execute(sa.text(
                        "INSERT INTO user_permissions (user_id, permission_id, assignment_type, expires_at) "
                        "VALUES (:holder, :pid, :kind, :expires_at)"),
                        {"holder": holder, "pid": old_ids[old], "kind": assignment_type, "expires_at": expires_at})
    op.execute(f"DELETE FROM permissions WHERE key IN ({_in(_SIMPLE_KEYS)}) AND is_system")  # assignments cascade
    op.execute("UPDATE authorization_state SET revision = revision + 1, updated_at = now() WHERE id = 1")
    op.drop_index(op.f('ix_permissions_schema_source_id'), table_name='permissions')
    op.drop_constraint(op.f('fk_permissions_schema_source_id_schema_sources'), 'permissions', type_='foreignkey')
    op.drop_column('permissions', 'schema_source_id')
