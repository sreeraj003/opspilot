"""Business answer API (``/api/v1/ai``, Module 13).

Every endpoint needs ``ai.answer.generate`` and ``ai.sql.execute`` (answers
reveal result values, which only executing users may see), and works only on
the caller's own executions and answers. Data permissions are re-checked with
the Module 11 guard before every generation and every read; when they changed,
the answer is withheld.

The generate request carries **only an execution id**: the backend loads the
actual result itself and rejects any other field (rows, values, SQL).
Generation and regeneration are rate-limited (``AI_ANSWER_RATE_LIMIT_PER_USER``
per minute) and audited. Prompts and raw model replies are never returned.
"""

import uuid
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Response

from app.ai.answers.schemas.api import AnswerList, AnswerView, GenerateAnswerRequest
from app.ai.dependencies.deps import AnswerGenerationServiceDep
from app.api.deps import RateLimiterDep, SettingsDep, require_permission
from app.core.authorization import Permission
from app.core.config import Settings
from app.core.exceptions import TooManyRequestsError
from app.schemas.errors import ErrorResponse
from app.services.auth_service import Principal
from app.core.rate_limit import RateLimiter

router = APIRouter(prefix="/ai", tags=["answers"])

CanAnswer = Annotated[Principal, Depends(require_permission(Permission.AI_ANSWER_GENERATE))]
CanReadResults = Annotated[Principal, Depends(require_permission(Permission.AI_SQL_EXECUTE))]

RATE_WINDOW_SECONDS = 60

_ERRORS: dict[int | str, dict[str, Any]] = {
    401: {"model": ErrorResponse, "description": "Not authenticated."},
    403: {"model": ErrorResponse, "description": "Not permitted."},
    404: {"model": ErrorResponse, "description": "Execution or answer not found."},
    409: {"model": ErrorResponse, "description": "The execution has no usable result, or the regeneration limit was reached."},
    422: {"model": ErrorResponse, "description": "Invalid request (only execution_id is accepted)."},
    429: {"model": ErrorResponse, "description": "Too many answer requests; see Retry-After."},
}


def _limit(limiter: RateLimiter, settings: Settings, principal: Principal) -> None:
    result = limiter.hit(f"ai-answer:{principal.user.id}", limit=settings.ai_answer_rate_limit_per_user,
                         window_seconds=RATE_WINDOW_SECONDS)
    if not result.allowed:
        raise TooManyRequestsError(result.retry_after_seconds)


@router.post("/answers/generate", response_model=AnswerView, responses=_ERRORS,
             summary="Explain the actual result of one of your successful executions")
async def generate_answer(
    body: GenerateAnswerRequest, principal: CanAnswer, _: CanReadResults, service: AnswerGenerationServiceDep,
    limiter: RateLimiterDep, settings: SettingsDep, response: Response,
) -> AnswerView:
    _limit(limiter, settings, principal)
    response.headers["Cache-Control"] = "no-store"
    return await service.generate(principal.user, body.execution_id)


@router.get("/answers/{answer_id}", response_model=AnswerView, responses=_ERRORS, summary="One of your answers")
async def get_answer(answer_id: uuid.UUID, principal: CanAnswer, _: CanReadResults,
                     service: AnswerGenerationServiceDep, response: Response) -> AnswerView:
    response.headers["Cache-Control"] = "no-store"
    return await service.get(principal.user, answer_id)


@router.get("/executions/{execution_id}/answers", response_model=AnswerList, responses=_ERRORS,
            summary="Your answers for one of your executions (newest first, no answer text)")
async def list_answers(execution_id: uuid.UUID, principal: CanAnswer, _: CanReadResults,
                       service: AnswerGenerationServiceDep, response: Response) -> AnswerList:
    response.headers["Cache-Control"] = "no-store"
    return await service.list_for_execution(principal.user, execution_id)


@router.post("/answers/{answer_id}/regenerate", response_model=AnswerView, responses=_ERRORS,
             summary="Generate a new answer from the same, still available result")
async def regenerate_answer(
    answer_id: uuid.UUID, principal: CanAnswer, _: CanReadResults, service: AnswerGenerationServiceDep,
    limiter: RateLimiterDep, settings: SettingsDep, response: Response,
) -> AnswerView:
    _limit(limiter, settings, principal)
    response.headers["Cache-Control"] = "no-store"
    return await service.regenerate(principal.user, answer_id)
