"""``ExportService``: authorized exports in, files out (Module 16).

Create (``create``):

1. System permissions, checked now: ``ai.sql.execute`` (viewing results) and,
   separately, ``ai.sql.result.export``; an answer also needs
   ``ai.answer.generate`` and a chart ``ai.visualization.use``.
2. The format must suit the content and be enabled by the administrator.
3. Ownership, delivery re-authorization, the data permission's export flag,
   integrity and the row limit (``ExportSourceLoader``).
4. Small exports are generated in the request (``immediate``); larger ones are
   queued for the background runner, which re-checks all of the above when it
   generates (permissions may change in between).
5. Generation runs in a worker thread under a time limit and a size limit; the
   file is stored under a random name with its SHA-256 and an expiry.

Download (``download``) re-checks the system permissions and re-authorizes the
execution's result under the user's current data permissions. If access was
revoked, the file is deleted and the export marked ``revoked``. Only the owner
can see, download or cancel an export; anyone else gets "not found".

Every request, generation, failure, denial, download, cancellation, expiry and
configuration change is written to ``export_events`` (ids, formats, counts and
codes only; never values, text, SQL or paths).
"""

import asyncio
import logging
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import func, select, update
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession

from app.ai.query_execution.services.execution_service import QueryExecutionService
from app.core.authorization import AuthorizationPolicy, Permission
from app.core.config import Settings
from app.core.logging import get_request_id
from app.database.transaction import transaction
from app.exports.config import SOURCE_FORMATS, ExportConfigStore, ExportConfigValues, ExportLimits
from app.exports.document import ExportContent
from app.exports.errors import (
    ExportAccessRevokedError,
    ExportActiveLimitError,
    ExportDeniedError,
    ExportExpiredError,
    ExportFileMissingError,
    ExportFormatDisabledError,
    ExportFormatNotSupportedError,
    ExportNotCancellableError,
    ExportNotFoundError,
    ExportNotReadyError,
    ExportPermissionDeniedError,
    ExportStorageUnavailableError,
    ExportTooLargeError,
)
from app.exports.generators.base import (
    Deadline,
    GeneratedFile,
    GenerationCancelledError,
    GenerationError,
    GenerationTimeoutError,
)
from app.exports.generators.chart_renderer import render_chart_png
from app.exports.generators.csv_generator import generate_csv
from app.exports.generators.pdf_generator import generate_pdf
from app.exports.generators.xlsx_generator import generate_xlsx
from app.exports.schemas import (
    CleanupResult,
    CreateExportRequest,
    ExportConfigView,
    ExportError,
    ExportJobView,
    ExportOptionsView,
    ExportPage,
    ExportStatusView,
    FormatOption,
)
from app.exports.sources import Capabilities, ExportSourceLoader, ExportTarget
from app.exports.storage import ExportStorage, StorageError
from app.models.export_job import EXPORT_ACTIVE_STATUSES, ExportEvent, ExportJob
from app.models.user import User

logger = logging.getLogger("app.exports")

_EXTENSIONS = {"csv": "csv", "xlsx": "xlsx", "pdf": "pdf", "png": "png"}
_SOURCE_PERMISSIONS = {"answer": Permission.AI_ANSWER_GENERATE, "visualization": Permission.AI_VISUALIZATION_USE}
# A pending or running export older than its time limit plus this grace period was interrupted (for example by
# a restart) and is marked failed by the cleanup sweep.
STALE_GRACE_SECONDS = 120
# Files that no export references are deleted once they are this old (a file being stored is never this old).
ORPHAN_AGE_SECONDS = 600

JobSubmitter = Callable[[uuid.UUID], None]


@dataclass(frozen=True, slots=True)
class Download:
    job: ExportJob
    body: bytes


