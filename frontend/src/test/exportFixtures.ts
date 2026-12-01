import type { ExportConfig, ExportJob, ExportOptions, ExportPage } from "@/types/exports";

export const EXPORT_ID = "e1e1e1e1-e1e1-4e1e-8e1e-e1e1e1e1e1e1";

export function makeExportOptions(overrides: Partial<ExportOptions> = {}): ExportOptions {
  return {
    can_export: true,
    sources: [
      { source_type: "query_result", formats: ["csv", "xlsx", "pdf"] },
      { source_type: "answer", formats: ["pdf"] },
      { source_type: "visualization", formats: ["pdf", "png"] },
      { source_type: "report", formats: ["pdf"] },
    ],
    retention_hours: 24,
    max_rows: 100000,
    pdf_max_table_rows: 500,
    background_threshold_rows: 2000,
    ...overrides,
  };
}

export function makeExportJob(overrides: Partial<ExportJob> = {}): ExportJob {
  return {
    export_id: EXPORT_ID,
    source_type: "query_result",
    format: "csv",
    status: "completed",
    processing_mode: "immediate",
    execution_id: "b2b2b2b2-b2b2-4b2b-8b2b-b2b2b2b2b2b2",
    answer_id: null,
    visualization_id: null,
    file_name: "opspilot-query-result-20261201-0930.csv",
    content_type: "text/csv; charset=utf-8",
    file_size_bytes: 2048,
    row_count: 2,
    column_count: 2,
    truncated: false,
    error: null,
    created_at: "2026-12-01T09:30:00Z",
    started_at: "2026-12-01T09:30:00Z",
    completed_at: "2026-12-01T09:30:01Z",
    expires_at: "2026-12-02T09:30:01Z",
    download_count: 0,
    last_downloaded_at: null,
    downloadable: true,
    cancellable: false,
    ...overrides,
  };
}

export function makeExportPage(items: ExportJob[], total = items.length): ExportPage {
  return { items, total, offset: 0, limit: 20 };
}

export function makeExportConfig(overrides: Partial<ExportConfig> = {}): ExportConfig {
  const values = {
    enabled_formats: ["csv", "xlsx", "pdf", "png"] as ExportConfig["values"]["enabled_formats"],
    retention_hours: 24,
    max_rows: 100000,
    max_file_bytes: 52428800,
    max_generation_seconds: 60,
    pdf_max_table_rows: 500,
    background_threshold_rows: 2000,
  };
  return {
    values,
    defaults: values,
    customized: false,
    max_active_per_user: 3,
    rate_limit_per_user: 20,
    storage_configured: true,
    ...overrides,
  };
}
