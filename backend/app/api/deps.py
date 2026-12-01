"""FastAPI dependency providers.

Routes depend on these providers instead of constructing services directly,
so tests can replace any of them through ``app.dependency_overrides``.
"""

import logging
from collections.abc import AsyncIterator, Awaitable, Callable
from typing import Annotated

from fastapi import Depends, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy.ext.asyncio import AsyncSession

from app.admin.audit.recorder import AdminAuditRecorder
from app.admin.settings.overrides import InstallationOverrides
from app.authorization.cache import AuthorizationCache
from app.authorization.engine import AuthorizationEngine, EngineAuthorizationPolicy
from app.authorization.policy import PolicyLimits
from app.core.authorization import AuthorizationPolicy, BootstrapAuthorizationPolicy, Permission
from app.core.config import Settings, get_settings
from app.core.exceptions import AuthenticationError, PermissionDeniedError, ServiceUnavailableError
from app.core.rate_limit import RateLimiter
from app.core.security import AccessTokenService
from app.database.session import Database
from app.connectors.adapters.execution import ConnectorExecutionAdapter
from app.connectors.adapters.http_client import ConnectorHttpClient
from app.services.application_settings_service import ApplicationSettingsService
from app.services.connector_service import ConnectorService
from app.services.auth_service import AuthService, ClientInfo, PasswordResetNotifier, Principal
from app.services.health_service import HealthService
from app.services.password_service import PasswordService
from app.schema_registry.catalog import RegistrySchemaCatalog
from app.schema_registry.validation import SchemaLimits
from app.services.rbac_service import RbacService
from app.services.schema_registry_service import SchemaRegistryService
from app.services.user_service import UserService

EnvironmentSettingsDep = Annotated[Settings, Depends(get_settings)]


def get_installation_overrides(request: Request) -> InstallationOverrides | None:
    return getattr(request.app.state, "installation_overrides", None)


async def get_effective_settings(request: Request, base: EnvironmentSettingsDep) -> Settings:
    """The environment settings with the administrator's stored overrides applied (Module 17).

    Overrides can only tighten environment limits (see ``app.admin.settings.fields``). Without a
    database, or before any override is saved, this is the environment settings object itself.
    """
    overrides = get_installation_overrides(request)
    if overrides is None:
        return base
    state = request.app.state
    return await overrides.effective(base, getattr(state, "database", None), getattr(state, "connector_cipher", None))


# Every route receives the effective settings. Use EnvironmentSettingsDep only where the
# environment values themselves are needed (Module 17 settings administration).
SettingsDep = Annotated[Settings, Depends(get_effective_settings)]


def get_database(request: Request) -> Database | None:
    return getattr(request.app.state, "database", None)


DatabaseDep = Annotated[Database | None, Depends(get_database)]


async def get_db_session(database: DatabaseDep) -> AsyncIterator[AsyncSession]:
    """A new session for this request only: rolled back on error, always closed.

    Services commit their own work through ``app.database.transaction``; anything
    left uncommitted when the request ends is discarded.
    """
    if database is None:
        raise ServiceUnavailableError("The application database is not configured.")
    async with database.session() as session:
        yield session


DbSessionDep = Annotated[AsyncSession, Depends(get_db_session)]


def get_health_service(settings: SettingsDep, database: DatabaseDep) -> HealthService:
    return HealthService(settings=settings, database=database)


HealthServiceDep = Annotated[HealthService, Depends(get_health_service)]


def get_application_settings_service(session: DbSessionDep) -> ApplicationSettingsService:
    return ApplicationSettingsService(session)


ApplicationSettingsServiceDep = Annotated[ApplicationSettingsService, Depends(get_application_settings_service)]


# --- authentication and authorization (Module 03) ---------------------------------------


def get_access_token_service(request: Request) -> AccessTokenService:
    return request.app.state.access_token_service


def get_password_service(request: Request) -> PasswordService:
    return request.app.state.password_service


def get_rate_limiter(request: Request) -> RateLimiter:
    return request.app.state.rate_limiter


