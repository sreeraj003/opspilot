"""Audit and usage retention (Module 17).

Removes audit records older than ``audit_retention_days`` and AI usage records
older than ``usage_retention_days`` (Retention settings). Both are off by default
(records are kept forever) and have floors (90 and 30 days), so a mistyped
setting cannot erase recent history.

Safety:

* Audit tables refuse ``DELETE`` unless the transaction sets
  ``opspilot.audit_retention`` (trigger ``audit_records_protect``, migration
  0014). Only this service sets it, so no other code path, and no ordinary
  user, can remove audit records.
* Removal runs in batches of ``BATCH_SIZE`` rows, each in its own short
  transaction, and stops after ``MAX_ROWS_PER_TABLE`` rows per table per run;
  the next run continues.
* Every run that removes something, and every run started by an administrator,
  is recorded as ``audit_retention_applied`` with the counts.
"""

import asyncio
import contextlib
import logging
import uuid
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.admin.audit.recorder import AdminAuditRecorder
from app.admin.audit.schemas import RetentionRunResult, RetentionStatus, RetentionTableStatus
from app.admin.audit.sources import AUDIT_TABLES
from app.admin.settings.overrides import load_overrides
from app.core.config import Settings
from app.database.transaction import transaction
from app.models.admin_audit import AdminAuditEvent, AdminAuditEventType

logger = logging.getLogger("app.audit")

USAGE_TABLES: tuple[str, ...] = ("ai_usage_records",)
BATCH_SIZE = 5000
MAX_ROWS_PER_TABLE = 50_000
COUNT_LIMIT = 100_000
GUARD_SETTING = "opspilot.audit_retention"


class AuditRetentionService:
    def __init__(self, session: AsyncSession, settings: Settings, *, clock: Callable[[], datetime] | None = None) -> None:
        self._session = session
        self._settings = settings
        self._clock = clock or (lambda: datetime.now(UTC))

    async def _periods(self) -> tuple[int | None, int | None]:
        stored = await load_overrides(self._session, None, self._settings)
        return stored.value("retention", "audit_retention_days"), stored.value("retention", "usage_retention_days")

    def _cutoff(self, days: int | None) -> datetime | None:
        return self._clock() - timedelta(days=days) if days else None

    async def _expired(self, table: str, cutoff: datetime) -> int:
        statement = text(f"SELECT count(*) FROM (SELECT 1 FROM {table} WHERE created_at < :cutoff LIMIT :cap) AS t")  # noqa: S608
        return int(await self._session.scalar(statement, {"cutoff": cutoff, "cap": COUNT_LIMIT + 1}) or 0)

    async def status(self) -> RetentionStatus:
        audit_days, usage_days = await self._periods()
        audit_cutoff, usage_cutoff = self._cutoff(audit_days), self._cutoff(usage_days)
        tables: list[RetentionTableStatus] = []
        for kind, names, cutoff in (("audit", AUDIT_TABLES, audit_cutoff), ("usage", USAGE_TABLES, usage_cutoff)):
            for table in names:
                count = await self._expired(table, cutoff) if cutoff else 0
                tables.append(RetentionTableStatus(table=table, kind=kind, expired_records=min(count, COUNT_LIMIT),
                                                   expired_is_lower_bound=count > COUNT_LIMIT))
        last_run = await self._session.scalar(
            select(func.max(AdminAuditEvent.created_at)).where(
                AdminAuditEvent.event_type == AdminAuditEventType.RETENTION_APPLIED))
        await self._session.commit()
        return RetentionStatus(audit_retention_days=audit_days, usage_retention_days=usage_days,
                               audit_cutoff=audit_cutoff, usage_cutoff=usage_cutoff, tables=tables, last_run_at=last_run)

    async def _delete(self, table: str, cutoff: datetime) -> tuple[int, bool]:
        deleted = 0
        while deleted < MAX_ROWS_PER_TABLE:
            batch = min(BATCH_SIZE, MAX_ROWS_PER_TABLE - deleted)
            async with transaction(self._session):
                await self._session.execute(text("SELECT set_config(:name, 'on', true)"), {"name": GUARD_SETTING})
                result: Any = await self._session.execute(
                    text(f"DELETE FROM {table} WHERE id IN (SELECT id FROM {table} WHERE created_at < :cutoff "  # noqa: S608
                         "ORDER BY created_at LIMIT :batch)"),
                    {"cutoff": cutoff, "batch": batch},
                )
            count = int(result.rowcount or 0)
            deleted += count
            if count < batch:
                return deleted, True
        return deleted, await self._expired(table, cutoff) == 0

    async def apply(self, *, actor_id: uuid.UUID | None = None, ip_address: str | None = None) -> RetentionRunResult:
        audit_days, usage_days = await self._periods()
        await self._session.commit()
        audit_cutoff, usage_cutoff = self._cutoff(audit_days), self._cutoff(usage_days)
        deleted: dict[str, int] = {}
        complete = True
        for names, cutoff in ((AUDIT_TABLES, audit_cutoff), (USAGE_TABLES, usage_cutoff)):
            if cutoff is None:
                continue
            for table in names:
                count, done = await self._delete(table, cutoff)
                complete = complete and done
                if count:
                    deleted[table] = count
        if actor_id is not None or deleted:
            async with transaction(self._session):
                await AdminAuditRecorder(self._session).record(
                    AdminAuditEventType.RETENTION_APPLIED, actor_user_id=actor_id, resource_type="audit_retention",
                    ip_address=ip_address,
                    details={"deleted": deleted, "complete": complete, "audit_retention_days": audit_days,
                             "usage_retention_days": usage_days, "automatic": actor_id is None},
                )
        logger.info("Audit retention applied", extra={"event": "audit.retention.applied",
                                                      "deleted_total": sum(deleted.values()), "complete": complete})
        return RetentionRunResult(deleted=deleted, complete=complete, audit_cutoff=audit_cutoff,
                                  usage_cutoff=usage_cutoff)


class AuditRetentionRunner:
    """Applies retention periodically in the API process (first run one interval after start)."""

    def __init__(self, database: Any, settings: Settings, *, interval_seconds: int) -> None:
        self._database = database
        self._settings = settings
        self._interval = interval_seconds
        self._task: asyncio.Task[None] | None = None

    def start(self) -> None:
        if self._interval > 0 and self._task is None:
            self._task = asyncio.get_running_loop().create_task(self._loop(), name="audit-retention")

    async def _loop(self) -> None:
        while True:
            await asyncio.sleep(self._interval)
            try:
                async with self._database.session() as session:
                    await AuditRetentionService(session, self._settings).apply()
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # noqa: BLE001 - the loop must survive one failed run
                logger.error("Audit retention run failed", extra={"event": "audit.retention.failed",
                                                                  "error_type": type(exc).__name__})

    async def stop(self) -> None:
        if self._task is not None:
            self._task.cancel()
            with contextlib.suppress(asyncio.CancelledError, Exception):
                await self._task
            self._task = None
