import type {
  AuditFacets,
  AuditPage,
  AuditRecord,
  AuditRecordDetail,
  ConnectorHealthList,
  InstallationSettings,
  RetentionStatus,
  SettingField,
  SettingSection,
  SystemHealth,
  Timeseries,
  UsageSummary,
} from "@/types/admin";

export const RECORD_ID = "connector:a1a1a1a1-a1a1-4a1a-8a1a-a1a1a1a1a1a1";
export const CONNECTOR_ID = "c0c0c0c0-c0c0-4c0c-8c0c-c0c0c0c0c0c0";

export function makeField(overrides: Partial<SettingField> & Pick<SettingField, "key" | "label">): SettingField {
  return {
    description: "",
    kind: "integer",
    value: 1,
    environment_value: 1,
    overridden: false,
    source: "environment",
    ignored_override: false,
    minimum: null,
    maximum: null,
    env_ceiling: false,
    disable_only: false,
    nullable: false,
    choices: [],
    unit: null,
    ...overrides,
  };
}

export function makeSection(overrides: Partial<SettingSection> & Pick<SettingSection, "name" | "title">): SettingSection {
  return { description: "", fields: [], notes: [], updated_at: null, ...overrides };
}

export function makeInstallationSettings(overrides: Partial<InstallationSettings> = {}): InstallationSettings {
  return {
    sections: [
      makeSection({
        name: "general",
        title: "General",
        fields: [
          makeField({ key: "installation_name", label: "Installation name", kind: "string", value: "OpsPilot AI", environment_value: "OpsPilot AI" }),
          makeField({ key: "timezone", label: "Default timezone", kind: "string", value: "UTC", environment_value: "UTC" }),
        ],
      }),
      makeSection({
        name: "ai",
        title: "AI provider",
        fields: [
          makeField({ key: "active_provider", label: "Provider in use", kind: "choice", value: "nvidia", environment_value: "nvidia", choices: ["nvidia", "openai_compatible"] }),
          makeField({ key: "nvidia_model", label: "NVIDIA model", kind: "string", value: "meta/llama", environment_value: "meta/llama" }),
        ],
      }),
      makeSection({
        name: "query_limits",
        title: "Query and execution limits",
        fields: [
          makeField({
            key: "exec_max_rows",
            label: "Most rows per execution",
            value: 500,
            environment_value: 1000,
            overridden: true,
            source: "override",
            minimum: 1,
            maximum: 1000,
            env_ceiling: true,
          }),
          makeField({ key: "guard_max_joins", label: "Most joins", value: 6, environment_value: 6, minimum: 0, maximum: 6, env_ceiling: true }),
        ],
      }),
      makeSection({
        name: "retention",
        title: "Retention",
        fields: [
          makeField({ key: "audit_retention_days", label: "Keep audit records", value: null, environment_value: null, source: "default", nullable: true, minimum: 90, maximum: 3650, unit: "days" }),
          makeField({ key: "conversation_retention_days", label: "Conversation retention", value: null, environment_value: null, source: "default", nullable: true, minimum: 1, maximum: 3650, unit: "days" }),
        ],
      }),
      makeSection({
        name: "security",
        title: "Security",
        fields: [makeField({ key: "record_permission_denials", label: "Record permission denials", kind: "boolean", value: true, environment_value: true, source: "default" })],
      }),
    ],
    providers: [
      { name: "nvidia", display_name: "NVIDIA", model: "meta/llama", base_url: "https://integrate.api.nvidia.com/v1", is_active: true, configured: true, missing_settings: [] },
      { name: "openai_compatible", display_name: "OpenAI-compatible", model: null, base_url: null, is_active: false, configured: false, missing_settings: ["base URL", "model"] },
    ],
    credentials: [
      { provider: "nvidia", display_name: "NVIDIA", source: "environment", database_key_configured: false, database_key_readable: false, environment_key_configured: true, updated_at: null },
      { provider: "openai_compatible", display_name: "OpenAI-compatible", source: null, database_key_configured: false, database_key_readable: false, environment_key_configured: false, updated_at: null },
    ],
    encryption_configured: true,
    connectors: {
      total: 2,
      active: 1,
      inactive: 1,
      test_passed: 1,
      test_failed: 1,
      untested: 0,
      encryption_configured: true,
      allowed_hosts: 0,
      allowed_private_networks: 0,
      plain_http_allowed: false,
      max_timeout_seconds: 30,
      max_response_bytes: 5_242_880,
    },
    unavailable: [],
    can_manage: true,
    ...overrides,
  };
}

export function makeAuditRecord(overrides: Partial<AuditRecord> = {}): AuditRecord {
  return {
    id: RECORD_ID,
    source: "connector",
    source_label: "Connectors",
    category: "connector",
    occurred_at: "2026-12-01T09:30:00Z",
    action: "executed",
    outcome: "failure",
    actor: { id: "00000000-0000-4000-8000-000000000001", email: "admin@example.com", full_name: "Installation Admin" },
    subject_user_id: null,
    resource_type: "connector",
    resource_id: CONNECTOR_ID,
    request_id: "req-1",
    ...overrides,
  };
}

export function makeAuditPage(items: AuditRecord[] = [makeAuditRecord()], overrides: Partial<AuditPage> = {}): AuditPage {
  return {
    items,
    total: items.length,
    total_is_lower_bound: false,
    offset: 0,
    limit: 25,
    date_from: "2026-11-24T09:30:00Z",
    date_to: "2026-12-01T09:30:00Z",
    ...overrides,
  };
}