def get_password_reset_notifier(request: Request) -> PasswordResetNotifier:
    return request.app.state.password_reset_notifier


def get_authorization_cache(request: Request) -> AuthorizationCache | None:
    return getattr(request.app.state, "authorization_cache", None)


AuthorizationCacheDep = Annotated[AuthorizationCache | None, Depends(get_authorization_cache)]


def get_authorization_policy(database: DatabaseDep, cache: AuthorizationCacheDep) -> AuthorizationPolicy:
    """The active authorization policy: the Module 04 permission engine.

    Without a configured database only the installation administrator can be
    recognised, so the Module 03 bootstrap policy remains the fallback.
    """
    if database is None:
        return _BOOTSTRAP_POLICY
    return EngineAuthorizationPolicy(database, cache)


_BOOTSTRAP_POLICY = BootstrapAuthorizationPolicy()

RateLimiterDep = Annotated[RateLimiter, Depends(get_rate_limiter)]


def get_client_info(request: Request, settings: SettingsDep) -> ClientInfo:
    if not settings.auth_record_client_metadata:
        return ClientInfo()
    # The direct peer address. X-Forwarded-For is not trusted: behind a reverse
    # proxy, configure uvicorn's --forwarded-allow-ips so request.client is the real client.
    return ClientInfo(
        ip_address=request.client.host if request.client else None,
        user_agent=request.headers.get("user-agent"),
    ).trimmed()


ClientInfoDep = Annotated[ClientInfo, Depends(get_client_info)]


def get_auth_service(
    session: DbSessionDep,
    settings: SettingsDep,
    tokens: Annotated[AccessTokenService, Depends(get_access_token_service)],
    passwords: Annotated[PasswordService, Depends(get_password_service)],
    policy: Annotated[AuthorizationPolicy, Depends(get_authorization_policy)],
    notifier: Annotated[PasswordResetNotifier, Depends(get_password_reset_notifier)],
) -> AuthService:
    return AuthService(
        session, settings=settings, tokens=tokens, passwords=passwords, policy=policy, notifier=notifier
    )


AuthServiceDep = Annotated[AuthService, Depends(get_auth_service)]

_bearer = HTTPBearer(auto_error=False, description="Access token from POST /api/v1/auth/login or /refresh.")


def get_bearer_token(
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(_bearer)],
) -> str:
    """The raw bearer token, or 401 before any database work happens."""
    if credentials is None or credentials.scheme.lower() != "bearer" or not credentials.credentials:
        raise AuthenticationError()
    return credentials.credentials


async def get_current_principal(
    token: Annotated[str, Depends(get_bearer_token)], service: AuthServiceDep
) -> Principal:
    """Authenticate the request: valid signature and expiry, live session, active user.

    Every protected endpoint depends on this, directly or through ``require_permission``.
    """
    return await service.authenticate(token)


CurrentPrincipalDep = Annotated[Principal, Depends(get_current_principal)]


def require_permission(permission: Permission) -> Callable[..., Awaitable[Principal]]:
    """Dependency factory: the caller must be authenticated and hold ``permission``.

    The one place system permissions are enforced for routes. The decision
    comes from ``get_authorization_policy`` (the Module 04 engine).
    """

    async def dependency(
        request: Request,
        principal: CurrentPrincipalDep,
        policy: Annotated[AuthorizationPolicy, Depends(get_authorization_policy)],
    ) -> Principal:
        if not await policy.is_allowed(principal.user, permission):
            await _record_denial(request, principal, permission)
            raise PermissionDeniedError()
        return principal

    dependency.__name__ = f"require_{permission.value.replace(':', '_')}"
    return dependency


DENIAL_RECORD_WINDOW_SECONDS = 60


