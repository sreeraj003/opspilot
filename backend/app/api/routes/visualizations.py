"""Visualization API (``/api/v1/ai``, Module 15).

Every endpoint needs ``ai.visualization.use`` and ``ai.sql.execute`` (charts
show result values, which only executing users may see) and works only on the
caller's own executions and saved visualizations. The result is re-authorized
with the Module 11 guard before every generation, save and update, and access is
re-checked before a saved visualization is returned.

Generation takes **only an execution id**; saving and updating accept
presentation choices and a configuration whose server-owned parts are rebuilt
and validated against the delivered result. No endpoint accepts result rows.
Drill-downs create a new business intent that must go through SQL generation,
the security guard and a fresh approval; they never run SQL themselves.
"""

import uuid
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Response, status

from app.ai.dependencies.deps import VisualizationServiceDep
from app.ai.visualizations.schemas.api import (
    DrillDownOptions,
    DrillDownRequest,
    DrillDownView,
    GenerateVisualizationsRequest,
    SavedVisualizationView,
    SaveVisualizationRequest,
    UpdateVisualizationRequest,
    VisualizationList,
    VisualizationSet,
)
from app.api.deps import RateLimiterDep, SettingsDep, require_permission
from app.core.authorization import Permission
from app.core.config import Settings
from app.core.exceptions import TooManyRequestsError
from app.core.rate_limit import RateLimiter
from app.schemas.errors import ErrorResponse
from app.services.auth_service import Principal

router = APIRouter(prefix="/ai", tags=["visualizations"])

CanVisualize = Annotated[Principal, Depends(require_permission(Permission.AI_VISUALIZATION_USE))]
CanReadResults = Annotated[Principal, Depends(require_permission(Permission.AI_SQL_EXECUTE))]

RATE_WINDOW_SECONDS = 60

_ERRORS: dict[int | str, dict[str, Any]] = {
    401: {"model": ErrorResponse, "description": "Not authenticated."},
    403: {"model": ErrorResponse, "description": "Not permitted."},
    404: {"model": ErrorResponse, "description": "Execution, answer or visualization not found."},
    409: {"model": ErrorResponse, "description": "The execution has no usable result, or a limit was reached."},
    422: {"model": ErrorResponse, "description": "Invalid request or a configuration that does not fit the result."},
    429: {"model": ErrorResponse, "description": "Too many visualization requests; see Retry-After."},
}


def _limit(limiter: RateLimiter, settings: Settings, principal: Principal) -> None:
    result = limiter.hit(f"ai-visualization:{principal.user.id}", limit=settings.ai_viz_rate_limit_per_user,
                         window_seconds=RATE_WINDOW_SECONDS)
    if not result.allowed:
        raise TooManyRequestsError(result.retry_after_seconds)


@router.post("/visualizations/generate", response_model=VisualizationSet, responses=_ERRORS,
             summary="Recommend and build charts for the actual result of one of your executions")
async def generate_visualizations(
    body: GenerateVisualizationsRequest, principal: CanVisualize, _: CanReadResults,
    service: VisualizationServiceDep, limiter: RateLimiterDep, settings: SettingsDep, response: Response,
) -> VisualizationSet:
    _limit(limiter, settings, principal)
    response.headers["Cache-Control"] = "no-store"
    return await service.generate(principal.user, body.execution_id)


@router.post("/visualizations/drilldown/options", response_model=DrillDownOptions, responses=_ERRORS,
             summary="Check a chart selection and list the groupings a follow-up question may use")
async def drilldown_options(
    body: DrillDownRequest, principal: CanVisualize, _: CanReadResults, service: VisualizationServiceDep,
    limiter: RateLimiterDep, settings: SettingsDep, response: Response,
) -> DrillDownOptions:
    _limit(limiter, settings, principal)
    response.headers["Cache-Control"] = "no-store"
    return await service.drilldown_options(principal.user, body)


@router.post("/visualizations/drilldown", response_model=DrillDownView, responses=_ERRORS,
             status_code=status.HTTP_201_CREATED,
             summary="Create a new business question from a chart selection (it must be generated and approved again)")
async def drilldown(
    body: DrillDownRequest, principal: CanVisualize, _: CanReadResults, service: VisualizationServiceDep,
    limiter: RateLimiterDep, settings: SettingsDep, response: Response,
) -> DrillDownView:
    _limit(limiter, settings, principal)
    response.headers["Cache-Control"] = "no-store"
    return await service.drilldown(principal.user, body)


@router.post("/visualizations", response_model=SavedVisualizationView, responses=_ERRORS,
             status_code=status.HTTP_201_CREATED, summary="Save a visualization of one of your executions")
async def save_visualization(
    body: SaveVisualizationRequest, principal: CanVisualize, _: CanReadResults, service: VisualizationServiceDep,
    response: Response,
) -> SavedVisualizationView:
    response.headers["Cache-Control"] = "no-store"
    return await service.save(principal.user, body)


@router.get("/visualizations/{visualization_id}", response_model=SavedVisualizationView, responses=_ERRORS,
            summary="One of your saved visualizations (withheld when access changed)")
async def get_visualization(visualization_id: uuid.UUID, principal: CanVisualize, _: CanReadResults,
                            service: VisualizationServiceDep, response: Response) -> SavedVisualizationView:
    response.headers["Cache-Control"] = "no-store"
    return await service.get(principal.user, visualization_id)


@router.patch("/visualizations/{visualization_id}", response_model=SavedVisualizationView, responses=_ERRORS,
              summary="Change the presentation of one of your saved visualizations")
async def update_visualization(
    visualization_id: uuid.UUID, body: UpdateVisualizationRequest, principal: CanVisualize, _: CanReadResults,
    service: VisualizationServiceDep, response: Response,
) -> SavedVisualizationView:
    response.headers["Cache-Control"] = "no-store"
    return await service.update(principal.user, visualization_id, body)


@router.delete("/visualizations/{visualization_id}", status_code=status.HTTP_204_NO_CONTENT, responses=_ERRORS,
               summary="Delete one of your saved visualizations")
async def delete_visualization(visualization_id: uuid.UUID, principal: CanVisualize, _: CanReadResults,
                               service: VisualizationServiceDep) -> Response:
    await service.delete(principal.user, visualization_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get("/executions/{execution_id}/visualizations", response_model=VisualizationList, responses=_ERRORS,
            summary="Your saved visualizations for one of your executions (newest first)")
async def list_visualizations(execution_id: uuid.UUID, principal: CanVisualize, _: CanReadResults,
                              service: VisualizationServiceDep, response: Response) -> VisualizationList:
    response.headers["Cache-Control"] = "no-store"
    return await service.list_for_execution(principal.user, execution_id)
