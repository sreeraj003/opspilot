"""Conversations API (``/api/v1/chat``, Module 14).

Every endpoint needs ``ai.chat.use`` and acts on the caller's **own**
conversations only: another user's session or message id answers 404, exactly
like an id that does not exist. Each question additionally needs the
permissions of every pipeline step (checked when the turn runs, with the
user's current grants), and data permissions are applied by Modules 09 to 13.

Sending a message returns ``202`` with the stored user message and the
assistant message in ``pending``; the turn runs in the background. Progress is
delivered as Server-Sent Events (``GET /chat/messages/{id}/events``) and is
also readable at any time through the message endpoints (polling), so a lost
connection loses nothing. Handlers stay thin: they never generate, validate or
execute SQL themselves.
"""

import asyncio
import json
import time
import uuid
from collections.abc import AsyncIterator
from datetime import datetime
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, Query, Request, Response, status
from fastapi.responses import StreamingResponse

from app.ai.dependencies.deps import (
    AnswerGenerationServiceDep,
    QueryExecutionServiceDep,
    SQLGenerationServiceDep,
    SQLSecurityServiceDep,
)
from app.api.deps import DbSessionDep, RateLimiterDep, SettingsDep, get_authorization_policy, require_permission
from app.conversations.orchestrators.services import PipelineServices
from app.conversations.policies.limits import MAX_PAGE_SIZE, ChatLimits
from app.conversations.repositories.chat_repository import MessageSearch
from app.conversations.schemas.api import (
    ArtifactList,
    ChatOptions,
    CreateSessionRequest,
    MessagePage,
    MessageView,
    SearchPage,
    SendMessageRequest,
    SendMessageResponse,
    SessionPage,
    SessionView,
    UpdateSessionRequest,
)
from app.conversations.services.artifact_service import ArtifactResolver
from app.conversations.services.message_service import ChatMessageService
from app.conversations.services.session_service import ChatSessionService
from app.core.authorization import AuthorizationPolicy, Permission
from app.core.exceptions import ServiceUnavailableError, TooManyRequestsError
from app.repositories.schema_registry_repository import SchemaSourceRepository
from app.schemas.errors import ErrorResponse
from app.services.auth_service import Principal

router = APIRouter(prefix="/chat", tags=["conversations"])

CanChat = Annotated[Principal, Depends(require_permission(Permission.AI_CHAT_USE))]
PolicyDep = Annotated[AuthorizationPolicy, Depends(get_authorization_policy)]

RATE_WINDOW_SECONDS = 60
STREAM_POLL_SECONDS = 1.0
STREAM_KEEPALIVE_SECONDS = 15.0
ACTIVE = ("pending", "processing")

_ERRORS: dict[int | str, dict[str, Any]] = {
    401: {"model": ErrorResponse, "description": "Not authenticated."},
    403: {"model": ErrorResponse, "description": "Not permitted."},
    404: {"model": ErrorResponse, "description": "Conversation or message not found."},
    409: {"model": ErrorResponse, "description": "A question is in progress, the conversation is archived, or the "
                                                  "action is no longer possible."},
    422: {"model": ErrorResponse, "description": "Invalid request (for example a message that is too long)."},
    429: {"model": ErrorResponse, "description": "Too many messages; see Retry-After."},
}


def _limits(settings: SettingsDep) -> ChatLimits:
    return ChatLimits.from_settings(settings)


LimitsDep = Annotated[ChatLimits, Depends(_limits)]


def _sessions(session: DbSessionDep, limits: LimitsDep, request: Request) -> ChatSessionService:
    return ChatSessionService(session, limits=limits, clock=getattr(request.app.state, "chat_clock", None))


def _messages(session: DbSessionDep, limits: LimitsDep, request: Request) -> ChatMessageService:
    return ChatMessageService(session, limits=limits, clock=getattr(request.app.state, "chat_clock", None),
                              notifier=getattr(request.app.state, "chat_notifier", None))


