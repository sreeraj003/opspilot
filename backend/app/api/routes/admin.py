"""Administration API (Module 17): installation settings, audit log and usage monitoring.

=====================  ======================================================================
``settings:read``      ``GET /admin/settings``, ``GET /admin/settings/{section}``
``settings:manage``    ``PUT /admin/settings/{section}``, ``POST /admin/settings/{section}/validate``,
                       ``PUT|DELETE /admin/settings/ai/credentials/{provider}``, ``POST /admin/settings/ai/test``
``audit.read``         ``GET /admin/audit/records``, ``GET /admin/audit/records/{id}``,
                       ``GET /admin/audit/facets``, ``GET /admin/audit/retention``
``audit.manage``       ``POST /admin/audit/retention/apply``
``usage.read``         ``GET /admin/usage/summary``, ``/timeseries``, ``/connectors``, ``/health``
=====================  ======================================================================

Everything is denied by default (``require_permission``). No response carries a
secret: API keys are write-only, and audit metadata is redacted.
"""

import uuid
from datetime import UTC, datetime, timedelta
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, Path, Query, Request, Response, status

from app.admin.audit.retention import AuditRetentionService
from app.admin.audit.schemas import AuditFacets, AuditPage, AuditRecordDetail, RetentionRunResult, RetentionStatus
from app.admin.audit.service import (
    DEFAULT_RANGE_DAYS,
    MAX_OFFSET,
    MAX_RANGE_DAYS,
    AuditFilter,
    AuditLogService,
)
from app.admin.audit.sources import OUTCOMES, SOURCE_BY_NAME
from app.admin.ranges import DateRangeError, resolve_range
from app.admin.settings.fields import SECTIONS
from app.admin.settings.schemas import (
    AITestRequest,
    APIKeyWrite,
    InstallationProfile,
    InstallationSettingsRead,
    SettingSectionRead,
    SettingsUpdate,
    SettingsValidationResult,
)
from app.admin.settings.service import InstallationSettingsService
from app.admin.usage.schemas import (
    ConnectorHealthList,
    Interval,
    SystemComponent,
    SystemHealth,
    Timeseries,
    TimeseriesMetric,
    UsageSummary,
)
from app.admin.usage.service import MAX_HOURLY_DAYS, MAX_SUMMARY_DAYS, UsageMonitoringService
from app.ai.config.provider_config import ProviderConfigService
from app.ai.schemas.admin import ProviderTestResult
from app.ai.understanding.services.timezone_service import BusinessTimezoneService
from app.api.deps import (
    CurrentPrincipalDep,
    DatabaseDep,
    DbSessionDep,
    EnvironmentSettingsDep,
    RateLimiterDep,
    SettingsDep,
    ViewerPermissionsDep,
    require_permission,
)
from app.core.authorization import Permission
from app.core.exceptions import TooManyRequestsError
from app.core.timezones import timezone_problem
from app.schemas.errors import ErrorResponse
from app.services.auth_service import Principal
from app.services.health_service import HealthService

router = APIRouter(prefix="/admin", tags=["administration"])
installation_router = APIRouter(prefix="/installation", tags=["administration"])

CanReadSettings = Annotated[Principal, Depends(require_permission(Permission.SETTINGS_READ))]
CanManageSettings = Annotated[Principal, Depends(require_permission(Permission.SETTINGS_MANAGE))]
CanReadAudit = Annotated[Principal, Depends(require_permission(Permission.AUDIT_READ))]
CanManageAudit = Annotated[Principal, Depends(require_permission(Permission.AUDIT_MANAGE))]
CanReadUsage = Annotated[Principal, Depends(require_permission(Permission.USAGE_READ))]

Section = Annotated[Literal["general", "ai", "query_limits", "retention", "security"], Path()]
Provider = Annotated[Literal["nvidia", "openai_compatible"], Path()]
DateFrom = Annotated[datetime | None, Query(description="Start of the range (ISO 8601). Default: a week before date_to.")]
DateTo = Annotated[datetime | None, Query(description="End of the range (ISO 8601, exclusive). Default: now.")]

