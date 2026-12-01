"""API contracts of the audit log explorer and retention (Module 17)."""

import uuid
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field, JsonValue

Outcome = Literal["success", "failure", "denied"]


class AuditActor(BaseModel):
    id: uuid.UUID
    # Shown only to viewers who may read users (users:read); otherwise the id alone.
    email: str | None = None
    full_name: str | None = None


class AuditRecordRead(BaseModel):
    id: str = Field(description="'<source>:<record id>'. Use it with GET /admin/audit/records/{id}.")
    source: str
    source_label: str
    category: str
    occurred_at: datetime
    action: str
    outcome: Outcome
    actor: AuditActor | None
    subject_user_id: uuid.UUID | None
    resource_type: str | None
    resource_id: str | None
    request_id: str | None


class AuditRecordDetail(AuditRecordRead):
    # Every stored column of the record, redacted. Empty when the viewer may not see this source's metadata.
    metadata: dict[str, JsonValue]
    metadata_restricted: bool = False


class AuditPage(BaseModel):
    items: list[AuditRecordRead]
    total: int = Field(description="Matching records, counted up to total_limit.")
    total_is_lower_bound: bool
    offset: int
    limit: int
    date_from: datetime
    date_to: datetime


class AuditSourceRead(BaseModel):
    name: str
    label: str
    category: str
    actions: list[str]


class AuditFacets(BaseModel):
    sources: list[AuditSourceRead]
    outcomes: list[Outcome]
    max_range_days: int
    default_range_days: int


class RetentionTableStatus(BaseModel):
    table: str
    kind: Literal["audit", "usage"]
    expired_records: int
    expired_is_lower_bound: bool


class RetentionStatus(BaseModel):
    audit_retention_days: int | None
    usage_retention_days: int | None
    audit_cutoff: datetime | None
    usage_cutoff: datetime | None
    tables: list[RetentionTableStatus]
    last_run_at: datetime | None


class RetentionRunResult(BaseModel):
    deleted: dict[str, int]
    complete: bool = Field(description="False when the per-run limit stopped removal early; run again to continue.")
    audit_cutoff: datetime | None
    usage_cutoff: datetime | None
