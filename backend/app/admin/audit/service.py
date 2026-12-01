"""Audit log explorer: search and record details across every audit table (Module 17).

Queries are bounded three ways: a required date range (at most
``MAX_RANGE_DAYS``), a page size of at most 100 with a bounded offset, and a
total count that stops at ``TOTAL_LIMIT``. Each source's branch carries the
filters and its own ``ORDER BY created_at DESC LIMIT offset+limit``, so
PostgreSQL reads only the newest matching rows of each table through its
``created_at`` index.

Access: the routes require ``audit.read``. A source with a ``detail_permission``
(SQL security reasons) shows its metadata only to holders of that permission,
and actor names and emails are shown only to viewers who may read users.
Everything returned passes through ``redact_metadata``.
"""

import uuid
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import Select, Text, and_, func, literal, select, union_all
from sqlalchemy.ext.asyncio import AsyncSession

from app.admin.audit.redaction import redact_metadata
from app.admin.audit.schemas import (
    AuditActor,
    AuditFacets,
    AuditPage,
    AuditRecordDetail,
    AuditRecordRead,
    AuditSourceRead,
)
from app.admin.audit.sources import OUTCOMES, SOURCE_BY_NAME, SOURCES, AuditSource
from app.admin.ranges import DateRange
from app.core.authorization import Permission
from app.core.exceptions import NotFoundError
from app.models.user import User

MAX_RANGE_DAYS = 366
DEFAULT_RANGE_DAYS = 7
TOTAL_LIMIT = 10_000
MAX_OFFSET = 10_000


class AuditRecordNotFoundError(NotFoundError):
    message = "The audit record was not found."


@dataclass(frozen=True, slots=True)
class AuditFilter:
    range: DateRange
    source: str | None = None
    category: str | None = None
    action: str | None = None
    actor_user_id: uuid.UUID | None = None
    outcome: str | None = None
    resource_type: str | None = None
    resource_id: str | None = None