SessionsDep = Annotated[ChatSessionService, Depends(_sessions)]
MessagesDep = Annotated[ChatMessageService, Depends(_messages)]


def _runner(request: Request) -> Any:
    runner = getattr(request.app.state, "chat_runner", None)
    if runner is None:
        raise ServiceUnavailableError("Conversations are not available: the application database is not configured.")
    return runner


def _no_store(response: Response) -> None:
    response.headers["Cache-Control"] = "no-store"


# --- options and sessions ----------------------------------------------------------------------------------


@router.get("/options", response_model=ChatOptions, responses=_ERRORS, summary="Data sources and chat limits")
async def options(principal: CanChat, session: DbSessionDep, limits: LimitsDep) -> ChatOptions:
    sources = await SchemaSourceRepository(session).active_sources()
    return ChatOptions(max_message_chars=limits.max_message_chars,
                       clarification_ttl_minutes=limits.clarification_ttl_minutes,
                       sources=[{"id": str(s.id), "name": s.name, "database_type": s.database_type} for s in sources])


@router.post("/sessions", response_model=SessionView, status_code=status.HTTP_201_CREATED, responses=_ERRORS,
             summary="Start a conversation about one data source")
async def create_session(body: CreateSessionRequest, principal: CanChat, service: SessionsDep,
                         response: Response) -> SessionView:
    _no_store(response)
    return await service.create(principal.user, body)


@router.get("/sessions", response_model=SessionPage, responses=_ERRORS,
            summary="Your conversations, most recent activity first")
async def list_sessions(
    principal: CanChat,
    service: SessionsDep,
    response: Response,
    status_filter: Annotated[Literal["active", "archived", "all"], Query(alias="status")] = "active",
    search: Annotated[str | None, Query(max_length=200)] = None,
    schema_source_id: uuid.UUID | None = None,
    date_from: datetime | None = None,
    date_to: datetime | None = None,
    offset: Annotated[int, Query(ge=0, le=100_000)] = 0,
    limit: Annotated[int, Query(ge=1, le=MAX_PAGE_SIZE)] = 30,
) -> SessionPage:
    _no_store(response)
    statuses = ("active", "archived") if status_filter == "all" else (status_filter,)
    return await service.list_sessions(principal.user, statuses=statuses, search=search, schema_source_id=schema_source_id,
                              date_from=date_from, date_to=date_to, offset=offset, limit=limit)


@router.get("/sessions/{session_id}", response_model=SessionView, responses=_ERRORS, summary="One of your conversations")
async def get_session(session_id: uuid.UUID, principal: CanChat, service: SessionsDep, response: Response) -> SessionView:
    _no_store(response)
    return await service.get(principal.user, session_id)


@router.patch("/sessions/{session_id}", response_model=SessionView, responses=_ERRORS,
              summary="Rename, archive or restore a conversation")
async def update_session(session_id: uuid.UUID, body: UpdateSessionRequest, principal: CanChat,
                         service: SessionsDep, response: Response) -> SessionView:
    _no_store(response)
    return await service.update(principal.user, session_id, body)


@router.delete("/sessions/{session_id}", status_code=status.HTTP_204_NO_CONTENT, responses=_ERRORS,
               summary="Delete a conversation (removed for good by the retention sweep)")
