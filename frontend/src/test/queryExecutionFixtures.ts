import { GENERATION_ID } from "@/test/sqlGenerationFixtures";
import { APPROVAL_ID, QUERY_HASH } from "@/test/sqlSecurityFixtures";
import type { ExecutionPage, ExecutionSummary, QueryExecutionResult } from "@/types/queryExecution";

export const EXECUTION_ID = "ffffffff-ffff-4fff-8fff-ffffffffffff";

export function makeSummary(overrides: Partial<ExecutionSummary> = {}): ExecutionSummary {
  return {
    execution_id: EXECUTION_ID,
    approval_id: APPROVAL_ID,
    generation_id: GENERATION_ID,
    status: "succeeded",
    outcome_known: true,
    error: null,
    created_at: "2026-11-27T10:01:00Z",
    started_at: "2026-11-27T10:01:00Z",
    completed_at: "2026-11-27T10:01:01Z",
    duration_ms: 120,
    rows_returned: 2,
    truncated: false,
    schema_version: 3,
    query_hash: QUERY_HASH,
    is_own: true,
    requested_by: null,
    ...overrides,
  };
}

export function makeExecution(overrides: Partial<QueryExecutionResult> = {}): QueryExecutionResult {
  return {
    ...makeSummary(),
    delivery: "delivered",
    delivery_message: null,
    columns: [
      { name: "month", data_type: "string", nullable: false, timezone: null, type_source: "inferred" },
      { name: "revenue", data_type: "decimal", nullable: false, timezone: null, type_source: "inferred" },
    ],
    rows: [
      { month: "2026-10", revenue: "125000.10" },
      { month: "2026-11", revenue: "142000" },
    ],
    row_count: 2,
    rows_received: 2,
    truncation_reasons: [],
    limit_reached: false,
    query_row_limit: 5,
    withheld_columns_count: 0,
    external_execution_time_ms: 45,
    response_size_bytes: 200,
    result_expires_at: "2026-11-27T11:01:01Z",
    correlation_id: "12121212-1212-4121-8121-121212121212",
    sql: null,
    sql_visible: false,
    can_export: false,
    ...overrides,
  };
}

export function makeFailure(overrides: Partial<QueryExecutionResult> = {}): QueryExecutionResult {
  return makeExecution({
    status: "failed",
    delivery: "none",
    columns: [],
    rows: [],
    row_count: 0,
    rows_received: null,
    rows_returned: null,
    error: { category: "external_api_unavailable", message: "The company API could not be reached. The query was not run." },
    ...overrides,
  });
}

export function makePage(items: ExecutionSummary[], total = items.length): ExecutionPage {
  return { items, total, offset: 0, limit: 20 };
}
