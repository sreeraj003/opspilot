"""Usage monitoring from persisted records only (Module 17).

Sources: ``ai_usage_records`` (Module 08), ``sql_execution_records`` (Module 12),
``external_api_connectors`` and ``connector_audit_events`` (Module 07),
``export_jobs`` and ``export_events`` (Module 16), ``auth_events`` and
``users`` (Module 03), ``question_understanding_events`` (Module 09).

Nothing is estimated. Token totals are sums of what providers reported and are
``null`` when no request in the range reported any; averages are ``null`` with
no data; monetary cost is always unavailable (OpsPilot has no trustworthy price
list). Every query is limited to a validated date range and uses the tables'
``created_at`` indexes.
"""

from datetime import UTC, datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy import and_, distinct, func, literal, select, union_all
from sqlalchemy.ext.asyncio import AsyncSession

from app.admin.audit.service import AuditFilter, AuditLogService
from app.admin.ranges import DateRange
from app.admin.usage.schemas import (
    AIOperationUsage,
    AIProviderUsage,
    AIUsageSummary,
    ConnectorHealth,
    ConnectorHealthList,
    ConnectorUsageSummary,
    ExportFormatUsage,
    ExportUsageSummary,
    QueryUsageSummary,
    RecentError,
    Timeseries,
    TimeseriesPoint,
    Unavailable,
    UsageSummary,
    UserActivitySummary,
)
from app.models.ai_usage import AIUsageRecord
from app.models.auth_event import AuthEvent, AuthEventType
from app.models.business_term import QuestionUnderstandingEvent
from app.models.connector import ConnectorAuditEvent, ConnectorOperation, ExternalAPIConnector
from app.models.export_job import ExportEvent, ExportJob
from app.models.sql_execution import SQLExecutionRecord
from app.models.user import User

MAX_SUMMARY_DAYS = 366
MAX_HOURLY_DAYS = 14
MAX_CONNECTORS = 200
NO_COST = Unavailable(reason="OpsPilot does not calculate monetary cost: provider prices are not known to it.")
CONNECTOR_CALLS = (ConnectorOperation.EXECUTED, ConnectorOperation.TESTED)
FINISHED_DISPATCHED = ("succeeded", "failed", "timed_out", "outcome_unknown")

METRIC_UNITS = {
    "ai_requests": "requests", "ai_failures": "requests", "ai_tokens": "tokens", "ai_latency_avg": "ms",
    "query_executions": "executions", "query_failures": "executions", "query_latency_avg": "ms",
    "connector_requests": "requests", "connector_failures": "requests", "exports": "exports",
    "export_failures": "exports", "active_users": "users", "sign_ins": "sign-ins", "failed_sign_ins": "sign-ins",
}
# Metrics whose empty bucket is "no data" (null), not zero.
AVERAGE_METRICS = frozenset({"ai_latency_avg", "query_latency_avg", "ai_tokens"})


def _rate(part: int, whole: int) -> float | None:
    return round(part / whole, 4) if whole else None


def _num(value: Any) -> float | None:
    return round(float(value), 1) if value is not None else None


def _in_range(column: Any, r: DateRange) -> Any:
    return and_(column >= r.start, column < r.end)


