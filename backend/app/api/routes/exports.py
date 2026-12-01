"""Data export and report API (``/api/v1/exports``, Module 16).

===============================  =============================================================
authenticated user               ``POST /exports``, ``GET /exports/{id}/download``
                                 (permissions are checked inside, so refusals are audited:
                                 ``ai.sql.execute`` and ``ai.sql.result.export``, plus
                                 ``ai.answer.generate`` for answers and
                                 ``ai.visualization.use`` for charts, and the data
                                 permission's export flag)
``ai.sql.result.export``         ``GET /exports``, ``GET /exports/options``,
                                 ``GET /exports/{id}``, ``GET /exports/{id}/status``,
                                 ``POST /exports/{id}/cancel``
``settings:read``                ``GET /exports/config``
``settings:manage``              ``PUT /exports/config``, ``POST /exports/cleanup``
===============================  =============================================================

A create request names the content by id and the format; it never carries SQL,
rows, chart data, file names or paths. Every user sees, downloads and cancels
only their own exports (anyone else's is "not found"). Responses are
``no-store``; downloads are sent as attachments with ``nosniff``.
"""

import uuid
from typing import Annotated, Any
from urllib.parse import quote

from fastapi import APIRouter, Depends, Query, Request, Response, status

from app.api.deps import CurrentPrincipalDep, DbSessionDep, RateLimiterDep, SettingsDep, require_permission
from app.core.authorization import Permission
from app.core.exceptions import TooManyRequestsError
from app.exports.config import ExportConfigValues, ExportFormat, SourceType
from app.exports.factory import build_export_service
from app.exports.schemas import (
    CleanupResult,
    CreateExportRequest,
    ExportConfigView,
    ExportJobView,
    ExportOptionsView,
    ExportPage,
    ExportStatus,
    ExportStatusView,
)
from app.exports.service import ExportService
from app.repositories.base_repository import MAX_PAGE_SIZE
from app.schemas.errors import ErrorResponse
from app.services.auth_service import Principal

router = APIRouter(prefix="/exports", tags=["exports"])

CanExport = Annotated[Principal, Depends(require_permission(Permission.AI_SQL_RESULT_EXPORT))]
CanReadSettings = Annotated[Principal, Depends(require_permission(Permission.SETTINGS_READ))]
CanManageSettings = Annotated[Principal, Depends(require_permission(Permission.SETTINGS_MANAGE))]

RATE_WINDOW_SECONDS = 60

_ERRORS: dict[int | str, dict[str, Any]] = {
    401: {"model": ErrorResponse, "description": "Not authenticated."},
    403: {"model": ErrorResponse, "description": "Not permitted, or access was revoked."},
    404: {"model": ErrorResponse, "description": "Export or content not found."},
    409: {"model": ErrorResponse, "description": "The content or export is not in a usable state."},
    410: {"model": ErrorResponse, "description": "The export expired or its file is gone."},
    422: {"model": ErrorResponse, "description": "Invalid request, unsupported or disabled format, or too many rows."},
    429: {"model": ErrorResponse, "description": "Too many export requests or exports in progress."},
}


def get_export_service(request: Request, session: DbSessionDep, settings: SettingsDep) -> ExportService:
    runner = getattr(request.app.state, "export_runner", None)
    return build_export_service(request.app.state, settings, session, runner.submit if runner is not None else None)


ExportServiceDep = Annotated[ExportService, Depends(get_export_service)]


@router.post("", response_model=ExportJobView, status_code=status.HTTP_201_CREATED,
             responses={**_ERRORS, 202: {"model": ExportJobView, "description": "Queued for background generation."}},
             summary="Export one of your results, answers or charts, or a combined report")
async def create_export(body: CreateExportRequest, principal: CurrentPrincipalDep, service: ExportServiceDep,
                        limiter: RateLimiterDep, settings: SettingsDep, response: Response) -> ExportJobView:
    result = limiter.hit(f"exports:{principal.user.id}", limit=settings.export_rate_limit_per_user,
                         window_seconds=RATE_WINDOW_SECONDS)
    if not result.allowed:
        raise TooManyRequestsError(result.retry_after_seconds)
    response.headers["Cache-Control"] = "no-store"
    view = await service.create(principal.user, body)
    if view.status in ("pending", "running"):
        response.status_code = status.HTTP_202_ACCEPTED
    return view