def _aware(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    return value if value.tzinfo else value.replace(tzinfo=UTC)


def produce(content: ExportContent, limits: ExportLimits, deadline: Deadline) -> GeneratedFile:
    """The file for one export (runs in a worker thread)."""
    fmt = content.export_format
    if fmt == "csv":
        return generate_csv(content, max_bytes=limits.max_file_bytes, deadline=deadline)
    if fmt == "xlsx":
        return generate_xlsx(content, max_bytes=limits.max_file_bytes, deadline=deadline)
    if fmt == "pdf":
        return generate_pdf(content, max_bytes=limits.max_file_bytes, deadline=deadline,
                            max_table_rows=limits.pdf_max_table_rows)
    if fmt == "png" and content.charts:
        rows = content.chart_rows or (content.table.rows if content.table is not None else [])
        body = render_chart_png(content.charts[0], rows, content.prefs, deadline=deadline)
        if len(body) > limits.max_file_bytes:
            from app.exports.generators.base import FileTooLargeError

            raise FileTooLargeError()
        return GeneratedFile(body, "image/png", "png")
    raise GenerationError("EXPORT_FORMAT_NOT_SUPPORTED", "This content cannot be exported in that format.")


class ExportService:
    def __init__(
        self,
        session: AsyncSession,
        *,
        settings: Settings,
        executions: QueryExecutionService,
        policy: AuthorizationPolicy,
        storage: ExportStorage,
        submit: JobSubmitter | None = None,
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        self._session = session
        self._settings = settings
        self._policy = policy
        self._storage = storage
        self._submit = submit
        self._config = ExportConfigStore(session, settings)
        self._executions = executions
        self._loader = ExportSourceLoader(session, settings=settings, executions=executions)
        self._clock = clock or (lambda: datetime.now(UTC))

    def now(self) -> datetime:
        return self._clock()

    async def limits(self) -> ExportLimits:
        return await self._config.current()

    # =========================================================================================
    # options and configuration
    # =========================================================================================

    async def options(self, user: User) -> ExportOptionsView:
        limits = await self.limits()
        held = await self._policy.permissions_for(user)  # type: ignore[attr-defined]
        can_export = Permission.AI_SQL_EXECUTE in held and Permission.AI_SQL_RESULT_EXPORT in held
        sources = []
        for source in SOURCE_FORMATS:
            needed = _SOURCE_PERMISSIONS.get(source)
            if can_export and (needed is None or needed in held):
                formats = limits.formats_for(source)
                if formats:
                    sources.append(FormatOption(source_type=source, formats=formats))  # type: ignore[arg-type]
        return ExportOptionsView(can_export=can_export and bool(sources), sources=sources,
                                 retention_hours=limits.retention_hours, max_rows=limits.max_rows,
                                 pdf_max_table_rows=limits.pdf_max_table_rows,
                                 background_threshold_rows=limits.background_threshold_rows)

    async def config_view(self) -> ExportConfigView:
        stored = await self._config.stored()
        defaults = self._config.defaults
        current = defaults.with_values(stored) if stored is not None else defaults
        return ExportConfigView(values=current.values(), defaults=defaults.values(), customized=stored is not None,
                                max_active_per_user=defaults.max_active_per_user,
                                rate_limit_per_user=defaults.rate_limit_per_user,
                                storage_configured=bool(self._settings.export_storage_dir))

    async def update_config(self, user: User, values: ExportConfigValues) -> ExportConfigView:
        before = (await self.limits()).values()
        async with transaction(self._session):
            await self._config.save(values)
        changed = sorted(k for k, v in values.model_dump().items() if before.model_dump().get(k) != v)
        await self._event("config_updated", user_id=user.id, details={"changed": changed})
        logger.info("Export configuration changed", extra={"event": "exports.config_updated", "changed": changed})
        return await self.config_view()

    # =========================================================================================
    # create
    # =========================================================================================

    async def create(self, user: User, request: CreateExportRequest) -> ExportJobView:
        target = ExportTarget.from_request(request)
        limits = await self.limits()
        caps = await self._check_permissions(user, target, event="export_denied")
        if target.export_format not in SOURCE_FORMATS[target.source_type]:
            raise ExportFormatNotSupportedError()
        if target.export_format == "png" and target.chart_type == "table":
            raise ExportFormatNotSupportedError("A table view cannot be exported as an image. Use PDF.")
        if target.export_format not in limits.enabled_formats:
            await self._denied("export_denied", user, target, None, ExportFormatDisabledError.reason)
            raise ExportFormatDisabledError()
        try:
            execution_id = await self._loader.resolve_execution(user, target)
        except ExportDeniedError as exc:
            await self._denied("export_denied", user, target, None, exc.reason)
            raise
        except Exception as exc:
            await self._denied("export_denied", user, target, None, getattr(exc, "reason", "source_not_found"))
            raise
        await self._ensure_capacity(user, limits)
        content = await self._load(user, target, execution_id, caps, limits)
        background = content.table is not None and content.table.row_count > limits.background_threshold_rows
        job = ExportJob(
            id=uuid.uuid4(), user_id=user.id, source_type=target.source_type, export_format=target.export_format,
            execution_id=execution_id, answer_id=target.answer_id, visualization_id=target.visualization_id,
            options=target.options(), status="pending", processing_mode="background" if background else "immediate",
            row_count=content.row_count, column_count=content.column_count, truncated=content.truncated,
            query_hash=content.query_hash, request_id=get_request_id(), created_at=self.now(),
        )
        async with transaction(self._session):
            self._session.add(job)
            self._session.add(self._event_row("export_requested", job, details={
                "mode": job.processing_mode, "rows": content.row_count, "columns": content.column_count}))
        logger.info("Export requested", extra={"event": "exports.requested", "export_id": str(job.id),
                                               "source_type": job.source_type, "format": job.export_format,
                                               "mode": job.processing_mode})
        if background:
            if self._submit is None:
                raise ExportStorageUnavailableError("Background exports are not available right now.")
            self._submit(job.id)
            return self._view(job)
        await self._start(job)
        await self._generate(job, content, limits)
        await self._session.refresh(job)
        return self._view(job)

    async def run_background(self, export_id: uuid.UUID) -> None:
        """Generate one queued export (called by the runner with its own session). Re-checks everything."""
        job = await self._session.get(ExportJob, export_id, populate_existing=True)
        if job is None or job.status != "pending":
            return
        if not await self._start(job):
            return
        user = await self._session.get(User, job.user_id)
        target = ExportTarget.from_job(job.source_type, job.export_format, job.execution_id, job.answer_id,
                                       job.visualization_id, job.options)
        try:
            if user is None or not user.is_active or user.deleted_at is not None:
                raise ExportPermissionDeniedError()
            limits = await self.limits()
            caps = await self._check_permissions(user, target, event="export_denied", job=job)
            if target.export_format not in limits.enabled_formats:
                raise ExportFormatDisabledError()
            content = await self._load(user, target, job.execution_id, caps, limits, job=job)
        except Exception as exc:  # every refusal ends the job (already audited as a denial when it is one)
            code = getattr(exc, "code", "EXPORT_INTERNAL_ERROR")
            message = getattr(exc, "message", "The export could not be generated.")
            await self._fail(job, code, message if hasattr(exc, "code") else "The export could not be generated.",
                             audit=not isinstance(exc, ExportDeniedError))
            if not hasattr(exc, "code"):
                # The error type only: a message or traceback could quote result values.
                logger.error("Background export failed", extra={"event": "exports.background_error",
                                                                "export_id": str(job.id), "error_type": type(exc).__name__})
            return
        await self._generate(job, content, limits)

    async def _start(self, job: ExportJob) -> bool:
        async with transaction(self._session):
            result = await self._session.execute(
                update(ExportJob).where(ExportJob.id == job.id, ExportJob.status == "pending")
                .values(status="running", started_at=self.now()))
        await self._session.refresh(job)
        return result.rowcount == 1  # type: ignore[attr-defined]

    async def _generate(self, job: ExportJob, content: ExportContent, limits: ExportLimits) -> None:
        deadline = Deadline(float(limits.max_generation_seconds))
        try:
            generated = await asyncio.wait_for(asyncio.to_thread(produce, content, limits, deadline),
                                               timeout=limits.max_generation_seconds + 5)
        except TimeoutError:
            deadline.cancelled = True  # the worker thread stops at its next check
            error = GenerationTimeoutError()
            await self._fail(job, error.code, error.message)
            return
        except GenerationCancelledError:
            return
        except GenerationError as exc:
            await self._fail(job, exc.code, exc.message)
            return
        except Exception as exc:
            # The error type only: a message or traceback could quote result values.
            logger.error("Export generation failed", extra={"event": "exports.generation_error",
                                                            "export_id": str(job.id), "error_type": type(exc).__name__})
            await self._fail(job, "EXPORT_INTERNAL_ERROR", "The export could not be generated.")
            return
        try:
            stored = await asyncio.to_thread(self._storage.write, generated.body, generated.extension)
        except (StorageError, OSError):
            await self._fail(job, ExportStorageUnavailableError.code, ExportStorageUnavailableError.message)
            return
        now = self.now()
        name = f"opspilot-{job.source_type.replace('_', '-')}-{now:%Y%m%d-%H%M%S}-{str(job.id)[:8]}.{generated.extension}"
        async with transaction(self._session):
            result = await self._session.execute(
                update(ExportJob).where(ExportJob.id == job.id, ExportJob.status == "running").values(
                    status="completed", completed_at=now, file_key=stored.key, file_name=name,
                    content_type=generated.content_type, file_size_bytes=stored.size, file_sha256=stored.sha256,
                    expires_at=now + timedelta(hours=limits.retention_hours)))
            if result.rowcount == 1:  # type: ignore[attr-defined]
                self._session.add(self._event_row("export_generated", job, details={
                    "bytes": stored.size, "rows": job.row_count, "mode": job.processing_mode,
                    "duration_ms": int((now - (_aware(job.started_at) or now)).total_seconds() * 1000)}))
        if result.rowcount != 1:  # type: ignore[attr-defined]
            self._storage.delete(stored.key, generated.extension)  # cancelled while generating
            return
        logger.info("Export generated", extra={"event": "exports.generated", "export_id": str(job.id),
                                               "format": job.export_format, "bytes": stored.size})

    async def _fail(self, job: ExportJob, code: str, message: str, *, audit: bool = True) -> None:
        async with transaction(self._session):
            await self._session.execute(
                update(ExportJob).where(ExportJob.id == job.id, ExportJob.status.in_(EXPORT_ACTIVE_STATUSES))
                .values(status="failed", completed_at=self.now(), error_code=code[:48], error_message=message[:300]))
            if audit:
                self._session.add(self._event_row("export_failed", job, error_code=code[:48]))
        logger.warning("Export failed", extra={"event": "exports.failed", "export_id": str(job.id), "code": code})

    async def _load(self, user: User, target: ExportTarget, execution_id: uuid.UUID, caps: Capabilities,
                    limits: ExportLimits, *, job: ExportJob | None = None) -> ExportContent:
        try:
            content, _record = await self._loader.load(user, target, execution_id, caps, now=self.now())
        except Exception as exc:
            reason = getattr(exc, "reason", None)
            if reason is not None:
                await self._denied("export_denied", user, target, execution_id, reason, job=job)
            raise
        if content.row_count is not None and content.row_count > limits.max_rows:
            await self._denied("export_denied", user, target, execution_id, ExportTooLargeError.reason, job=job)
            raise ExportTooLargeError(f"The result has {content.row_count} rows; one export may contain at most "
                                      f"{limits.max_rows}.")
        return content

    async def _check_permissions(self, user: User, target: ExportTarget, *, event: str,
                                 job: ExportJob | None = None) -> Capabilities:
        held = await self._policy.permissions_for(user)  # type: ignore[attr-defined]
        needed = {Permission.AI_SQL_EXECUTE, Permission.AI_SQL_RESULT_EXPORT}
        if target.source_type in _SOURCE_PERMISSIONS:
            needed.add(_SOURCE_PERMISSIONS[target.source_type])
        if target.source_type == "report":
            if target.answer_id is not None:
                needed.add(Permission.AI_ANSWER_GENERATE)
            if target.visualization_ids:
                needed.add(Permission.AI_VISUALIZATION_USE)
        if not needed <= held:
            await self._denied(event, user, target, job.execution_id if job else None,
                               ExportPermissionDeniedError.reason, job=job,
                               missing=sorted(p.value for p in needed - held))
            raise ExportPermissionDeniedError()
        return Capabilities(answers=Permission.AI_ANSWER_GENERATE in held,
                            visualizations=Permission.AI_VISUALIZATION_USE in held)

    async def _ensure_capacity(self, user: User, limits: ExportLimits) -> None:
        await self._expire_stale(self.now(), limits, user_id=user.id)
        active = await self._session.execute(
            select(func.count()).select_from(ExportJob)
            .where(ExportJob.user_id == user.id, ExportJob.status.in_(EXPORT_ACTIVE_STATUSES)))
        if int(active.scalar_one()) >= limits.max_active_per_user:
            raise ExportActiveLimitError()

    # =========================================================================================
    # read
    # =========================================================================================

    async def get(self, user: User, export_id: uuid.UUID) -> ExportJobView:
        return self._view(await self._own(user, export_id))

    async def status(self, user: User, export_id: uuid.UUID) -> ExportStatusView:
        view = self._view(await self._own(user, export_id))
        return ExportStatusView(export_id=view.export_id, status=view.status, error=view.error,
                                downloadable=view.downloadable, expires_at=view.expires_at)

    async def history(self, user: User, *, offset: int, limit: int, statuses: tuple[str, ...] = (),
                      source_type: str | None = None, export_format: str | None = None) -> ExportPage:
        conditions = [ExportJob.user_id == user.id]
        if statuses:
            conditions.append(ExportJob.status.in_(statuses))
        if source_type:
            conditions.append(ExportJob.source_type == source_type)
        if export_format:
            conditions.append(ExportJob.export_format == export_format)
        total = await self._session.execute(select(func.count()).select_from(ExportJob).where(*conditions))
        rows = await self._session.execute(
            select(ExportJob).where(*conditions).order_by(ExportJob.created_at.desc(), ExportJob.id.desc())
            .offset(offset).limit(limit))
        return ExportPage(items=[self._view(j) for j in rows.scalars().all()], total=int(total.scalar_one()),
                          offset=offset, limit=limit)

    async def _own(self, user: User, export_id: uuid.UUID, *, event: str | None = None) -> ExportJob:
        job = await self._session.get(ExportJob, export_id, populate_existing=True)
        if job is None or job.user_id != user.id:
            if event is not None:
                await self._event(event, user_id=user.id, export_id=export_id,
                                  error_code=ExportNotFoundError.code, details={"reason": "not_found_or_not_owner"})
            raise ExportNotFoundError()
        if job.status == "completed" and _aware(job.expires_at) is not None and _aware(job.expires_at) <= self.now():  # type: ignore[operator]
            await self._expire(job)
        return job

    # =========================================================================================
    # download
    # =========================================================================================

    async def download(self, user: User, export_id: uuid.UUID) -> Download:
        job = await self._own(user, export_id, event="download_denied")
        if job.status == "expired":
            await self._denied_job("download_denied", user, job, "expired")
            raise ExportExpiredError()
        if job.status == "revoked":
            await self._denied_job("download_denied", user, job, "revoked")
            raise ExportAccessRevokedError()
        if job.status != "completed" or job.file_key is None:
            raise ExportNotReadyError()
        target = ExportTarget.from_job(job.source_type, job.export_format, job.execution_id, job.answer_id,
                                       job.visualization_id, job.options)
        await self._check_permissions(user, target, event="download_denied", job=job)
        decision = await self._executions.authorize_access(user, job.execution_id)
        if not decision.allowed or not decision.export_allowed:
            reason = "data_export_not_allowed" if decision.allowed else (decision.reason or "withheld")[:60]
            await self._revoke(job, user, reason)
            raise ExportAccessRevokedError()
        extension = _EXTENSIONS[job.export_format]
        try:
            body = await asyncio.to_thread(self._storage.read, job.file_key, extension,
                                           expected_sha256=job.file_sha256 or "", expected_size=job.file_size_bytes or 0)
        except (FileNotFoundError, StorageError, OSError):
            await self._expire(job, reason="file_unavailable")
            await self._denied_job("download_denied", user, job, "file_unavailable")
            raise ExportFileMissingError() from None
        now = self.now()
        async with transaction(self._session):
            await self._session.execute(update(ExportJob).where(ExportJob.id == job.id).values(
                download_count=ExportJob.download_count + 1, last_downloaded_at=now))
            self._session.add(self._event_row("export_downloaded", job, details={"bytes": len(body)}))
        await self._session.refresh(job)
        logger.info("Export downloaded", extra={"event": "exports.downloaded", "export_id": str(job.id)})
        return Download(job=job, body=body)

    async def _revoke(self, job: ExportJob, user: User, reason: str) -> None:
        key, extension = job.file_key, _EXTENSIONS[job.export_format]
        async with transaction(self._session):
            await self._session.execute(update(ExportJob).where(ExportJob.id == job.id).values(
                status="revoked", file_key=None, error_code=ExportAccessRevokedError.code,
                error_message=ExportAccessRevokedError.message))
            self._session.add(self._event_row("export_revoked", job, error_code=ExportAccessRevokedError.code,
                                              details={"reason": reason}))
            self._session.add(self._event_row("download_denied", job, error_code=ExportAccessRevokedError.code,
                                              details={"reason": reason}))
        self._storage.delete(key, extension)
        await self._session.refresh(job)
        logger.warning("Export revoked after a permission change", extra={
            "event": "exports.revoked", "export_id": str(job.id), "reason": reason})

    # =========================================================================================
    # cancel
    # =========================================================================================

    async def cancel(self, user: User, export_id: uuid.UUID) -> ExportJobView:
        job = await self._own(user, export_id)
        async with transaction(self._session):
            result = await self._session.execute(
                update(ExportJob).where(ExportJob.id == job.id, ExportJob.status.in_(EXPORT_ACTIVE_STATUSES))
                .values(status="cancelled", completed_at=self.now(), error_code="EXPORT_CANCELLED",
                        error_message="Cancelled by you."))
            if result.rowcount == 1:  # type: ignore[attr-defined]
                self._session.add(self._event_row("export_cancelled", job))
        if result.rowcount != 1:  # type: ignore[attr-defined]
            raise ExportNotCancellableError()
        await self._session.refresh(job)
        return self._view(job)

    # =========================================================================================
    # retention and cleanup
    # =========================================================================================

    async def _expire(self, job: ExportJob, *, reason: str = "retention") -> None:
        key, extension = job.file_key, _EXTENSIONS[job.export_format]
        async with transaction(self._session):
            result = await self._session.execute(
                update(ExportJob).where(ExportJob.id == job.id, ExportJob.status == "completed")
                .values(status="expired", file_key=None))
            if result.rowcount == 1:  # type: ignore[attr-defined]
                self._session.add(self._event_row("export_expired", job, details={"reason": reason}))
        self._storage.delete(key, extension)
        await self._session.refresh(job)

    async def _expire_stale(self, now: datetime, limits: ExportLimits, *, user_id: uuid.UUID | None = None) -> int:
        cutoff = now - timedelta(seconds=limits.max_generation_seconds + STALE_GRACE_SECONDS)
        conditions = [ExportJob.status.in_(EXPORT_ACTIVE_STATUSES),
                      func.coalesce(ExportJob.started_at, ExportJob.created_at) < cutoff]
        if user_id is not None:
            conditions.append(ExportJob.user_id == user_id)
        async with transaction(self._session):
            stale = (await self._session.execute(select(ExportJob).where(*conditions))).scalars().all()
            for job in stale:
                job.status, job.completed_at = "failed", now
                job.error_code, job.error_message = "EXPORT_INTERRUPTED", "The export was interrupted. Create it again."
                self._session.add(self._event_row("export_failed", job, error_code="EXPORT_INTERRUPTED"))
        return len(stale)

    async def cleanup(self) -> CleanupResult:
        """Expire downloadable files past their retention, end interrupted jobs and delete orphaned files."""
        now = self.now()
        limits = await self.limits()
        interrupted = await self._expire_stale(now, limits)
        expired_jobs = (await self._session.execute(
            select(ExportJob).where(ExportJob.status == "completed", ExportJob.expires_at <= now)
            .limit(1000))).scalars().all()
        deleted = 0
        for job in expired_jobs:
            had_file = job.file_key is not None
            await self._expire(job)
            deleted += int(had_file)
        known = set((await self._session.execute(
            select(ExportJob.file_key).where(ExportJob.file_key.is_not(None)))).scalars().all())
        orphans = await asyncio.to_thread(self._storage.sweep_orphans, known, older_than_seconds=ORPHAN_AGE_SECONDS)
        if orphans:
            await self._event("export_file_deleted", details={"orphans": orphans})
        if expired_jobs or interrupted or orphans:
            logger.info("Export cleanup finished", extra={"event": "exports.cleanup", "expired": len(expired_jobs),
                                                          "orphans": orphans, "interrupted": interrupted})
        return CleanupResult(expired=len(expired_jobs), files_deleted=deleted + orphans, failed_interrupted=interrupted)

    # =========================================================================================
    # views and audit
    # =========================================================================================

    def _view(self, job: ExportJob) -> ExportJobView:
        error = ExportError(code=job.error_code, message=job.error_message or "") if job.error_code else None
        return ExportJobView(
            export_id=job.id, source_type=job.source_type, format=job.export_format,  # type: ignore[arg-type]
            status=job.status, processing_mode=job.processing_mode,  # type: ignore[arg-type]
            execution_id=job.execution_id, answer_id=job.answer_id, visualization_id=job.visualization_id,
            file_name=job.file_name, content_type=job.content_type, file_size_bytes=job.file_size_bytes,
            row_count=job.row_count, column_count=job.column_count, truncated=job.truncated, error=error,
            created_at=_aware(job.created_at), started_at=_aware(job.started_at),  # type: ignore[arg-type]
            completed_at=_aware(job.completed_at), expires_at=_aware(job.expires_at),
            download_count=job.download_count, last_downloaded_at=_aware(job.last_downloaded_at),
            downloadable=job.status == "completed" and job.file_key is not None,
            cancellable=job.status in EXPORT_ACTIVE_STATUSES,
        )

    def _event_row(self, event_type: str, job: ExportJob, *, error_code: str | None = None,
                   details: dict[str, Any] | None = None) -> ExportEvent:
        return ExportEvent(event_type=event_type, export_id=job.id, user_id=job.user_id, execution_id=job.execution_id,
                           source_type=job.source_type, export_format=job.export_format, error_code=error_code,
                           request_id=get_request_id(), details=details or {})

    async def _denied(self, event_type: str, user: User, target: ExportTarget, execution_id: uuid.UUID | None,
                      reason: str, *, job: ExportJob | None = None, missing: list[str] | None = None) -> None:
        details: dict[str, Any] = {"reason": reason}
        if missing:
            details["missing_permissions"] = missing
        await self._event(event_type, user_id=user.id, export_id=job.id if job else None,
                          execution_id=execution_id or target.execution_id, source_type=target.source_type,
                          export_format=target.export_format, error_code=reason[:48], details=details)
        logger.warning("Export refused", extra={"event": f"exports.{event_type}", "reason": reason,
                                                "source_type": target.source_type, "format": target.export_format})

    async def _denied_job(self, event_type: str, user: User, job: ExportJob, reason: str) -> None:
        await self._event(event_type, user_id=user.id, export_id=job.id, execution_id=job.execution_id,
                          source_type=job.source_type, export_format=job.export_format, error_code=reason[:48],
                          details={"reason": reason})

    async def _event(self, event_type: str, **fields: Any) -> None:
        """Audit rows are written in their own transaction; a storage failure is logged, never raised."""
        try:
            async with transaction(self._session):
                self._session.add(ExportEvent(event_type=event_type, request_id=get_request_id(), **fields))
        except SQLAlchemyError as exc:
            await self._session.rollback()
            logger.error("Export audit could not be stored", extra={"event": "exports.audit_failed",
                                                                    "error_type": type(exc).__name__})