async def delete_session(session_id: uuid.UUID, principal: CanChat, service: SessionsDep) -> Response:
    await service.delete(principal.user, session_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


# --- messages ----------------------------------------------------------------------------------------------


@router.post("/sessions/{session_id}/messages", response_model=SendMessageResponse,
             status_code=status.HTTP_202_ACCEPTED, responses=_ERRORS,
             summary="Ask a question (or answer a clarification); the reply is prepared in the background")
async def send_message(
    session_id: uuid.UUID,
    body: SendMessageRequest,
    principal: CanChat,
    service: MessagesDep,
    limiter: RateLimiterDep,
    limits: LimitsDep,
    request: Request,
    response: Response,
) -> SendMessageResponse:
    _no_store(response)
    runner = _runner(request)
    result = limiter.hit(f"chat:{principal.user.id}", limit=limits.rate_limit_per_user, window_seconds=RATE_WINDOW_SECONDS)
    if not result.allowed:
        raise TooManyRequestsError(result.retry_after_seconds)
    sent = await service.submit(principal.user, session_id, body)
    if not sent.replayed:
        runner.submit_turn(sent.assistant_message.id)
    return sent


@router.get("/sessions/{session_id}/messages", response_model=MessagePage, responses=_ERRORS,
            summary="Messages in order (page back with before, read new ones with after)")
async def list_messages(
    session_id: uuid.UUID,
    principal: CanChat,
    service: MessagesDep,
    executions: QueryExecutionServiceDep,
    response: Response,
    before: Annotated[int | None, Query(ge=1)] = None,
    after: Annotated[int | None, Query(ge=0)] = None,
    limit: Annotated[int, Query(ge=1, le=MAX_PAGE_SIZE)] = 50,
) -> MessagePage:
    _no_store(response)
    return await service.list_messages(principal.user, session_id, before=before, after=after, limit=limit,
                              delivery=executions.authorize_access)


@router.get("/messages/{message_id}", response_model=MessageView, responses=_ERRORS, summary="One message")
async def get_message(message_id: uuid.UUID, principal: CanChat, service: MessagesDep,
                      executions: QueryExecutionServiceDep, response: Response) -> MessageView:
    _no_store(response)
    return await service.get(principal.user, message_id, executions.authorize_access)


@router.get("/messages/{message_id}/artifacts", response_model=ArtifactList, responses=_ERRORS,
            summary="What the assistant produced for this message, as you may see it now")
async def message_artifacts(
    message_id: uuid.UUID,
    principal: CanChat,
    service: MessagesDep,
    session: DbSessionDep,
    generation: SQLGenerationServiceDep,
    validation: SQLSecurityServiceDep,
    executions: QueryExecutionServiceDep,
    answers: AnswerGenerationServiceDep,
    policy: PolicyDep,
    settings: SettingsDep,
    response: Response,
) -> ArtifactList:
    _no_store(response)
    message = await service.owned_message(principal.user, message_id)
    services = PipelineServices(understanding=None, generation=generation, validation=validation,
                                executions=executions, answers=answers, visualizations=None, policy=policy,
                                limiter=None, settings=settings)
    return await ArtifactResolver(session, services).list_artifacts(principal.user, message.id)


@router.post("/messages/{message_id}/cancel", response_model=MessageView, responses=_ERRORS,
             summary="Cancel a reply before its query is sent to the company API")
async def cancel_message(message_id: uuid.UUID, principal: CanChat, service: MessagesDep,
                         response: Response) -> MessageView:
    _no_store(response)
    return await service.cancel(principal.user, message_id)


@router.post("/messages/{message_id}/regenerate-answer", response_model=MessageView,
             status_code=status.HTTP_202_ACCEPTED, responses=_ERRORS,
             summary="Write the answer again from the stored result (the query is not run again)")
async def regenerate_answer(
    message_id: uuid.UUID,
    principal: CanChat,
    service: MessagesDep,
    answers: AnswerGenerationServiceDep,
    limiter: RateLimiterDep,
    limits: LimitsDep,
    request: Request,
    response: Response,
) -> MessageView:
    _no_store(response)
    runner = _runner(request)
    result = limiter.hit(f"chat:{principal.user.id}", limit=limits.rate_limit_per_user, window_seconds=RATE_WINDOW_SECONDS)
    if not result.allowed:
        raise TooManyRequestsError(result.retry_after_seconds)

    async def left(execution_id: uuid.UUID) -> int:
        return (await answers.list_for_execution(principal.user, execution_id)).regenerations_left

    view = await service.request_answer_regeneration(principal.user, message_id, left)
    runner.submit_answer_regeneration(view.id)
    return view


# --- status stream ----------------------------------------------------------------------------------------


def _sse(event: Any) -> str:
    data = json.dumps(event.model_dump(mode="json"), separators=(",", ":"), ensure_ascii=False)
    return f"id: {event.id}\nevent: {event.event_type}\ndata: {data}\n\n"


@router.get("/messages/{message_id}/events", responses={**_ERRORS, 200: {"content": {"text/event-stream": {}}}},
            summary="Status events of a reply as Server-Sent Events (replayed after `after`)")
async def message_events(
    message_id: uuid.UUID,
    principal: CanChat,
    service: MessagesDep,
    limits: LimitsDep,
    request: Request,
    after: Annotated[int, Query(ge=0)] = 0,
) -> StreamingResponse:
    """Events with a sequence above ``after`` (or the ``Last-Event-ID`` header), then new ones as they happen.

    The stream ends when the reply is finished, or after ``CHAT_STREAM_MAX_SECONDS`` (the client reconnects
    with the last event id, or reads the message). Disconnecting never cancels or changes the reply.
    """
    await service.owned_message(principal.user, message_id)  # 404 before anything is streamed
    last_header = request.headers.get("last-event-id", "")
    if last_header.rpartition(":")[2].isdigit():
        after = max(after, int(last_header.rpartition(":")[2]))
    database = request.app.state.database
    notifier = getattr(request.app.state, "chat_notifier", None)
    user = principal.user
    clock = getattr(request.app.state, "chat_clock", None)

    async def stream() -> AsyncIterator[str]:
        last = after
        deadline = time.monotonic() + limits.stream_max_seconds
        quiet_since = time.monotonic()
        yield "retry: 2000\n\n"
        while True:
            async with database.session() as session:
                reader = ChatMessageService(session, limits=limits, clock=clock)
                try:
                    events = await reader.events(user, message_id, last)
                    message = await reader.owned_message(user, message_id)
                except Exception:  # noqa: BLE001 - deleted meanwhile, or the database is gone: end the stream
                    return
                active = message.status in ACTIVE
            for event in events:
                last = event.sequence
                quiet_since = time.monotonic()
                yield _sse(event)
            if not active and not events:
                return
            if time.monotonic() >= deadline or await request.is_disconnected():
                return
            if time.monotonic() - quiet_since >= STREAM_KEEPALIVE_SECONDS:
                quiet_since = time.monotonic()
                yield ": keep-alive\n\n"
            if notifier is not None:
                await notifier.wait(message_id, STREAM_POLL_SECONDS)
            else:
                await asyncio.sleep(STREAM_POLL_SECONDS)

    return StreamingResponse(stream(), media_type="text/event-stream", headers={
        "Cache-Control": "no-store", "X-Accel-Buffering": "no"})


# --- search -----------------------------------------------------------------------------------------------


@router.get("/search", response_model=SearchPage, responses=_ERRORS, summary="Search your conversation history")
async def search(
    principal: CanChat,
    service: MessagesDep,
    executions: QueryExecutionServiceDep,
    response: Response,
    q: Annotated[str, Query(min_length=1, max_length=200)],
    status_filter: Annotated[Literal["active", "archived", "all"], Query(alias="session_status")] = "all",
    message_status: Annotated[list[Literal["pending", "processing", "awaiting_clarification", "completed", "failed",
                                           "cancelled"]] | None, Query()] = None,
    schema_source_id: uuid.UUID | None = None,
    date_from: datetime | None = None,
    date_to: datetime | None = None,
    offset: Annotated[int, Query(ge=0, le=10_000)] = 0,
    limit: Annotated[int, Query(ge=1, le=50)] = 20,
) -> SearchPage:
    _no_store(response)
    statuses = ("active", "archived") if status_filter == "all" else (status_filter,)
    query = MessageSearch(user_id=principal.user.id, query=q, session_statuses=statuses,
                          schema_source_id=schema_source_id, message_statuses=tuple(message_status or ()),
                          date_from=date_from, date_to=date_to)
    return await service.search(principal.user, query, offset=offset, limit=limit, delivery=executions.authorize_access)
