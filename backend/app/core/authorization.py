"""Administrative (system) permissions and the authorization-policy contract.

Routes never inspect ``is_superuser`` or roles themselves. They declare the
system permission they need with ``require_permission(Permission.X)`` (see
``app.api.deps``) and the active ``AuthorizationPolicy`` decides.

Module 03 introduced this contract with ``BootstrapAuthorizationPolicy``
(installation administrator: everything; everyone else: nothing). Module 04
plugs in the database-driven engine (``app.authorization.engine``): system
permissions are rows in the ``permissions`` table, granted through roles.

Routes check fine-grained ``Permission`` codes, but administrators never see
those: they assign a handful of simple permissions grouped by use case
(``SYSTEM_PERMISSIONS``: Chat, View SQL, Export results, data sources,
monitoring, administration). Each simple permission grants a fixed set of
codes; the engine expands them. Business permissions (what data a user may query) are created
by administrators at run time and never appear here.

Delegation model
----------------
* ``delegable`` system permissions (read-only views) may be added to any
  custom role, so an administrator can let, say, an auditor read the user list.
* Every other system permission is *administrator-only*: it is held through
  the protected ``administrator`` system role (or by the installation
  administrator account) and can never be assigned to a custom role or
  directly to a user. This is the "controlled administrative policy": only
  administrators can change users, roles, permissions or assignments.
"""

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from app.models.user import User

ADMINISTRATOR_ROLE_KEY = "administrator"
SYSTEM_RESOURCE_TYPE = "system"


class Permission(StrEnum):
    USERS_READ = "users:read"
    USERS_MANAGE = "users:manage"
    SETTINGS_READ = "settings:read"
    SETTINGS_MANAGE = "settings:manage"
    ROLES_READ = "roles:read"
    ROLES_MANAGE = "roles:manage"
    PERMISSIONS_READ = "permissions:read"
    PERMISSIONS_MANAGE = "permissions:manage"
    ACCESS_REVIEW = "access:review"
    ACCESS_ASSIGN = "access:assign"
    # Module 06: schema registry. Named as the module specification names them.
    SCHEMA_READ = "schema.read"
    SCHEMA_CREATE = "schema.create"
    SCHEMA_UPDATE = "schema.update"
    SCHEMA_DELETE = "schema.delete"
    SCHEMA_IMPORT = "schema.import"
    SCHEMA_EXPORT = "schema.export"
    SCHEMA_RELATIONSHIP_MANAGE = "schema.relationship.manage"
    # Module 07: external GET API connectors.
    CONNECTOR_READ = "connector.read"
    CONNECTOR_CREATE = "connector.create"
    CONNECTOR_UPDATE = "connector.update"
    CONNECTOR_DELETE = "connector.delete"
    CONNECTOR_TEST = "connector.test"
    CONNECTOR_ACTIVATE = "connector.activate"
    # Module 08: AI provider administration.
    AI_PROVIDER_READ = "ai.provider.read"
    AI_PROVIDER_TEST = "ai.provider.test"
    AI_USAGE_READ = "ai.usage.read"
    # Module 09: question understanding and business terminology.
    AI_QUESTION_UNDERSTAND = "ai.question.understand"
    AI_QUESTION_PREVIEW = "ai.question.preview"
    BUSINESS_TERM_READ = "business_term.read"
    BUSINESS_TERM_MANAGE = "business_term.manage"
    # Module 10: SQL generation (untrusted candidate SQL; never executed by this module).
    AI_SQL_GENERATE = "ai.sql.generate"
    AI_SQL_VALIDATE = "ai.sql.validate"
    AI_SQL_SECURITY_AUDIT = "ai.sql.security.audit"
    # Module 12: execution of guard-approved SQL and its results.
    AI_SQL_EXECUTE = "ai.sql.execute"
    AI_SQL_EXECUTION_READ_ALL = "ai.sql.execution.read_all"
    AI_SQL_RESULT_EXPORT = "ai.sql.result.export"
    # Module 13: business answers generated from own execution results.
    AI_ANSWER_GENERATE = "ai.answer.generate"
    # Module 15: visualizations of own execution results.
    AI_VISUALIZATION_USE = "ai.visualization.use"
    # Module 14: conversations (each message still needs the permissions of every pipeline step).
    AI_CHAT_USE = "ai.chat.use"
    # Module 17: audit log explorer, audit retention and usage monitoring.
    AUDIT_READ = "audit.read"
    AUDIT_MANAGE = "audit.manage"
    USAGE_READ = "usage.read"
    # Seeing the SQL text behind answers (the "View SQL" permission). Internal code only.
    AI_SQL_VIEW = "ai.sql.view"