class AuditLogService:
    def __init__(self, session: AsyncSession, *, viewer_permissions: frozenset[Permission]) -> None:
        self._session = session
        self._permissions = viewer_permissions

    # --- search --------------------------------------------------------------------------------------------

    def _sources(self, f: AuditFilter) -> list[AuditSource]:
        sources = [s for s in SOURCES if (f.source is None or s.name == f.source)
                   and (f.category is None or s.category == f.category)]
        if f.action:
            sources = [s for s in sources if not s.actions or f.action in s.actions]
        return sources

    @staticmethod
    def _conditions(source: AuditSource, f: AuditFilter) -> list[Any]:
        p = source.project()
        m = source.model
        conditions: list[Any] = [m.created_at >= f.range.start, m.created_at < f.range.end]
        if f.action:
            conditions.append(p.action == f.action)
        if f.actor_user_id:
            conditions.append(p.actor == f.actor_user_id)
        if f.outcome:
            conditions.append(p.outcome == f.outcome)
        if f.resource_type:
            conditions.append(p.resource_type == f.resource_type)
        if f.resource_id:
            conditions.append(p.resource_id == f.resource_id)
        return conditions

    @staticmethod
    def _branch(source: AuditSource, conditions: list[Any]) -> Select[Any]:
        p = source.project()
        m = source.model
        return select(
            literal(source.name, Text).label("source"),
            m.id.label("id"),
            m.created_at.label("occurred_at"),
            p.action.label("action"),
            p.actor.label("actor_user_id"),
            p.subject.label("subject_user_id"),
            p.resource_type.label("resource_type"),
            p.resource_id.label("resource_id"),
            p.outcome.label("outcome"),
            p.request_id.label("request_id"),
        ).where(and_(*conditions))

    async def search(self, f: AuditFilter, *, offset: int, limit: int) -> AuditPage:
        sources = self._sources(f)
        if not sources:
            return AuditPage(items=[], total=0, total_is_lower_bound=False, offset=offset, limit=limit,
                             date_from=f.range.start, date_to=f.range.end)
        window = offset + limit
        branches = []
        counts = []
        for source in sources:
            conditions = self._conditions(source, f)
            m = source.model
            branches.append(self._branch(source, conditions).order_by(m.created_at.desc(), m.id.desc()).limit(window))
            counts.append(select(literal(1).label("one")).select_from(m).where(and_(*conditions)).limit(TOTAL_LIMIT + 1))
        rows_query = union_all(*branches).subquery("audit")
        rows = (await self._session.execute(
            select(rows_query).order_by(rows_query.c.occurred_at.desc(), rows_query.c.id.desc()).offset(offset).limit(limit)
        )).mappings().all()
        counted = union_all(*counts).subquery("matches")
        total = int(await self._session.scalar(
            select(func.count()).select_from(select(counted.c.one).limit(TOTAL_LIMIT + 1).subquery())) or 0)
        actors = await self._actors({r["actor_user_id"] for r in rows if r["actor_user_id"]})
        return AuditPage(
            items=[self._record(r, actors) for r in rows],
            total=min(total, TOTAL_LIMIT), total_is_lower_bound=total > TOTAL_LIMIT,
            offset=offset, limit=limit, date_from=f.range.start, date_to=f.range.end,
        )

    # --- detail --------------------------------------------------------------------------------------------

    async def detail(self, record_id: str) -> AuditRecordDetail:
        source_name, _, raw_id = record_id.partition(":")
        source = SOURCE_BY_NAME.get(source_name)
        try:
            row_id = uuid.UUID(raw_id)
        except ValueError:
            raise AuditRecordNotFoundError() from None
        if source is None:
            raise AuditRecordNotFoundError()
        m = source.model
        row = (await self._session.execute(self._branch(source, [m.id == row_id]))).mappings().one_or_none()
        entity = await self._session.get(m, row_id)
        if row is None or entity is None:
            raise AuditRecordNotFoundError()
        actors = await self._actors({row["actor_user_id"]} if row["actor_user_id"] else set())
        base = self._record(row, actors)
        restricted = source.detail_permission is not None and source.detail_permission not in self._permissions
        metadata: dict[str, Any] = {}
        if not restricted:
            for column in m.__table__.columns:
                if column.name in ("id", "created_at") or column.name in source.hidden_columns:
                    continue
                metadata[column.name] = _jsonable(getattr(entity, column.key))
            metadata = redact_metadata(metadata)
        return AuditRecordDetail(**base.model_dump(), metadata=metadata, metadata_restricted=restricted)

    # --- facets --------------------------------------------------------------------------------------------

    @staticmethod
    def facets() -> AuditFacets:
        return AuditFacets(
            sources=[AuditSourceRead(name=s.name, label=s.label, category=s.category, actions=sorted(s.actions))
                     for s in SOURCES],
            outcomes=list(OUTCOMES),  # type: ignore[arg-type]
            max_range_days=MAX_RANGE_DAYS,
            default_range_days=DEFAULT_RANGE_DAYS,
        )

    # --- helpers -------------------------------------------------------------------------------------------

    async def _actors(self, ids: set[uuid.UUID]) -> dict[uuid.UUID, AuditActor]:
        if not ids:
            return {}
        if Permission.USERS_READ not in self._permissions:
            return {i: AuditActor(id=i) for i in ids}
        rows = (await self._session.execute(select(User.id, User.email, User.full_name).where(User.id.in_(ids)))).all()
        found = {r.id: AuditActor(id=r.id, email=r.email, full_name=r.full_name) for r in rows}
        return {i: found.get(i, AuditActor(id=i)) for i in ids}

    @staticmethod
    def _record(row: Any, actors: dict[uuid.UUID, AuditActor]) -> AuditRecordRead:
        source = SOURCE_BY_NAME[row["source"]]
        actor_id = row["actor_user_id"]
        return AuditRecordRead(
            id=f"{source.name}:{row['id']}", source=source.name, source_label=source.label, category=source.category,
            occurred_at=row["occurred_at"], action=row["action"], outcome=row["outcome"],
            actor=actors.get(actor_id) if actor_id else None, subject_user_id=row["subject_user_id"],
            resource_type=row["resource_type"], resource_id=row["resource_id"],
            request_id=redact_metadata(row["request_id"]) if row["request_id"] else None,
        )


def _jsonable(value: Any) -> Any:
    if isinstance(value, uuid.UUID):
        return str(value)
    if isinstance(value, datetime):
        return value.isoformat()
    if isinstance(value, Decimal):
        return float(value)
    return value
