/** Contracts of the Module 17 administration APIs (installation settings, audit log, usage monitoring). */

import type { AIProviderTestResult } from "@/types/ai";

export type JsonValue = string | number | boolean | null | JsonValue[] | { [key: string]: JsonValue };

export type SettingsSectionName = "general" | "ai" | "query_limits" | "retention" | "security";

export interface SettingField {
  key: string;
  label: string;
  description: string;
  kind: "integer" | "number" | "boolean" | "string" | "choice";
  value: JsonValue;
  environment_value: JsonValue;
  overridden: boolean;
  source: "override" | "environment" | "default";
  ignored_override: boolean;
  minimum: number | null;
  maximum: number | null;
  env_ceiling: boolean;
  disable_only: boolean;
  nullable: boolean;
  choices: string[];
  unit: string | null;
}

export interface SettingSection {
  name: SettingsSectionName;
  title: string;
  description: string;
  fields: SettingField[];
  notes: string[];
  updated_at: string | null;
}

export interface SettingProblem {
  field: string | null;
  message: string;
}

export interface SettingChange {
  field: string;
  old: JsonValue;
  new: JsonValue;
}

export interface SettingsValidationResult {
  valid: boolean;
  problems: SettingProblem[];
  changes: SettingChange[];
}

export interface ProviderCredentialStatus {
  provider: string;
  display_name: string;
  source: "database" | "environment" | null;
  database_key_configured: boolean;
  database_key_readable: boolean;
  environment_key_configured: boolean;
  updated_at: string | null;
}

export interface ProviderStatus {
  name: string;
  display_name: string;
  model: string | null;
  base_url: string | null;
  is_active: boolean;
  configured: boolean;
  missing_settings: string[];
}

export interface ConnectorConfigurationSummary {
  total: number;
  active: number;
  inactive: number;
  test_passed: number;
  test_failed: number;
  untested: number;
  encryption_configured: boolean;
  allowed_hosts: number;
  allowed_private_networks: number;
  plain_http_allowed: boolean;
  max_timeout_seconds: number;
  max_response_bytes: number;
}

export interface UnavailableSetting {
  key: string;
  label: string;
  reason: string;
}

export interface InstallationSettings {
  sections: SettingSection[];
  providers: ProviderStatus[];
  credentials: ProviderCredentialStatus[];
  encryption_configured: boolean;
  connectors: ConnectorConfigurationSummary;
  unavailable: UnavailableSetting[];
  can_manage: boolean;
}

export interface InstallationProfile {
  installation_name: string;
  timezone: string;
  locale: string;
  currency: string | null;
}

export type SettingValues = Record<string, JsonValue>;

export type AISettingsTestResult = AIProviderTestResult;

// --- audit ---------------------------------------------------------------------------------------------------

export type AuditOutcome = "success" | "failure" | "denied";

export interface AuditActor {
  id: string;
  email: string | null;
  full_name: string | null;
}

export interface AuditRecord {
  id: string;
  source: string;
  source_label: string;
  category: string;
  occurred_at: string;
  action: string;
  outcome: AuditOutcome;
  actor: AuditActor | null;
  subject_user_id: string | null;
  resource_type: string | null;
  resource_id: string | null;
  request_id: string | null;
}

export interface AuditRecordDetail extends AuditRecord {
  metadata: Record<string, JsonValue>;
  metadata_restricted: boolean;
}

export interface AuditPage {
  items: AuditRecord[];
  total: number;
  total_is_lower_bound: boolean;
  offset: number;
  limit: number;
  date_from: string;
  date_to: string;
}

export interface AuditSource {
  name: string;
  label: string;
  category: string;
  actions: string[];
}

export interface AuditFacets {
  sources: AuditSource[];
  outcomes: AuditOutcome[];
  max_range_days: number;
  default_range_days: number;
}

export interface AuditQuery {
  offset: number;
  limit: number;
  date_from?: string;
  date_to?: string;
  source?: string;
  action?: string;
  outcome?: AuditOutcome;
  actor_user_id?: string;
  resource_type?: string;
  resource_id?: string;
}

export interface RetentionTableStatus {
  table: string;
  kind: "audit" | "usage";
  expired_records: number;
  expired_is_lower_bound: boolean;
}