class UsageMonitoringService:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    # --- summary -------------------------------------------------------------------------------------------

    async def summary(self, r: DateRange) -> UsageSummary:
        ai = await self._ai(r)
        queries = await self._queries(r)
        connectors = await self._connectors(r)
        exports = await self._exports(r)
        users = await self._users(r)
        errors = ai.failed + queries.failed + queries.timed_out + queries.outcome_unknown + connectors.failures \
            + exports.failed + users.failed_sign_ins
        return UsageSummary(date_from=r.start, date_to=r.end, ai=ai, queries=queries, connectors=connectors,
                            exports=exports, users=users, errors=errors)

    async def _ai(self, r: DateRange) -> AIUsageSummary:
        m = AIUsageRecord
        has_usage = m.input_tokens.is_not(None) | m.output_tokens.is_not(None) | m.total_tokens.is_not(None)
        where = _in_range(m.created_at, r)
        row = (await self._session.execute(select(
            func.count(),
            func.count().filter(m.status == "success"),
            func.count().filter(m.status == "failure"),
            func.avg(m.latency_ms),
            func.percentile_cont(0.95).within_group(m.latency_ms),
            func.count().filter(has_usage),
            func.sum(m.input_tokens),
            func.sum(m.output_tokens),
            # A provider that reports input and output but no total: the total is their sum, still reported data.
            func.sum(func.coalesce(m.total_tokens, m.input_tokens + m.output_tokens)),
        ).where(where))).one()
        requests, ok, failed, avg_latency, p95, with_usage, input_tokens, output_tokens, total_tokens = row
        by_provider = (await self._session.execute(
            select(m.provider, m.model, func.count(), func.count().filter(m.status == "failure"),
                   func.count().filter(has_usage),
                   func.sum(func.coalesce(m.total_tokens, m.input_tokens + m.output_tokens)))
            .where(where).group_by(m.provider, m.model).order_by(func.count().desc()).limit(50)
        )).all()
        by_operation = (await self._session.execute(
            select(m.operation, func.count(), func.count().filter(m.status == "failure"))
            .where(where).group_by(m.operation).order_by(func.count().desc()).limit(50)
        )).all()
        available = with_usage > 0
        return AIUsageSummary(
            requests=requests, successful=ok, failed=failed, success_rate=_rate(ok, requests),
            avg_latency_ms=_num(avg_latency), p95_latency_ms=_num(p95), requests_with_usage=with_usage,
            token_usage_available=available,
            input_tokens=int(input_tokens) if available and input_tokens is not None else None,
            output_tokens=int(output_tokens) if available and output_tokens is not None else None,
            total_tokens=int(total_tokens) if available and total_tokens is not None else None,
            token_coverage=_rate(with_usage, requests), cost=NO_COST,
            by_provider=[AIProviderUsage(provider=p, model=mo, requests=n, failed=f, requests_with_usage=u,
                                         total_tokens=int(t) if u and t is not None else None)
                         for p, mo, n, f, u, t in by_provider],
            by_operation=[AIOperationUsage(operation=o, requests=n, failed=f) for o, n, f in by_operation],
        )

    async def _queries(self, r: DateRange) -> QueryUsageSummary:
        m = SQLExecutionRecord
        s = m.execution_status
        row = (await self._session.execute(select(
            func.count(),
            *(func.count().filter(s == status) for status in
              ("succeeded", "failed", "timed_out", "outcome_unknown", "rejected", "cancelled")),
            func.count().filter(s.in_(("pending", "running"))),
            func.avg(m.duration_ms).filter(s.in_(FINISHED_DISPATCHED)),
            func.percentile_cont(0.95).within_group(m.duration_ms).filter(s.in_(FINISHED_DISPATCHED)),
            func.coalesce(func.sum(m.rows_returned).filter(s == "succeeded"), 0),
        ).where(_in_range(m.created_at, r)))).one()
        total, ok, failed, timed_out, unknown, rejected, cancelled, running, avg_d, p95_d, rows = row
        return QueryUsageSummary(
            executions=total, succeeded=ok, failed=failed, timed_out=timed_out, outcome_unknown=unknown,
            rejected=rejected, cancelled=cancelled, in_progress=running,
            success_rate=_rate(ok, ok + failed + timed_out + unknown), avg_duration_ms=_num(avg_d),
            p95_duration_ms=_num(p95_d), rows_returned=int(rows),
        )

    async def _connectors(self, r: DateRange) -> ConnectorUsageSummary:
        c = ExternalAPIConnector
        configured, active, passed, failed_test = (await self._session.execute(select(
            func.count(), func.count().filter(c.is_active), func.count().filter(c.last_test_status == "passed"),
            func.count().filter(c.last_test_status == "failed"),
        ).where(c.deleted_at.is_(None)))).one()
        e = ConnectorAuditEvent
        requests, failures, rejected, avg_d = (await self._session.execute(select(
            func.count(), func.count().filter(e.status == "failure"), func.count().filter(e.status == "rejected"),
            func.avg(e.duration_ms),
        ).where(_in_range(e.created_at, r), e.operation_type.in_(CONNECTOR_CALLS)))).one()
        return ConnectorUsageSummary(
            configured=configured, active=active, last_test_passed=passed, last_test_failed=failed_test,
            untested=configured - passed - failed_test, requests=requests, failures=failures, rejected=rejected,
            failure_rate=_rate(failures, requests), avg_duration_ms=_num(avg_d),
        )

    async def _exports(self, r: DateRange) -> ExportUsageSummary:
        j = ExportJob
        where = _in_range(j.created_at, r)
        row = (await self._session.execute(select(
            func.count(),
            *(func.count().filter(j.status == s) for s in ("completed", "failed", "cancelled", "expired", "revoked")),
            func.count().filter(j.status.in_(("pending", "running"))),
        ).where(where))).one()
        downloads = int(await self._session.scalar(select(func.count()).select_from(ExportEvent).where(
            _in_range(ExportEvent.created_at, r), ExportEvent.event_type == "export_downloaded")) or 0)
        formats = (await self._session.execute(
            select(j.export_format, func.count(), func.count().filter(j.status == "failed"))
            .where(where).group_by(j.export_format).order_by(j.export_format)
        )).all()
        total, completed, failed, cancelled, expired, revoked, running = row
        return ExportUsageSummary(
            requested=total, completed=completed, failed=failed, cancelled=cancelled, expired=expired,
            revoked=revoked, in_progress=running, downloads=downloads,
            by_format=[ExportFormatUsage(format=f, requested=n, failed=x) for f, n, x in formats],
        )

    def _activity(self, r: DateRange) -> Any:
        """(user_id, created_at) of every recorded user activity in the range."""
        a = AuthEvent
        parts = [
            select(a.user_id.label("user_id"), a.created_at.label("at")).where(
                _in_range(a.created_at, r), a.event_type == AuthEventType.LOGIN_SUCCEEDED, a.user_id.is_not(None)),
            select(AIUsageRecord.user_id, AIUsageRecord.created_at).where(
                _in_range(AIUsageRecord.created_at, r), AIUsageRecord.user_id.is_not(None)),
            select(SQLExecutionRecord.user_id, SQLExecutionRecord.created_at).where(
                _in_range(SQLExecutionRecord.created_at, r)),
            select(ExportJob.user_id, ExportJob.created_at).where(_in_range(ExportJob.created_at, r)),
            select(QuestionUnderstandingEvent.user_id, QuestionUnderstandingEvent.created_at).where(
                _in_range(QuestionUnderstandingEvent.created_at, r), QuestionUnderstandingEvent.user_id.is_not(None)),
        ]
        return union_all(*parts).subquery("activity")

    async def _users(self, r: DateRange) -> UserActivitySummary:
        activity = self._activity(r)
        active = int(await self._session.scalar(select(func.count(distinct(activity.c.user_id)))) or 0)
        a = AuthEvent
        sign_ins, failed = (await self._session.execute(select(
            func.count().filter(a.event_type == AuthEventType.LOGIN_SUCCEEDED),
            func.count().filter(a.event_type == AuthEventType.LOGIN_FAILED),
        ).where(_in_range(a.created_at, r), a.event_type.in_((AuthEventType.LOGIN_SUCCEEDED,
                                                               AuthEventType.LOGIN_FAILED))))).one()
        accounts, active_accounts = (await self._session.execute(select(
            func.count(), func.count().filter(User.is_active)).where(User.deleted_at.is_(None)))).one()
        return UserActivitySummary(active_users=active, sign_ins=sign_ins, failed_sign_ins=failed,
                                   accounts=accounts, active_accounts=active_accounts)

    # --- time series ---------------------------------------------------------------------------------------

    def _series_source(self, metric: str, r: DateRange) -> tuple[Any, Any, Any]:
        """(timestamp column, value expression, where clause) for one metric."""
        u, x, c, j, a = AIUsageRecord, SQLExecutionRecord, ConnectorAuditEvent, ExportJob, AuthEvent
        failed_x = x.execution_status.in_(("failed", "timed_out", "outcome_unknown"))
        tokens = func.coalesce(u.total_tokens, u.input_tokens + u.output_tokens)
        table: dict[str, tuple[Any, Any, Any]] = {
            "ai_requests": (u.created_at, func.count(), _in_range(u.created_at, r)),
            "ai_failures": (u.created_at, func.count(), and_(_in_range(u.created_at, r), u.status == "failure")),
            "ai_tokens": (u.created_at, func.sum(tokens), _in_range(u.created_at, r)),
            "ai_latency_avg": (u.created_at, func.avg(u.latency_ms), _in_range(u.created_at, r)),
            "query_executions": (x.created_at, func.count(), _in_range(x.created_at, r)),
            "query_failures": (x.created_at, func.count(), and_(_in_range(x.created_at, r), failed_x)),
            "query_latency_avg": (x.created_at, func.avg(x.duration_ms),
                                  and_(_in_range(x.created_at, r), x.execution_status.in_(FINISHED_DISPATCHED))),
            "connector_requests": (c.created_at, func.count(),
                                   and_(_in_range(c.created_at, r), c.operation_type.in_(CONNECTOR_CALLS))),
            "connector_failures": (c.created_at, func.count(), and_(_in_range(c.created_at, r),
                                                                    c.operation_type.in_(CONNECTOR_CALLS),
                                                                    c.status == "failure")),
            "exports": (j.created_at, func.count(), _in_range(j.created_at, r)),
            "export_failures": (j.created_at, func.count(), and_(_in_range(j.created_at, r), j.status == "failed")),
            "sign_ins": (a.created_at, func.count(), and_(_in_range(a.created_at, r),
                                                         a.event_type == AuthEventType.LOGIN_SUCCEEDED)),
            "failed_sign_ins": (a.created_at, func.count(), and_(_in_range(a.created_at, r),
                                                                a.event_type == AuthEventType.LOGIN_FAILED)),
        }
        return table[metric]

    async def timeseries(self, metric: str, r: DateRange, interval: str, timezone: str) -> Timeseries:
        zone = ZoneInfo(timezone)
        if metric == "active_users":
            activity = self._activity(r)
            at, value, where = activity.c.at, func.count(distinct(activity.c.user_id)), literal(True)
        else:
            at, value, where = self._series_source(metric, r)
        bucket = func.date_trunc(interval, func.timezone(timezone, at)).label("bucket")
        rows = (await self._session.execute(select(bucket, value).where(where).group_by(bucket))).all()
        measured: dict[datetime, Any] = {b.replace(tzinfo=None): v for b, v in rows}
        points: list[TimeseriesPoint] = []
        for start_local in _buckets(r, interval, zone):
            raw = measured.get(start_local.replace(tzinfo=None))
            if raw is None:
                number = None if metric in AVERAGE_METRICS else 0.0
            else:
                number = round(float(raw), 1)
            points.append(TimeseriesPoint(bucket_start=start_local.astimezone(UTC), value=number))
        return Timeseries(metric=metric, interval=interval, timezone=timezone, unit=METRIC_UNITS[metric],  # type: ignore[arg-type]
                          date_from=r.start, date_to=r.end, points=points)

    # --- connectors ----------------------------------------------------------------------------------------

    async def connector_health(self, r: DateRange) -> ConnectorHealthList:
        e = ConnectorAuditEvent
        stats = (
            select(
                e.connector_id.label("connector_id"),
                func.count().label("requests"),
                func.count().filter(e.status == "failure").label("failures"),
                func.count().filter(e.status == "rejected").label("rejected"),
                func.avg(e.duration_ms).label("avg_duration"),
                func.max(e.created_at).filter(e.status == "failure").label("last_failure"),
            )
            .where(_in_range(e.created_at, r), e.operation_type.in_(CONNECTOR_CALLS), e.connector_id.is_not(None))
            .group_by(e.connector_id)
            .subquery()
        )
        c = ExternalAPIConnector
        rows = (await self._session.execute(
            select(c, stats.c.requests, stats.c.failures, stats.c.rejected, stats.c.avg_duration, stats.c.last_failure)
            .outerjoin(stats, stats.c.connector_id == c.id)
            .where(c.deleted_at.is_(None))
            .order_by(c.is_active.desc(), func.lower(c.name))
            .limit(MAX_CONNECTORS + 1)
        )).all()
        items = []
        for connector, requests, failures, rejected, avg_duration, last_failure in rows[:MAX_CONNECTORS]:
            requests, failures, rejected = int(requests or 0), int(failures or 0), int(rejected or 0)
            items.append(ConnectorHealth(
                id=connector.id, name=connector.name, is_active=connector.is_active,
                last_test_status=connector.last_test_status, last_tested_at=connector.last_tested_at,
                last_error_category=connector.last_error_category, requests=requests, failures=failures,
                rejected=rejected, failure_rate=_rate(failures, requests), avg_duration_ms=_num(avg_duration),
                last_failure_at=last_failure,
            ))
        return ConnectorHealthList(date_from=r.start, date_to=r.end, items=items, truncated=len(rows) > MAX_CONNECTORS)

    # --- recent errors -------------------------------------------------------------------------------------

    async def recent_errors(self, r: DateRange, *, limit: int = 20) -> tuple[list[RecentError], int]:
        """Newest failed and denied audit records (no actor or metadata: those need audit.read)."""
        audit = AuditLogService(self._session, viewer_permissions=frozenset())
        items: list[RecentError] = []
        total = 0
        for outcome in ("failure", "denied"):
            page = await audit.search(AuditFilter(range=r, outcome=outcome), offset=0, limit=limit)
            total += page.total
            items.extend(RecentError(source=i.source, source_label=i.source_label, action=i.action,
                                     outcome=outcome, occurred_at=i.occurred_at, resource_type=i.resource_type,  # type: ignore[arg-type]
                                     record_id=i.id) for i in page.items)
        items.sort(key=lambda i: i.occurred_at, reverse=True)
        return items[:limit], total


def _buckets(r: DateRange, interval: str, zone: ZoneInfo) -> list[datetime]:
    """Bucket starts (aware, in ``zone``) covering the range, matching PostgreSQL's date_trunc in that zone."""
    start = r.start.astimezone(zone)
    start = start.replace(minute=0, second=0, microsecond=0)
    if interval == "day":
        start = start.replace(hour=0)
    end = r.end.astimezone(zone)
    step = timedelta(hours=1) if interval == "hour" else timedelta(days=1)
    buckets: list[datetime] = []
    current = start.replace(tzinfo=None)
    while True:
        aware = current.replace(tzinfo=zone)
        if aware >= end:
            break
        buckets.append(aware)
        current += step
    return buckets