class PermissionGroup(StrEnum):
    """Use cases the simple permissions are grouped by in the admin screens."""

    USE = "Use OpsPilot"
    DATA = "Data sources"
    MONITORING = "Monitoring"
    ADMINISTRATION = "Administration"


@dataclass(frozen=True, slots=True)
class SystemPermissionDefinition:
    """One simple permission an administrator assigns (``chat``, ``sql.view``, ...).

    Routes keep checking the fine-grained ``Permission`` codes; holding a simple
    permission grants every code in ``grants``.
    """

    key: str
    name: str
    description: str
    group: PermissionGroup
    delegable: bool
    grants: frozenset[Permission]


def _codes(*codes: Permission) -> frozenset[Permission]:
    return frozenset(codes)


_CHAT = _codes(
    Permission.AI_CHAT_USE,
    Permission.AI_QUESTION_UNDERSTAND,
    Permission.AI_QUESTION_PREVIEW,
    Permission.AI_SQL_GENERATE,
    Permission.AI_SQL_VALIDATE,
    Permission.AI_SQL_EXECUTE,
    Permission.AI_ANSWER_GENERATE,
    Permission.AI_VISUALIZATION_USE,
    Permission.BUSINESS_TERM_READ,
)
_DATA_VIEW = _codes(
    Permission.SCHEMA_READ, Permission.SCHEMA_EXPORT, Permission.CONNECTOR_READ, Permission.BUSINESS_TERM_READ
)
_DATA_MANAGE = _DATA_VIEW | _codes(
    Permission.SCHEMA_CREATE,
    Permission.SCHEMA_UPDATE,
    Permission.SCHEMA_DELETE,
    Permission.SCHEMA_IMPORT,
    Permission.SCHEMA_RELATIONSHIP_MANAGE,
    Permission.CONNECTOR_CREATE,
    Permission.CONNECTOR_UPDATE,
    Permission.CONNECTOR_DELETE,
    Permission.CONNECTOR_TEST,
    Permission.CONNECTOR_ACTIVATE,
    Permission.BUSINESS_TERM_MANAGE,
)
_MONITORING = _codes(
    Permission.AI_PROVIDER_READ,
    Permission.AI_PROVIDER_TEST,
    Permission.AI_USAGE_READ,
    Permission.AUDIT_READ,
    Permission.USAGE_READ,
)
_ADMIN_VIEW = _codes(
    Permission.USERS_READ,
    Permission.ROLES_READ,
    Permission.PERMISSIONS_READ,
    Permission.SETTINGS_READ,
    Permission.ACCESS_REVIEW,
)
_ADMIN_MANAGE = _ADMIN_VIEW | _codes(
    Permission.USERS_MANAGE,
    Permission.ROLES_MANAGE,
    Permission.PERMISSIONS_MANAGE,
    Permission.SETTINGS_MANAGE,
    Permission.ACCESS_ASSIGN,
    Permission.AUDIT_MANAGE,
    Permission.AI_SQL_SECURITY_AUDIT,
    Permission.AI_SQL_EXECUTION_READ_ALL,
)

