"""Housekeeping for conversations: stuck messages, expired clarifications, retention.

* A message still ``pending`` or ``processing`` after ``CHAT_PROCESSING_TIMEOUT_SECONDS``
  (for example after a restart) is marked ``failed``: ``interrupted``, or
  ``execution_outcome_unknown`` when it stopped while the query was being run.
  Nothing is re-run automatically.
* An unanswered clarification question older than ``CHAT_CLARIFICATION_TTL_MINUTES``
  is closed (``cancelled`` / ``clarification_expired``).
* Retention (Module 17 setting ``retention.conversation_retention_days``):
  conversations the user deleted are removed from the database at the next run;
  with a retention period, every conversation whose last activity is older than
  it is removed as well. Messages, artifact references and status events go
  with their conversation (the module records they point to follow their own
  retention). The conversation audit log (``chat_events``) is kept, and each
  removal is recorded there with its count.
"""

import logging
import uuid
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from sqlalchemy import delete, exists, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.admin.settings.overrides import load_overrides
from app.conversations.policies.limits import ChatLimits
from app.conversations.policies.pipeline import Failure, Stage, safe_message
from app.conversations.repositories.chat_repository import ChatRepository
from app.conversations.services.events import ChatNotifier, EventRecorder
from app.core.config import Settings
from app.database.transaction import transaction
from app.models.chat import ChatMessage, ChatSession

logger = logging.getLogger("app.conversations")

PURGE_BATCH = 200
PURGE_MAX_PER_RUN = 5000


@dataclass(frozen=True)
class SweepResult:
    interrupted: int = 0
    clarifications_expired: int = 0
    sessions_purged: int = 0


class ConversationMaintenance:
    def __init__(self, session: AsyncSession, settings: Settings, *, notifier: ChatNotifier | None = None,
                 clock: Callable[[], datetime] | None = None) -> None:
        self._session = session
        self._settings = settings
        self._limits = ChatLimits.from_settings(settings)
        self._repo = ChatRepository(session)
        self._events = EventRecorder(session, notifier)
        self._clock = clock or (lambda: datetime.now(UTC))

    async def retention_days(self) -> int | None:
        stored = await load_overrides(self._session, None, self._settings)
        value = stored.value("retention", "conversation_retention_days")
        return int(value) if isinstance(value, int) and value > 0 else None

    async def sweep(self, *, skip: Sequence[uuid.UUID] = ()) -> SweepResult:
        interrupted = await self.end_stale(skip=skip)
        now = self._clock()
        async with transaction(self._session):
            expired = await self._repo.expire_clarifications(
                now - timedelta(minutes=self._limits.clarification_ttl_minutes))
        purged = await self.purge()
        return SweepResult(interrupted=interrupted, clarifications_expired=expired, sessions_purged=purged)

    async def end_stale(self, *, skip: Sequence[uuid.UUID] = ()) -> int:
        cutoff = self._clock() - timedelta(seconds=self._limits.processing_timeout_seconds)
        count = 0
        async with transaction(self._session):
            for message in await self._repo.stale_active_messages(cutoff):
                if message.id in skip:
                    continue
                unknown = message.stage == Stage.EXECUTING_QUERY.value
                failure = Failure.EXECUTION_OUTCOME_UNKNOWN if unknown else Failure.INTERRUPTED
                message.status, message.failure_category = "failed", failure.value
                message.message_type, message.content = "error", safe_message(failure)
                message.completed_at = self._clock()
                await self._events.emit(message, Stage.FAILED.value, {"status": "failed",
                                                                      "failure_category": failure.value},
                                        commit=False)
                self._repo.audit("message_failed", session_id=message.session_id, message_id=message.id,
                                 user_id=message.user_id, stage=Stage.FAILED.value, status="failed",
                                 failure_category=failure.value, correlation_id=message.correlation_id,
                                 details={"swept": True})
                count += 1
        if count:
            logger.warning("Stuck conversation messages marked failed", extra={"event": "chat.messages_interrupted",
                                                                               "count": count})
        return count

    async def purge(self) -> int:
        days = await self.retention_days()
        older_than = self._clock() - timedelta(days=days) if days else None
        total = 0
        while total < PURGE_MAX_PER_RUN:
            async with transaction(self._session):
                ids = await self._purgeable(older_than)
                if not ids:
                    break
                await self._session.execute(delete(ChatSession).where(ChatSession.id.in_(ids))
                                            .execution_options(synchronize_session=False))
            total += len(ids)
            if len(ids) < PURGE_BATCH:
                break
        if total:
            async with transaction(self._session):
                self._repo.audit("sessions_purged", status="deleted",
                                 details={"sessions": total, "retention_days": days})
            # Without a retention period only conversations users deleted are removed.
            logger.info("Deleted or expired conversations removed", extra={"event": "chat.sessions_purged",
                                                                           "count": total, "retention_days": days,
                                                                           "user_deleted_only": days is None})
        return total

    async def _purgeable(self, older_than: datetime | None) -> list[uuid.UUID]:
        condition = ChatSession.status == "deleted"
        if older_than is not None:
            condition = condition | (ChatSession.last_message_at < older_than)
        busy = exists().where(ChatMessage.session_id == ChatSession.id,
                              ChatMessage.status.in_(("pending", "processing")))
        rows = (await self._session.execute(
            select(ChatSession.id).where(condition, ~busy).order_by(ChatSession.last_message_at)
            .limit(PURGE_BATCH).with_for_update(skip_locked=True)
        )).scalars().all()
        return list(rows)