export function makeAuditDetail(overrides: Partial<AuditRecordDetail> = {}): AuditRecordDetail {
  return {
    ...makeAuditRecord(),
    metadata: { status: "failure", details: { api_key: "[REDACTED]", step: "SELECT amount FROM sales WHERE region = '?'" } },
    metadata_restricted: false,
    ...overrides,
  };
}

export function makeAuditFacets(): AuditFacets {
  return {
    sources: [
      { name: "authentication", label: "Sign-in and accounts", category: "authentication", actions: ["login_succeeded", "login_failed"] },
      { name: "connector", label: "Connectors", category: "connector", actions: ["executed", "tested"] },
    ],
    outcomes: ["success", "failure", "denied"],
    max_range_days: 366,
    default_range_days: 7,
  };
}

export function makeRetentionStatus(overrides: Partial<RetentionStatus> = {}): RetentionStatus {
  return {
    audit_retention_days: 90,
    usage_retention_days: null,
    audit_cutoff: "2026-09-02T09:30:00Z",
    usage_cutoff: null,
    tables: [{ table: "connector_audit_events", kind: "audit", expired_records: 3, expired_is_lower_bound: false }],
    last_run_at: null,
    ...overrides,
  };
}

export function makeUsageSummary(overrides: Partial<UsageSummary> = {}): UsageSummary {
  return {
    date_from: "2026-11-24T09:30:00Z",
    date_to: "2026-12-01T09:30:00Z",
    ai: {
      requests: 3,
      successful: 2,
      failed: 1,
      success_rate: 2 / 3,
      avg_latency_ms: 200,
      p95_latency_ms: 290,
      requests_with_usage: 1,
      token_usage_available: true,
      input_tokens: 10,
      output_tokens: 5,
      total_tokens: 15,
      token_coverage: 1 / 3,
      cost: { available: false, reason: "Providers do not report prices." },
      by_provider: [
        { provider: "nvidia", model: "m1", requests: 2, failed: 0, requests_with_usage: 1, total_tokens: 15 },
        { provider: "nvidia", model: "m2", requests: 1, failed: 1, requests_with_usage: 0, total_tokens: null },
      ],
      by_operation: [],
    },
    queries: {
      executions: 5,
      succeeded: 2,
      failed: 1,
      timed_out: 0,
      outcome_unknown: 0,
      rejected: 1,
      cancelled: 0,
      in_progress: 1,
      success_rate: 2 / 3,
      avg_duration_ms: 300,
      p95_duration_ms: 480,
      rows_returned: 42,
    },
    connectors: { configured: 1, active: 1, last_test_passed: 0, last_test_failed: 1, untested: 0, requests: 4, failures: 1, rejected: 1, failure_rate: 0.25, avg_duration_ms: 80 },
    exports: { requested: 3, completed: 0, failed: 1, cancelled: 1, expired: 0, revoked: 0, in_progress: 1, downloads: 1, by_format: [] },
    users: { active_users: 3, sign_ins: 3, failed_sign_ins: 1, accounts: 3, active_accounts: 3 },
    errors: 4,
    ...overrides,
  };
}

export function makeTimeseries(overrides: Partial<Timeseries> = {}): Timeseries {
  return {
    metric: "ai_requests",
    interval: "day",
    timezone: "UTC",
    unit: "requests",
    date_from: "2026-11-29T00:00:00Z",
    date_to: "2026-12-01T09:30:00Z",
    points: [
      { bucket_start: "2026-11-29T00:00:00Z", value: 0 },
      { bucket_start: "2026-11-30T00:00:00Z", value: 2 },
      { bucket_start: "2026-12-01T00:00:00Z", value: 1 },
    ],
    ...overrides,
  };
}

export function makeConnectorHealth(): ConnectorHealthList {
  return {
    date_from: "2026-11-24T09:30:00Z",
    date_to: "2026-12-01T09:30:00Z",
    truncated: false,
    items: [
      {
        id: CONNECTOR_ID,
        name: "Sales API",
        is_active: true,
        last_test_status: "failed",
        last_tested_at: "2026-12-01T08:00:00Z",
        last_error_category: "timeout",
        requests: 3,
        failures: 2,
        rejected: 0,
        failure_rate: 2 / 3,
        avg_duration_ms: 30,
        last_failure_at: "2026-12-01T08:00:00Z",
      },
    ],
  };
}

export function makeSystemHealth(overrides: Partial<SystemHealth> = {}): SystemHealth {
  return {
    checked_at: "2026-12-01T09:30:00Z",
    components: [
      { name: "database", status: "ok", message: "Reachable." },
      { name: "ai_provider", status: "ok", message: "NVIDIA is configured." },
      { name: "connectors", status: "degraded", message: "1 connector failed its last test." },
      { name: "encryption", status: "ok", message: "Configured." },
      { name: "export_worker", status: "ok", message: "Running." },
    ],
    recent_errors: [
      {
        source: "connector",
        source_label: "Connectors",
        action: "executed",
        outcome: "failure",
        occurred_at: "2026-12-01T09:00:00Z",
        resource_type: "connector",
        record_id: RECORD_ID,
      },
    ],
    errors_last_24h: 2,
    ...overrides,
  };
}