_ERRORS: dict[int | str, dict[str, Any]] = {
    401: {"model": ErrorResponse, "description": "Not authenticated."},
    403: {"model": ErrorResponse, "description": "Not permitted."},
    422: {"model": ErrorResponse, "description": "Invalid input or date range."},
}
TEST_RATE_WINDOW_SECONDS = 300
assert set(SECTIONS) == {"general", "ai", "query_limits", "retention", "security"}


def _no_store(response: Response) -> None:
    response.headers["Cache-Control"] = "no-store"


def _client_ip(request: Request) -> str | None:
    return request.client.host if request.client else None


def get_settings_service(
    request: Request, session: DbSessionDep, base: EnvironmentSettingsDep
) -> InstallationSettingsService:
    state = request.app.state
    return InstallationSettingsService(session, base=base, overrides=state.installation_overrides,
                                       cipher=state.connector_cipher, ai_http=getattr(state, "ai_http", None))


SettingsServiceDep = Annotated[InstallationSettingsService, Depends(get_settings_service)]


# --- installation settings ---------------------------------------------------------------------------------


@router.get("/settings", response_model=InstallationSettingsRead, summary="All installation settings (no secrets)",
            responses=_ERRORS)
async def read_settings(_: CanReadSettings, service: SettingsServiceDep, permissions: ViewerPermissionsDep,
                        response: Response) -> InstallationSettingsRead:
    _no_store(response)
    return await service.read_all(can_manage=Permission.SETTINGS_MANAGE in permissions)


@router.get("/settings/{section}", response_model=SettingSectionRead, summary="One settings section",
            responses=_ERRORS)
async def read_section(section: Section, _: CanReadSettings, service: SettingsServiceDep,
                       response: Response) -> SettingSectionRead:
    _no_store(response)
    return await service.read_section(section)


@router.post("/settings/{section}/validate", response_model=SettingsValidationResult,
             summary="Check a change without saving it", responses=_ERRORS)
async def validate_section(section: Section, body: SettingsUpdate, _: CanManageSettings,
                           service: SettingsServiceDep) -> SettingsValidationResult:
    return await service.validate(section, body.values)


@router.put("/settings/{section}", response_model=SettingSectionRead,
            summary="Change settings of one section (null restores the environment value)", responses=_ERRORS)
async def update_section(section: Section, body: SettingsUpdate, principal: CanManageSettings,
                         service: SettingsServiceDep, request: Request, response: Response) -> SettingSectionRead:
    _no_store(response)
    return await service.update(section, body.values, actor_id=principal.user.id, ip_address=_client_ip(request))


@router.put("/settings/ai/credentials/{provider}", status_code=status.HTTP_204_NO_CONTENT,
            summary="Store an AI provider API key (encrypted; never returned)",
            responses={**_ERRORS, 503: {"model": ErrorResponse, "description": "Encryption is not configured."}})
async def set_api_key(provider: Provider, body: APIKeyWrite, principal: CanManageSettings,
                      service: SettingsServiceDep, request: Request) -> Response:
    await service.set_api_key(provider, body.api_key, actor_id=principal.user.id, ip_address=_client_ip(request))
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.delete("/settings/ai/credentials/{provider}", status_code=status.HTTP_204_NO_CONTENT,
               summary="Remove a stored AI provider API key (the environment key applies again)", responses=_ERRORS)
async def clear_api_key(provider: Provider, principal: CanManageSettings, service: SettingsServiceDep,
                        request: Request) -> Response:
    await service.clear_api_key(provider, actor_id=principal.user.id, ip_address=_client_ip(request))
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post("/settings/ai/test", response_model=ProviderTestResult,
             summary="Send the fixed test prompt with the saved or the given unsaved AI settings",
             responses={**_ERRORS, 429: {"model": ErrorResponse, "description": "Too many tests; see Retry-After."}})
async def test_ai_settings(principal: CanManageSettings, service: SettingsServiceDep, limiter: RateLimiterDep,
                           settings: SettingsDep, response: Response,
                           body: AITestRequest | None = None) -> ProviderTestResult:
    result = limiter.hit(f"ai-provider-test:{principal.user.id}", limit=settings.ai_test_rate_limit_per_user,
                         window_seconds=TEST_RATE_WINDOW_SECONDS)
    if not result.allowed:
        raise TooManyRequestsError(result.retry_after_seconds)
    _no_store(response)
    return await service.test_ai(body.values if body else {}, actor_id=principal.user.id)


