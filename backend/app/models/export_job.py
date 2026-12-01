"""Data exports and reports, and their audit trail (Module 16).

* ``ExportJob`` is one export requested by one user: what it exports (a query
  result, a business answer, a visualization or a combined report, always tied
  to one of the user's own executions), the format, its status and, once
  generated, the stored file's random key, size and SHA-256. It never holds
  result values, answer text, SQL or a file path: the file lives in the export
  storage directory under a server-generated random name derived from
  ``file_key``, and is deleted when the export expires, fails, is cancelled or
  its permissions are revoked.
* ``ExportEvent`` is the append-only export audit log: requests, generations,
  failures, denials, downloads, cancellations, expiries and configuration
  changes, with ids, formats, counts and error codes only.
"""

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import BigInteger, Boolean, CheckConstraint, DateTime, ForeignKey, Index, Integer, String, func, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.database.base import Base
from app.models.base_model import UUIDPrimaryKeyMixin

EXPORT_SOURCE_TYPES = ("query_result", "answer", "visualization", "report")
EXPORT_FORMATS = ("csv", "xlsx", "pdf", "png")
EXPORT_STATUSES = ("pending", "running", "completed", "failed", "cancelled", "expired", "revoked")
EXPORT_ACTIVE_STATUSES = ("pending", "running")
EXPORT_PROCESSING_MODES = ("immediate", "background")
EXPORT_EVENT_TYPES = (
    "export_requested",
    "export_generated",
    "export_failed",
    "export_denied",
    "export_downloaded",
    "download_denied",
    "export_cancelled",
    "export_expired",
    "export_revoked",
    "export_file_deleted",
    "config_updated",
)


def _in(column: str, values: tuple[str, ...]) -> str:
    return f"{column} IN (" + ", ".join(f"'{v}'" for v in values) + ")"


class ExportJob(UUIDPrimaryKeyMixin, Base):
    __tablename__ = "export_jobs"
    __table_args__ = (
        CheckConstraint(_in("source_type", EXPORT_SOURCE_TYPES), name="source_type_valid"),
        CheckConstraint(_in("export_format", EXPORT_FORMATS), name="export_format_valid"),
        CheckConstraint(_in("status", EXPORT_STATUSES), name="status_valid"),
        CheckConstraint(_in("processing_mode", EXPORT_PROCESSING_MODES), name="processing_mode_valid"),
        CheckConstraint("jsonb_typeof(options) = 'object'", name="options_is_object"),
        # A file exists only for a completed export; its key is a random 64-character hex token.
        CheckConstraint("file_key IS NULL OR file_key ~ '^[0-9a-f]{64}$'", name="file_key_format"),
        CheckConstraint("status = 'completed' OR file_key IS NULL", name="file_only_when_completed"),
        CheckConstraint("status <> 'completed' OR (file_key IS NOT NULL AND file_sha256 IS NOT NULL "
                        "AND file_size_bytes IS NOT NULL AND expires_at IS NOT NULL)", name="completed_has_file"),
        CheckConstraint("file_sha256 IS NULL OR char_length(file_sha256) = 64", name="file_sha256_length"),
        CheckConstraint("query_hash IS NULL OR char_length(query_hash) = 64", name="query_hash_length"),
        CheckConstraint("file_size_bytes IS NULL OR file_size_bytes >= 0", name="file_size_non_negative"),
        CheckConstraint("row_count IS NULL OR row_count >= 0", name="row_count_non_negative"),
        CheckConstraint("column_count IS NULL OR column_count >= 0", name="column_count_non_negative"),
        CheckConstraint("download_count >= 0", name="download_count_non_negative"),
        Index("ix_export_jobs_user_created", "user_id", "created_at"),
        # Module 17: usage monitoring reads exports by time range.
        Index("ix_export_jobs_created_at", "created_at"),
        Index("ix_export_jobs_status_expires", "status", "expires_at"),
        Index("ix_export_jobs_execution", "execution_id"),
        Index("ix_export_jobs_file_key", "file_key", unique=True, postgresql_where=text("file_key IS NOT NULL")),
        {"comment": "Export jobs and their generated files' metadata. No result values, SQL or file paths."},
    )

    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    source_type: Mapped[str] = mapped_column(String(20))
    export_format: Mapped[str] = mapped_column(String(8))
    # Every export belongs to one of the user's own executions (Module 12).
    execution_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("sql_execution_records.id", ondelete="CASCADE"))
    answer_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("ai_answer_records.id", ondelete="SET NULL"))
    visualization_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("ai_visualizations.id", ondelete="SET NULL"))
    # Validated choices only (chart type of a recommended chart, report sections); never values or text.
    options: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict, server_default=text("'{}'::jsonb"))
    status: Mapped[str] = mapped_column(String(16), default="pending", server_default=text("'pending'"))
    processing_mode: Mapped[str] = mapped_column(String(12), default="immediate", server_default=text("'immediate'"))
    error_code: Mapped[str | None] = mapped_column(String(48))
    # A safe, user-facing message written by the backend (never values, SQL or stack traces).
    error_message: Mapped[str | None] = mapped_column(String(300))
    file_key: Mapped[str | None] = mapped_column(String(64))
    # Server-generated download name (no user or data text).
    file_name: Mapped[str | None] = mapped_column(String(120))
    content_type: Mapped[str | None] = mapped_column(String(100))
    file_size_bytes: Mapped[int | None] = mapped_column(BigInteger)
    file_sha256: Mapped[str | None] = mapped_column(String(64))
    row_count: Mapped[int | None] = mapped_column(Integer)
    column_count: Mapped[int | None] = mapped_column(Integer)
    truncated: Mapped[bool] = mapped_column(Boolean, default=False, server_default=text("false"))
    # The executed query's SHA-256 when the export was generated (traceability).
    query_hash: Mapped[str | None] = mapped_column(String(64))
    request_id: Mapped[str | None] = mapped_column(String(128))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    download_count: Mapped[int] = mapped_column(Integer, default=0, server_default=text("0"))
    last_downloaded_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    def __repr__(self) -> str:
        return f"ExportJob(id={self.id!s}, status={self.status!r}, format={self.export_format!r})"


class ExportEvent(UUIDPrimaryKeyMixin, Base):
    __tablename__ = "export_events"
    __table_args__ = (
        CheckConstraint(_in("event_type", EXPORT_EVENT_TYPES), name="event_type_valid"),
        CheckConstraint("jsonb_typeof(details) = 'object'", name="details_is_object"),
        Index("ix_export_events_export", "export_id"),
        Index("ix_export_events_user_created", "user_id", "created_at"),
        Index("ix_export_events_created_at", "created_at"),
        {"comment": "Append-only export audit log: ids, formats, counts and error codes. No values or file paths."},
    )

    event_type: Mapped[str] = mapped_column(String(32))
    export_id: Mapped[uuid.UUID | None]
    user_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    execution_id: Mapped[uuid.UUID | None]
    source_type: Mapped[str | None] = mapped_column(String(20))
    export_format: Mapped[str | None] = mapped_column(String(8))
    error_code: Mapped[str | None] = mapped_column(String(48))
    request_id: Mapped[str | None] = mapped_column(String(128))
    details: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict, server_default=text("'{}'::jsonb"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    def __repr__(self) -> str:
        return f"ExportEvent(event_type={self.event_type!r})"
