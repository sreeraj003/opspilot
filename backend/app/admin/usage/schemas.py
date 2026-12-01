"""API contracts of usage monitoring (Module 17).

A metric that cannot be measured from persisted records is ``null`` with an
explanation, never ``0``: ``0`` means "measured, and there were none".
"""

import uuid
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field

TimeseriesMetric = Literal[
    "ai_requests", "ai_failures", "ai_tokens", "ai_latency_avg",
    "query_executions", "query_failures", "query_latency_avg",
    "connector_requests", "connector_failures",
    "exports", "export_failures",
    "active_users", "sign_ins", "failed_sign_ins",
]
Interval = Literal["hour", "day"]


class Unavailable(BaseModel):
    available: Literal[False] = False
    reason: str


class AIProviderUsage(BaseModel):
    provider: str
    model: str
    requests: int
    failed: int
    requests_with_usage: int
    total_tokens: int | None = Field(description="Null when the provider reported no token counts for these requests.")


class AIOperationUsage(BaseModel):
    operation: str
    requests: int
    failed: int


class AIUsageSummary(BaseModel):
    requests: int
    successful: int
    failed: int
    success_rate: float | None
    avg_latency_ms: float | None
    p95_latency_ms: float | None
    requests_with_usage: int = Field(description="Requests whose provider reported token counts.")
    token_usage_available: bool
    input_tokens: int | None
    output_tokens: int | None
    total_tokens: int | None
    token_coverage: float | None = Field(description="Share of requests with reported tokens (null with no requests).")
    cost: Unavailable
    by_provider: list[AIProviderUsage]
    by_operation: list[AIOperationUsage]


class QueryUsageSummary(BaseModel):
    executions: int
    succeeded: int
    failed: int
    timed_out: int
    outcome_unknown: int
    rejected: int
    cancelled: int
    in_progress: int
    success_rate: float | None = Field(description="Succeeded among executions sent to the company API that finished.")
    avg_duration_ms: float | None
    p95_duration_ms: float | None
    rows_returned: int


class ConnectorUsageSummary(BaseModel):
    configured: int
    active: int
    last_test_passed: int
    last_test_failed: int
    untested: int
    requests: int
    failures: int
    rejected: int
    failure_rate: float | None
    avg_duration_ms: float | None


class ExportFormatUsage(BaseModel):
    format: str
    requested: int
    failed: int


class ExportUsageSummary(BaseModel):
    requested: int
    completed: int
    failed: int
    cancelled: int
    expired: int
    revoked: int
    in_progress: int
    downloads: int
    by_format: list[ExportFormatUsage]


class UserActivitySummary(BaseModel):
    active_users: int = Field(description="Distinct people who signed in, asked, ran, generated or exported something.")
    sign_ins: int
    failed_sign_ins: int
    accounts: int
    active_accounts: int


class UsageSummary(BaseModel):
    date_from: datetime
    date_to: datetime
    ai: AIUsageSummary
    queries: QueryUsageSummary
    connectors: ConnectorUsageSummary
    exports: ExportUsageSummary
    users: UserActivitySummary
    errors: int = Field(description="Failed AI requests, executions, connector calls and exports, and failed sign-ins.")


class TimeseriesPoint(BaseModel):
    bucket_start: datetime
    value: float | None = Field(description="Null when nothing could be measured in this bucket (not zero).")


class Timeseries(BaseModel):
    metric: TimeseriesMetric
    interval: Interval
    timezone: str
    unit: str
    date_from: datetime
    date_to: datetime
    points: list[TimeseriesPoint]


class ConnectorHealth(BaseModel):
    id: uuid.UUID
    name: str
    is_active: bool
    last_test_status: str
    last_tested_at: datetime | None
    last_error_category: str | None
    requests: int
    failures: int
    rejected: int
    failure_rate: float | None
    avg_duration_ms: float | None
    last_failure_at: datetime | None


class ConnectorHealthList(BaseModel):
    date_from: datetime
    date_to: datetime
    items: list[ConnectorHealth]
    truncated: bool


class RecentError(BaseModel):
    source: str
    source_label: str
    action: str
    outcome: Literal["failure", "denied"]
    occurred_at: datetime
    resource_type: str | None
    record_id: str


class SystemComponent(BaseModel):
    name: str
    status: Literal["ok", "degraded", "unavailable", "not_configured"]
    message: str


class SystemHealth(BaseModel):
    checked_at: datetime
    components: list[SystemComponent]
    recent_errors: list[RecentError]
    errors_last_24h: int