@installation_router.get("/profile", response_model=InstallationProfile,
                         summary="Installation name and company conventions (any signed-in user)",
                         responses={401: _ERRORS[401]})
async def installation_profile(_: CurrentPrincipalDep, service: SettingsServiceDep) -> InstallationProfile:
    return await service.profile()


# --- audit log ------------------------------------------------------------------------------------------------


@router.get("/audit/facets", response_model=AuditFacets, summary="Audit sources, actions and outcomes",
            responses=_ERRORS)
async def audit_facets(_: CanReadAudit) -> AuditFacets:
    return AuditLogService.facets()


@router.get("/audit/records", response_model=AuditPage, summary="Search the audit log (bounded date range)",
            responses=_ERRORS)
async def search_audit(
    _: CanReadAudit,
    session: DbSessionDep,
    permissions: ViewerPermissionsDep,
    response: Response,
    date_from: DateFrom = None,
    date_to: DateTo = None,
    source: Annotated[str | None, Query(max_length=40)] = None,
    category: Annotated[str | None, Query(max_length=40, pattern=r"^[a-z_]+$")] = None,
    action: Annotated[str | None, Query(max_length=64, pattern=r"^[a-z0-9_]+$")] = None,
    actor_user_id: uuid.UUID | None = None,
    outcome: Annotated[Literal["success", "failure", "denied"] | None, Query()] = None,
    resource_type: Annotated[str | None, Query(max_length=48, pattern=r"^[a-z_]+$")] = None,
    resource_id: Annotated[str | None, Query(max_length=128)] = None,
    offset: Annotated[int, Query(ge=0, le=MAX_OFFSET)] = 0,
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
) -> AuditPage:
    if source is not None and source not in SOURCE_BY_NAME:
        raise DateRangeError("Unknown audit source.")
    assert outcome is None or outcome in OUTCOMES
    date_range = resolve_range(date_from, date_to, default_days=DEFAULT_RANGE_DAYS, max_days=MAX_RANGE_DAYS)
    _no_store(response)
    filters = AuditFilter(range=date_range, source=source, category=category, action=action,
                          actor_user_id=actor_user_id, outcome=outcome, resource_type=resource_type,
                          resource_id=resource_id)
    return await AuditLogService(session, viewer_permissions=permissions).search(filters, offset=offset, limit=limit)


@router.get("/audit/records/{record_id}", response_model=AuditRecordDetail, summary="One audit record with metadata",
            responses={**_ERRORS, 404: {"model": ErrorResponse, "description": "No such record."}})
async def audit_record(
    record_id: Annotated[str, Path(max_length=80, pattern=r"^[a-z_]+:[0-9a-fA-F-]{36}$")],
    _: CanReadAudit, session: DbSessionDep, permissions: ViewerPermissionsDep, response: Response,
) -> AuditRecordDetail:
    _no_store(response)
    return await AuditLogService(session, viewer_permissions=permissions).detail(record_id)


@router.get("/audit/retention", response_model=RetentionStatus, summary="Retention periods and expired record counts",
            responses=_ERRORS)
async def retention_status(_: CanReadAudit, session: DbSessionDep, settings: EnvironmentSettingsDep) -> RetentionStatus:
    return await AuditRetentionService(session, settings).status()


@router.post("/audit/retention/apply", response_model=RetentionRunResult,
             summary="Remove audit and usage records older than the retention periods (bounded per run)",
             responses=_ERRORS)
async def apply_retention(principal: CanManageAudit, session: DbSessionDep, settings: EnvironmentSettingsDep,
                          request: Request) -> RetentionRunResult:
    return await AuditRetentionService(session, settings).apply(actor_id=principal.user.id,
                                                                ip_address=_client_ip(request))


# --- usage monitoring -------------------------------------------------------------------------------------------


@router.get("/usage/summary", response_model=UsageSummary, summary="Usage totals for a date range",
            responses=_ERRORS)