export interface RetentionStatus {
  audit_retention_days: number | null;
  usage_retention_days: number | null;
  audit_cutoff: string | null;
  usage_cutoff: string | null;
  tables: RetentionTableStatus[];
  last_run_at: string | null;
}

export interface RetentionRunResult {
  deleted: Record<string, number>;
  complete: boolean;
  audit_cutoff: string | null;
  usage_cutoff: string | null;
}

// --- usage ---------------------------------------------------------------------------------------------------

export interface Unavailable {
  available: false;
  reason: string;
}

export interface AIProviderUsage {
  provider: string;
  model: string;
  requests: number;
  failed: number;
  requests_with_usage: number;
  total_tokens: number | null;
}

export interface AIUsageSummary {
  requests: number;
  successful: number;
  failed: number;
  success_rate: number | null;
  avg_latency_ms: number | null;
  p95_latency_ms: number | null;
  requests_with_usage: number;
  token_usage_available: boolean;
  input_tokens: number | null;
  output_tokens: number | null;
  total_tokens: number | null;
  token_coverage: number | null;
  cost: Unavailable;
  by_provider: AIProviderUsage[];
  by_operation: { operation: string; requests: number; failed: number }[];
}

export interface QueryUsageSummary {
  executions: number;
  succeeded: number;
  failed: number;
  timed_out: number;
  outcome_unknown: number;
  rejected: number;
  cancelled: number;
  in_progress: number;
  success_rate: number | null;
  avg_duration_ms: number | null;
  p95_duration_ms: number | null;
  rows_returned: number;
}

export interface ConnectorUsageSummary {
  configured: number;
  active: number;
  last_test_passed: number;
  last_test_failed: number;
  untested: number;
  requests: number;
  failures: number;
  rejected: number;
  failure_rate: number | null;
  avg_duration_ms: number | null;
}

export interface ExportUsageSummary {
  requested: number;
  completed: number;
  failed: number;
  cancelled: number;
  expired: number;
  revoked: number;
  in_progress: number;
  downloads: number;
  by_format: { format: string; requested: number; failed: number }[];
}

export interface UserActivitySummary {
  active_users: number;
  sign_ins: number;
  failed_sign_ins: number;
  accounts: number;
  active_accounts: number;
}

export interface UsageSummary {
  date_from: string;
  date_to: string;
  ai: AIUsageSummary;
  queries: QueryUsageSummary;
  connectors: ConnectorUsageSummary;
  exports: ExportUsageSummary;
  users: UserActivitySummary;
  errors: number;
}

export type TimeseriesMetric =
  | "ai_requests"
  | "ai_failures"
  | "ai_tokens"
  | "ai_latency_avg"
  | "query_executions"
  | "query_failures"
  | "query_latency_avg"
  | "connector_requests"
  | "connector_failures"
  | "exports"
  | "export_failures"
  | "active_users"
  | "sign_ins"
  | "failed_sign_ins";

export type UsageInterval = "hour" | "day";

export interface UsageRange {
  date_from: string;
  date_to?: string;
}

export interface Timeseries {
  metric: TimeseriesMetric;
  interval: UsageInterval;
  timezone: string;
  unit: string;
  date_from: string;
  date_to: string;
  points: { bucket_start: string; value: number | null }[];
}

export interface ConnectorHealth {
  id: string;
  name: string;
  is_active: boolean;
  last_test_status: string;
  last_tested_at: string | null;
  last_error_category: string | null;
  requests: number;
  failures: number;
  rejected: number;
  failure_rate: number | null;
  avg_duration_ms: number | null;
  last_failure_at: string | null;
}

export interface ConnectorHealthList {
  date_from: string;
  date_to: string;
  items: ConnectorHealth[];
  truncated: boolean;
}

export interface RecentError {
  source: string;
  source_label: string;
  action: string;
  outcome: "failure" | "denied";
  occurred_at: string;
  resource_type: string | null;
  record_id: string;
}

export type ComponentStatus = "ok" | "degraded" | "unavailable" | "not_configured";

export interface SystemHealth {
  checked_at: string;
  components: { name: string; status: ComponentStatus; message: string }[];
  recent_errors: RecentError[];
  errors_last_24h: number;
}