async def _record_denial(request: Request, principal: Principal, permission: Permission) -> None:
    """Audit a refused permission (Module 17): at most once per person, permission and minute.

    Written in its own short transaction so the record survives the refused request. A failure to
    record is logged and never changes the 403 response.
    """
    state = request.app.state
    database = getattr(state, "database", None)
    overrides = getattr(state, "installation_overrides", None)
    if database is None or overrides is None:
        return
    try:
        _, stored = await overrides.snapshot(state.settings, database, getattr(state, "connector_cipher", None))
        if stored.value("security", "record_permission_denials", True) is False:
            return
        limiter: RateLimiter = state.rate_limiter
        if not limiter.hit(f"audit-denial:{principal.user.id}:{permission.value}", limit=1,
                           window_seconds=DENIAL_RECORD_WINDOW_SECONDS).allowed:
            return
        async with database.session() as session:
            await AdminAuditRecorder(session).record(
                "permission_denied", actor_user_id=principal.user.id, outcome="denied", resource_type="permission",
                resource_id=permission.value, ip_address=request.client.host if request.client else None,
                details={"method": request.method, "path": request.url.path[:200]},
            )
            await session.commit()
    except Exception as exc:  # noqa: BLE001 - auditing a refusal must never turn it into a 500
        logging.getLogger("app.audit").warning(
            "Permission denial could not be recorded", extra={"event": "audit.denial_not_recorded",
                                                              "error_type": type(exc).__name__})


async def get_viewer_permissions(
    principal: CurrentPrincipalDep, policy: Annotated[AuthorizationPolicy, Depends(get_authorization_policy)]
) -> frozenset[Permission]:
    """The caller's system permissions, for services that shape what they return by permission."""
    return await policy.permissions_for(principal.user)


ViewerPermissionsDep = Annotated[frozenset[Permission], Depends(get_viewer_permissions)]


def get_user_service(
    session: DbSessionDep,
    passwords: Annotated[PasswordService, Depends(get_password_service)],
    auth: AuthServiceDep,
) -> UserService:
    return UserService(session, passwords=passwords, auth=auth)


UserServiceDep = Annotated[UserService, Depends(get_user_service)]


def get_authorization_engine(session: DbSessionDep, cache: AuthorizationCacheDep) -> AuthorizationEngine:
    return AuthorizationEngine(session, cache)


AuthorizationEngineDep = Annotated[AuthorizationEngine, Depends(get_authorization_engine)]


async def get_rbac_service(session: DbSessionDep, cache: AuthorizationCacheDep, settings: SettingsDep) -> RbacService:
    limits = PolicyLimits(
        max_depth=settings.authorization_policy_max_depth,
        max_conditions=settings.authorization_policy_max_conditions,
    )
    # Policies are checked against the registered schemas (Module 06). With no
    # schema registered the catalog answers "unknown" and only the policy itself is checked.
    catalog = await RegistrySchemaCatalog.load(session)
    return RbacService(session, cache=cache, limits=limits, catalog=catalog)


RbacServiceDep = Annotated[RbacService, Depends(get_rbac_service)]


def get_schema_registry_service(session: DbSessionDep, settings: SettingsDep) -> SchemaRegistryService:
    limits = SchemaLimits(
        max_tables=settings.schema_max_tables,
        max_columns_per_table=settings.schema_max_columns_per_table,
        max_relationships=settings.schema_max_relationships,
    )
    return SchemaRegistryService(session, limits=limits)


SchemaRegistryServiceDep = Annotated[SchemaRegistryService, Depends(get_schema_registry_service)]


# --- external API connectors (Module 07) --------------------------------------------------------------


def get_connector_service(request: Request, session: DbSessionDep, settings: SettingsDep) -> ConnectorService:
    state = request.app.state
    http: ConnectorHttpClient | None = getattr(state, "connector_http", None)
    authority = state.execution_authority
    adapter = ConnectorExecutionAdapter(http, authority) if http is not None and not http.is_closed else None
    return ConnectorService(
        session,
        settings=settings,
        cipher=state.connector_cipher,
        policy=state.connector_policy,
        adapter=adapter,
        authority=authority,
    )


ConnectorServiceDep = Annotated[ConnectorService, Depends(get_connector_service)]