# The fixed set of permissions administrators pick from. There are no custom permissions: each
# one manages what it needs internally. Chat reaches every active table of every active registered
# schema (columns marked sensitive are left out), see ``app.authorization.engine.with_chat_data``.
SYSTEM_PERMISSIONS: tuple[SystemPermissionDefinition, ...] = (
    SystemPermissionDefinition(
        "chat",
        "Chat",
        "Ask questions in chat and get answers, tables and charts from every connected data source. Columns marked sensitive are never used.",
        PermissionGroup.USE,
        True,
        _CHAT,
    ),
    SystemPermissionDefinition(
        "sql.view",
        "View SQL",
        "See the SQL query behind each answer.",
        PermissionGroup.USE,
        True,
        _codes(Permission.AI_SQL_VIEW),
    ),
    SystemPermissionDefinition(
        "results.export",
        "Export results",
        "Download answers and results as CSV, Excel or PDF.",
        PermissionGroup.USE,
        True,
        _codes(Permission.AI_SQL_RESULT_EXPORT),
    ),
    SystemPermissionDefinition(
        "data_sources.view",
        "View data sources",
        "See imported schemas, connectors (never their credentials) and business terms.",
        PermissionGroup.DATA,
        True,
        _DATA_VIEW,
    ),
    SystemPermissionDefinition(
        "data_sources.manage",
        "Manage data sources",
        "Import and edit schemas, set up and test connectors, and edit business terms.",
        PermissionGroup.DATA,
        True,
        _DATA_MANAGE,
    ),
    SystemPermissionDefinition(
        "monitoring.view",
        "View monitoring",
        "See the audit log, usage, and the AI provider's status, and run its test.",
        PermissionGroup.MONITORING,
        True,
        _MONITORING,
    ),
    SystemPermissionDefinition(
        "administration.view",
        "View users and access",
        "See users, roles, permissions and settings, and check what a user can access.",
        PermissionGroup.ADMINISTRATION,
        True,
        _ADMIN_VIEW,
    ),
    SystemPermissionDefinition(
        "administration.manage",
        "Administer OpsPilot",
        "Manage users, roles, permissions and settings. Only the Administrator role has this.",
        PermissionGroup.ADMINISTRATION,
        False,
        _ADMIN_MANAGE,
    ),
)

SYSTEM_PERMISSION_BY_KEY: dict[str, SystemPermissionDefinition] = {d.key: d for d in SYSTEM_PERMISSIONS}
DELEGABLE_SYSTEM_PERMISSIONS: frozenset[str] = frozenset(d.key for d in SYSTEM_PERMISSIONS if d.delegable)
ADMINISTRATOR_ONLY_PERMISSIONS: frozenset[str] = frozenset(d.key for d in SYSTEM_PERMISSIONS if not d.delegable)

# Before migration 0017 every fine-grained code was a permission of its own. Used to translate
# old keys (API clients, tests) to the simple permission that now grants them.
LEGACY_PERMISSION_KEYS: dict[str, str] = {}
for _definition in SYSTEM_PERMISSIONS:  # ordered narrowest first, so view wins over manage
    for _code in _definition.grants:
        LEGACY_PERMISSION_KEYS.setdefault(_code.value, _definition.key)


def system_codes(key: str) -> frozenset[Permission]:
    """The fine-grained codes a simple system permission grants (none for unknown keys)."""
    definition = SYSTEM_PERMISSION_BY_KEY.get(key)
    return definition.grants if definition else frozenset()


class AuthorizationPolicy(Protocol):
    """Decides which system permissions a user holds.

    Asynchronous because the Module 04 implementation reads the database.
    Implementations must deny by default and must deny inactive or deleted users.
    """

    async def permissions_for(self, user: User) -> frozenset[Permission]: ...

    async def is_allowed(self, user: User, permission: Permission) -> bool: ...


def is_live(user: User) -> bool:
    return user.is_active and user.deleted_at is None


class BootstrapAuthorizationPolicy:
    """Installation administrator: everything. Everyone else: nothing.

    Kept as the fallback when no database is configured (the engine needs one).
    """

    async def permissions_for(self, user: User) -> frozenset[Permission]:
        if user.is_superuser and is_live(user):
            return frozenset(Permission)
        return frozenset()

    async def is_allowed(self, user: User, permission: Permission) -> bool:
        return permission in await self.permissions_for(user)