async def usage_summary(_: CanReadUsage, session: DbSessionDep, response: Response,
                        date_from: DateFrom = None, date_to: DateTo = None) -> UsageSummary:
    date_range = resolve_range(date_from, date_to, default_days=7, max_days=MAX_SUMMARY_DAYS)
    _no_store(response)
    return await UsageMonitoringService(session).summary(date_range)


@router.get("/usage/timeseries", response_model=Timeseries, summary="One usage metric over time", responses=_ERRORS)
async def usage_timeseries(
    _: CanReadUsage,
    session: DbSessionDep,
    settings: SettingsDep,
    response: Response,
    metric: TimeseriesMetric,
    interval: Interval = "day",
    date_from: DateFrom = None,
    date_to: DateTo = None,
    timezone: Annotated[str | None, Query(max_length=64)] = None,
) -> Timeseries:
    max_days = MAX_HOURLY_DAYS if interval == "hour" else MAX_SUMMARY_DAYS
    date_range = resolve_range(date_from, date_to, default_days=1 if interval == "hour" else 30, max_days=max_days)
    if timezone is None:
        timezone = (await BusinessTimezoneService(session, settings).current()).name
    elif timezone_problem(timezone):
        raise DateRangeError(timezone_problem(timezone))
    _no_store(response)
    return await UsageMonitoringService(session).timeseries(metric, date_range, interval, timezone)


@router.get("/usage/connectors", response_model=ConnectorHealthList,
            summary="Connector health and call statistics", responses=_ERRORS)
async def usage_connectors(_: CanReadUsage, session: DbSessionDep, response: Response,
                           date_from: DateFrom = None, date_to: DateTo = None) -> ConnectorHealthList:
    date_range = resolve_range(date_from, date_to, default_days=7, max_days=MAX_SUMMARY_DAYS)
    _no_store(response)
    return await UsageMonitoringService(session).connector_health(date_range)


@router.get("/usage/health", response_model=SystemHealth, summary="System health overview and recent errors",
            responses=_ERRORS)
async def usage_health(_: CanReadUsage, session: DbSessionDep, settings: SettingsDep, database: DatabaseDep,
                       request: Request, response: Response) -> SystemHealth:
    _no_store(response)
    now = datetime.now(UTC)
    state = request.app.state
    components: list[SystemComponent] = []
    db = await HealthService(settings=settings, database=database).database_health()
    components.append(SystemComponent(name="database", status="ok" if db.status.value == "ok" else "unavailable",
                                      message=db.detail or "The application database is reachable."))
    active = ProviderConfigService(settings).active()
    components.append(SystemComponent(
        name="ai_provider", status="ok" if active.configured else "not_configured",
        message=(f"{active.display_name} with model {active.model} is configured." if active.configured
                 else f"{active.display_name} is not fully configured; AI features are unavailable.")))
    monitor = UsageMonitoringService(session)
    day = resolve_range(now - timedelta(days=1), now, default_days=1, max_days=1, now=now)
    connectors = await monitor.connector_health(day)
    failing = [c for c in connectors.items if c.is_active and (c.last_test_status == "failed" or c.failures)]
    active_connectors = [c for c in connectors.items if c.is_active]
    components.append(SystemComponent(
        name="connectors",
        status="not_configured" if not active_connectors else ("degraded" if failing else "ok"),
        message=("No active connector." if not active_connectors else
                 f"{len(failing)} of {len(active_connectors)} active connectors failed a test or call in the last 24 hours."
                 if failing else f"{len(active_connectors)} active connectors, no failures in the last 24 hours.")))
    components.append(SystemComponent(
        name="encryption", status="ok" if state.connector_cipher is not None else "not_configured",
        message="Credential encryption is configured." if state.connector_cipher is not None
        else "CONNECTOR_ENCRYPTION_KEY is not set: connector credentials and AI keys cannot be stored."))
    runner = getattr(state, "export_runner", None)
    components.append(SystemComponent(
        name="export_worker", status="ok" if runner is not None else "unavailable",
        message="Background exports and cleanup are running." if runner is not None
        else "Background exports are not running in this process."))
    errors, total = await monitor.recent_errors(day, limit=10)
    return SystemHealth(checked_at=now, components=components, recent_errors=errors, errors_last_24h=total)
