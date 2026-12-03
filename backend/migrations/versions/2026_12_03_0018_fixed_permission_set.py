"""fixed permission set

Revision ID: 0018
Revises: 0017
Create Date: 2026-12-03 12:00:00

Permissions are now a fixed, built-in set that administrators pick from. There
are no custom permissions any more, and nobody manages table or column access
by hand: the Chat permission reaches every active table of every active
registered schema on its own (columns marked sensitive are left out).

Upgrade:

* Revokes every assignment of a custom (non-system) permission, to roles and
  to users directly, and soft-deletes those permissions. Rows are kept as
  history.
* Updates the Chat permission's description.
* Increments the authorization revision so cached access is recomputed.

Built-in permissions, roles and role/user assignments of built-in permissions
are untouched, so everyone keeps Chat, View SQL, Export results and so on.

Downgrade restores the custom permissions and the assignments this migration
revoked, and the old Chat description.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = '0018'
down_revision: str | Sequence[str] | None = '0017'
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_CHAT_DESCRIPTION = (
    "Ask questions in chat and get answers, tables and charts from every connected data source. "
    "Columns marked sensitive are never used."
)
_OLD_CHAT_DESCRIPTION = (
    "Ask questions in chat and get answers, tables and charts. Only data the user's data permissions allow is used."
)


def upgrade() -> None:
    custom = "SELECT id FROM permissions WHERE NOT is_system AND deleted_at IS NULL"
    # now() is the transaction start time, so every row below shares one timestamp (used by downgrade).
    op.execute(f"UPDATE role_permissions SET revoked_at = now() WHERE revoked_at IS NULL AND permission_id IN ({custom})")
    op.execute(f"UPDATE user_permissions SET revoked_at = now() WHERE revoked_at IS NULL AND permission_id IN ({custom})")
    op.execute("UPDATE permissions SET deleted_at = now(), updated_at = now() WHERE NOT is_system AND deleted_at IS NULL")
    op.get_bind().execute(
        sa.text("UPDATE permissions SET description = :d, updated_at = now() "
                "WHERE key = 'chat' AND is_system AND deleted_at IS NULL"),
        {"d": _CHAT_DESCRIPTION},
    )
    op.execute("UPDATE authorization_state SET revision = revision + 1, updated_at = now() WHERE id = 1")


def downgrade() -> None:
    bind = op.get_bind()
    moment = bind.execute(sa.text("SELECT max(deleted_at) FROM permissions WHERE NOT is_system")).scalar()
    if moment is not None:
        retired = "SELECT id FROM permissions WHERE NOT is_system AND deleted_at = :moment"
        for table, pair in (("role_permissions", "role_id"), ("user_permissions", "user_id")):
            bind.execute(
                sa.text(
                    f"UPDATE {table} t SET revoked_at = NULL, revoked_by = NULL "
                    f"WHERE permission_id IN ({retired}) AND revoked_at = :moment "
                    f"AND NOT EXISTS (SELECT 1 FROM {table} u WHERE u.{pair} = t.{pair} "
                    f"AND u.permission_id = t.permission_id AND u.revoked_at IS NULL)"
                ),
                {"moment": moment},
            )
        bind.execute(
            sa.text(
                "UPDATE permissions p SET deleted_at = NULL, updated_at = now() "
                "WHERE NOT p.is_system AND p.deleted_at = :moment "
                "AND NOT EXISTS (SELECT 1 FROM permissions q WHERE q.key = p.key AND q.deleted_at IS NULL)"
            ),
            {"moment": moment},
        )
    bind.execute(
        sa.text("UPDATE permissions SET description = :d, updated_at = now() "
                "WHERE key = 'chat' AND is_system AND deleted_at IS NULL"),
        {"d": _OLD_CHAT_DESCRIPTION},
    )
    op.execute("UPDATE authorization_state SET revision = revision + 1, updated_at = now() WHERE id = 1")
