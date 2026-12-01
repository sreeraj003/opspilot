"""Request and response models of the export API (Module 16).

A create request names **what** to export by id (an execution, an answer, a
saved visualization) and the format. It cannot carry SQL, rows, chart data,
file names or paths: unknown fields are rejected.
"""

import uuid
from datetime import datetime
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.ai.visualizations.schemas.config import ChartType
from app.exports.config import ExportConfigValues, ExportFormat, SourceType

ExportStatus = Literal["pending", "running", "completed", "failed", "cancelled", "expired", "revoked"]
_STRICT = ConfigDict(extra="forbid")
MAX_REPORT_CHARTS = 6


class ReportOptions(BaseModel):
    """Sections of a combined report. Each is included only when it exists and the user may see it."""

    model_config = _STRICT

    include_answer: bool = True
    include_charts: bool = True
    include_table: bool = True


class CreateExportRequest(BaseModel):
    model_config = _STRICT

    source_type: SourceType
    format: ExportFormat
    execution_id: uuid.UUID | None = Field(default=None, description="Query result, report, or recommended chart.")
    answer_id: uuid.UUID | None = Field(default=None, description="Business answer (or the answer to include in a "
                                                                  "report; default: your latest one).")
    visualization_id: uuid.UUID | None = Field(default=None, description="A saved visualization.")
    chart_type: ChartType | None = Field(default=None, description="A recommended (unsaved) chart of the execution's "
                                                                   "result, by type. Default: the primary chart.")
    visualization_ids: list[uuid.UUID] = Field(default_factory=list, max_length=MAX_REPORT_CHARTS,
                                               description="Saved visualizations to include in a report (default: "
                                                           "the recommended chart).")
    report: ReportOptions = Field(default_factory=ReportOptions)

    @model_validator(mode="after")
    def _shape(self) -> "CreateExportRequest":
        kind = self.source_type
        if kind == "query_result" and (self.execution_id is None or self.answer_id or self.visualization_id):
            raise ValueError("A query result export needs execution_id only.")
        if kind == "answer" and (self.answer_id is None or self.visualization_id):
            raise ValueError("An answer export needs answer_id.")
        if kind == "visualization":
            if (self.visualization_id is None) == (self.execution_id is None):
                raise ValueError("A visualization export needs either visualization_id (saved) or execution_id "
                                 "(recommended chart).")
            if self.visualization_id is not None and self.chart_type is not None:
                raise ValueError("chart_type applies only to recommended charts.")
        if kind == "report" and self.execution_id is None:
            raise ValueError("A report needs execution_id.")
        if kind != "report" and (self.visualization_ids or self.report != ReportOptions()):
            raise ValueError("Report options apply only to reports.")
        if kind != "visualization" and self.chart_type is not None:
            raise ValueError("chart_type applies only to visualization exports.")
        if len(set(self.visualization_ids)) != len(self.visualization_ids):
            raise ValueError("visualization_ids must not repeat.")
        return self


class ExportError(BaseModel):
    code: str
    message: str


class ExportJobView(BaseModel):
    export_id: uuid.UUID
    source_type: SourceType
    format: ExportFormat
    status: ExportStatus
    processing_mode: Literal["immediate", "background"]
    execution_id: uuid.UUID
    answer_id: uuid.UUID | None = None
    visualization_id: uuid.UUID | None = None
    file_name: str | None = None
    content_type: str | None = None
    file_size_bytes: int | None = None
    row_count: int | None = None
    column_count: int | None = None
    truncated: bool = False
    error: ExportError | None = None
    created_at: datetime
    started_at: datetime | None = None
    completed_at: datetime | None = None
    expires_at: datetime | None = None
    download_count: int = 0
    last_downloaded_at: datetime | None = None
    downloadable: bool = False
    cancellable: bool = False


class ExportStatusView(BaseModel):
    export_id: uuid.UUID
    status: ExportStatus
    error: ExportError | None = None
    downloadable: bool = False
    expires_at: datetime | None = None


class ExportPage(BaseModel):
    items: list[ExportJobView]
    total: int
    offset: int
    limit: int


class FormatOption(BaseModel):
    source_type: SourceType
    formats: list[ExportFormat]


class ExportOptionsView(BaseModel):
    """What the current user can export, for showing only usable actions (the server checks every request)."""

    can_export: bool
    sources: list[FormatOption]
    retention_hours: int
    max_rows: int
    pdf_max_table_rows: int
    background_threshold_rows: int


class ExportConfigView(BaseModel):
    values: ExportConfigValues
    defaults: ExportConfigValues
    customized: bool
    max_active_per_user: int
    rate_limit_per_user: int
    storage_configured: bool


class CleanupResult(BaseModel):
    expired: int
    files_deleted: int
    failed_interrupted: int


Limit = Annotated[int, Field(ge=1, le=100)]
