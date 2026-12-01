"""Writes Module 17 administration audit records (``admin_audit_events``).

Records are written in the caller's transaction, so a record exists exactly when
the change it describes was committed. Details pass through ``redact_metadata``
first: no secret can reach the table or the log line, whatever a caller passes.
"""

import logging
import uuid
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from app.admin.audit.redaction import redact_metadata
from app.core.logging import get_request_id
from app.models.admin_audit import AdminAuditEvent

logger = logging.getLogger("app.audit")


class AdminAuditRecorder:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def record(
        self,
        event_type: str,
        *,
        actor_user_id: uuid.UUID | None,
        outcome: str = "success",
        resource_type: str | None = None,
        resource_id: str | None = None,
        ip_address: str | None = None,
        details: dict[str, Any] | None = None,
    ) -> AdminAuditEvent:
        safe = redact_metadata(details or {})
        event = AdminAuditEvent(
            event_type=event_type,
            actor_user_id=actor_user_id,
            outcome=outcome,
            resource_type=resource_type,
            resource_id=resource_id[:128] if resource_id else None,
            request_id=get_request_id(),
            ip_address=ip_address,
            details=safe,
        )
        self._session.add(event)
        await self._session.flush()
        logger.info(
            "Administration event",
            extra={"event": f"admin.{event_type}", "outcome": outcome, "resource_type": resource_type,
                   "resource_id": resource_id, "actor_user_id": str(actor_user_id) if actor_user_id else None},
        )
        return event
