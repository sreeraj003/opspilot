/**
 * Module 16: data export and report generation. A request names what to export by id (an execution, an answer, a
 * saved visualization) and a format; the server reads the persisted, re-authorized content itself. No request sends
 * rows, SQL, file names or paths.
 */

import type { ChartType } from "@/types/visualizations";

export type ExportSourceType = "query_result" | "answer" | "visualization" | "report";
export type ExportFormat = "csv" | "xlsx" | "pdf" | "png";
export type ExportStatus = "pending" | "running" | "completed" | "failed" | "cancelled" | "expired" | "revoked";

export interface ReportOptions {
  include_answer: boolean;
  include_charts: boolean;
  include_table: boolean;
}

export interface CreateExportRequest {
  source_type: ExportSourceType;
  format: ExportFormat;
  execution_id?: string;
  answer_id?: string;
  visualization_id?: string;
  chart_type?: ChartType;
  visualization_ids?: string[];
  report?: ReportOptions;
}

export interface ExportErrorView {
  code: string;
  message: string;
}

export interface ExportJob {
  export_id: string;
  source_type: ExportSourceType;
  format: ExportFormat;
  status: ExportStatus;
  processing_mode: "immediate" | "background";
  execution_id: string;
  answer_id: string | null;
  visualization_id: string | null;
  file_name: string | null;
  content_type: string | null;
  file_size_bytes: number | null;
  row_count: number | null;
  column_count: number | null;
  truncated: boolean;
  error: ExportErrorView | null;
  created_at: string;
  started_at: string | null;
  completed_at: string | null;
  expires_at: string | null;
  download_count: number;
  last_downloaded_at: string | null;
  downloadable: boolean;
  cancellable: boolean;
}

export interface ExportStatusView {
  export_id: string;
  status: ExportStatus;
  error: ExportErrorView | null;
  downloadable: boolean;
  expires_at: string | null;
}

export interface ExportPage {
  items: ExportJob[];
  total: number;
  offset: number;
  limit: number;
}

export interface ExportQuery {
  offset: number;
  limit: number;
  status?: ExportStatus;
  source_type?: ExportSourceType;
  format?: ExportFormat;
}

export interface ExportFormatOption {
  source_type: ExportSourceType;
  formats: ExportFormat[];
}

/** What the current user can export. Only for showing usable actions: the server checks every request. */
export interface ExportOptions {
  can_export: boolean;
  sources: ExportFormatOption[];
  retention_hours: number;
  max_rows: number;
  pdf_max_table_rows: number;
  background_threshold_rows: number;
}

export interface ExportConfigValues {
  enabled_formats: ExportFormat[];
  retention_hours: number;
  max_rows: number;
  max_file_bytes: number;
  max_generation_seconds: number;
  pdf_max_table_rows: number;
  background_threshold_rows: number;
}

export interface ExportConfig {
  values: ExportConfigValues;
  defaults: ExportConfigValues;
  customized: boolean;
  max_active_per_user: number;
  rate_limit_per_user: number;
  storage_configured: boolean;
}

export interface CleanupResult {
  expired: number;
  files_deleted: number;
  failed_interrupted: number;
}