@router.get("", response_model=ExportPage, responses=_ERRORS, summary="Your export history")
async def list_exports(
    principal: CanExport, service: ExportServiceDep, response: Response,
    offset: Annotated[int, Query(ge=0, le=1_000_000)] = 0,
    limit: Annotated[int, Query(ge=1, le=MAX_PAGE_SIZE)] = 20,
    export_status: Annotated[list[ExportStatus] | None, Query(alias="status")] = None,
    source_type: Annotated[SourceType | None, Query()] = None,
    export_format: Annotated[ExportFormat | None, Query(alias="format")] = None,
) -> ExportPage:
    response.headers["Cache-Control"] = "no-store"
    return await service.history(principal.user, offset=offset, limit=limit, statuses=tuple(export_status or ()),
                                 source_type=source_type, export_format=export_format)


@router.get("/options", response_model=ExportOptionsView, responses=_ERRORS,
            summary="Formats you can export now, per content type")
async def export_options(principal: CurrentPrincipalDep, service: ExportServiceDep, response: Response) -> ExportOptionsView:
    response.headers["Cache-Control"] = "no-store"
    return await service.options(principal.user)


@router.get("/config", response_model=ExportConfigView, responses=_ERRORS, summary="Export limits and retention")
async def get_config(_: CanReadSettings, service: ExportServiceDep, response: Response) -> ExportConfigView:
    response.headers["Cache-Control"] = "no-store"
    return await service.config_view()


@router.put("/config", response_model=ExportConfigView, responses=_ERRORS,
            summary="Change export limits and retention (applies to new exports)")
async def put_config(body: ExportConfigValues, principal: CanManageSettings, service: ExportServiceDep,
                     response: Response) -> ExportConfigView:
    response.headers["Cache-Control"] = "no-store"
    return await service.update_config(principal.user, body)


@router.post("/cleanup", response_model=CleanupResult, responses=_ERRORS,
             summary="Run the export cleanup now (expired, interrupted and orphaned files)")
async def run_cleanup(_: CanManageSettings, service: ExportServiceDep) -> CleanupResult:
    return await service.cleanup()


@router.get("/{export_id}", response_model=ExportJobView, responses=_ERRORS, summary="One of your exports")
async def get_export(export_id: uuid.UUID, principal: CanExport, service: ExportServiceDep,
                     response: Response) -> ExportJobView:
    response.headers["Cache-Control"] = "no-store"
    return await service.get(principal.user, export_id)


@router.get("/{export_id}/status", response_model=ExportStatusView, responses=_ERRORS,
            summary="An export's status (for polling)")
async def get_status(export_id: uuid.UUID, principal: CanExport, service: ExportServiceDep,
                     response: Response) -> ExportStatusView:
    response.headers["Cache-Control"] = "no-store"
    return await service.status(principal.user, export_id)


@router.post("/{export_id}/cancel", response_model=ExportJobView, responses=_ERRORS,
             summary="Cancel one of your exports that is waiting or being generated")
async def cancel_export(export_id: uuid.UUID, principal: CanExport, service: ExportServiceDep) -> ExportJobView:
    return await service.cancel(principal.user, export_id)


@router.get("/{export_id}/download", response_class=Response,
            responses={**_ERRORS, 200: {"content": {"application/octet-stream": {}},
                                        "description": "The file, as an attachment."}},
            summary="Download one of your completed exports (permissions are checked again)")
async def download_export(export_id: uuid.UUID, principal: CurrentPrincipalDep, service: ExportServiceDep) -> Response:
    download = await service.download(principal.user, export_id)
    job = download.job
    name = job.file_name or f"opspilot-export.{job.export_format}"
    ascii_name = "".join(c for c in name if c.isalnum() or c in "-_.") or "export"
    return Response(
        content=download.body,
        media_type=job.content_type or "application/octet-stream",
        headers={
            "Content-Disposition": f"attachment; filename=\"{ascii_name}\"; filename*=UTF-8''{quote(name)}",
            "Cache-Control": "no-store",
            "X-Content-Type-Options": "nosniff",
            "Content-Security-Policy": "default-src 'none'; sandbox",
            "X-OpsPilot-Export-Truncated": "true" if job.truncated else "false",
        },
    )
