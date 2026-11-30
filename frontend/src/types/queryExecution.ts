/** Module 12: query execution and results. Every state comes from the server; the browser never sends SQL. */

export type ExecutionStatus =
  | "pending"
  | "running"
  | "succeeded"
  | "failed"
  | "timed_out"
  | "outcome_unknown"
  | "rejected"
  | "cancelled";

export type ResultDataType = "string" | "integer" | "decimal" | "float" | "boolean" | "date" | "datetime" | "json" | "null" | "unknown";

export type Delivery = "delivered" | "withheld" | "expired" | "restricted" | "none";

export interface ExecutionError {
  category: string;
  message: string;
}

export interface ResultColumn {
  name: string;
  data_type: ResultDataType;
  nullable: boolean;
  timezone: "utc" | "naive" | "mixed" | null;
  type_source: "declared" | "inferred";
}

export interface RequestingUser {
  user_id: string;
  full_name: string | null;
  email: string | null;
}

export interface ExecutionSummary {
  execution_id: string;
  approval_id: string | null;
  generation_id: string | null;
  status: ExecutionStatus;
  /** False for timed_out / outcome_unknown: the company API may have run the query. */
  outcome_known: boolean;
  error: ExecutionError | null;
  created_at: string;
  started_at: string | null;
  completed_at: string | null;
  duration_ms: number | null;
  rows_returned: number | null;
  truncated: boolean;
  schema_version: number | null;
  query_hash: string | null;
  is_own: boolean;
  requested_by: RequestingUser | null;
}

export interface ExecutionPage {
  items: ExecutionSummary[];
  total: number;
  offset: number;
  limit: number;
}

/** A cell as the server normalised it: decimals and very large integers arrive as exact strings. */
export type ResultValue = string | number | boolean | null | Record<string, unknown> | unknown[];

export interface QueryExecutionResult extends ExecutionSummary {
  delivery: Delivery;
  delivery_message: string | null;
  columns: ResultColumn[];
  rows: Record<string, ResultValue>[];
  row_count: number;
  rows_received: number | null;
  truncation_reasons: ("row_limit" | "size_limit")[];
  limit_reached: boolean;
  query_row_limit: number | null;
  withheld_columns_count: number;
  external_execution_time_ms: number | null;
  response_size_bytes: number | null;
  result_expires_at: string | null;
  correlation_id: string | null;
  sql: string | null;
  sql_visible: boolean;
  can_export: boolean;
}

export interface ExecutionQuery {
  offset: number;
  limit: number;
  status?: ExecutionStatus | "";
  from?: string;
  to?: string;
  scope?: "mine" | "all";
}
