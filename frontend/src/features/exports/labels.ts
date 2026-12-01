import type { StatusTone } from "@/components/ui/StatusIndicator";
import { ApiError } from "@/services/apiClient";
import type { CreateExportRequest, ExportFormat, ExportOptions, ExportSourceType, ExportStatus } from "@/types/exports";
import { errorMessage } from "@/utils/errors";

export const FORMAT_LABEL: Record<ExportFormat, string> = {
  csv: "CSV",
  xlsx: "Excel (.xlsx)",
  pdf: "PDF",
  png: "PNG image",
};

export const SOURCE_LABEL: Record<ExportSourceType, string> = {
  query_result: "Query result",
  answer: "Business answer",
  visualization: "Chart",
  report: "Report",
};

export const EXPORT_STATUS: Record<ExportStatus, { tone: StatusTone; label: string }> = {
  pending: { tone: "info", label: "Queued" },
  running: { tone: "info", label: "Generating" },
  completed: { tone: "success", label: "Ready" },
  failed: { tone: "danger", label: "Failed" },
  cancelled: { tone: "neutral", label: "Cancelled" },
  expired: { tone: "neutral", label: "Expired" },
  revoked: { tone: "warning", label: "Access revoked" },
};

export const ALL_FORMATS: ExportFormat[] = ["csv", "xlsx", "pdf", "png"];
export const STATUS_FILTERS: ExportStatus[] = ["completed", "pending", "running", "failed", "cancelled", "expired", "revoked"];

export function isActive(status: ExportStatus): boolean {
  return status === "pending" || status === "running";
}

/** A clear message for a failed export call. Permission and expiry answers keep the server's wording. */
export function exportErrorMessage(error: unknown, fallback = "The export could not be created."): string {
  if (error instanceof ApiError) {
    if (error.status === 403) return error.message || "You are not allowed to export this content.";
    if (error.status === 410) return error.message || "This export has expired. Create a new one.";
    if (error.status === 429 && error.code === "EXPORT_ACTIVE_LIMIT") return error.message;
  }
  return errorMessage(error, fallback);
}

export function formatBytes(bytes: number | null | undefined): string {
  if (bytes === null || bytes === undefined) return "—";
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  return `${(bytes / (1024 * 1024)).toFixed(1)} MB`;
}

/** Whether the server offers this source and format to the current user (a UI hint; every request is checked). */
export function isOffered(options: ExportOptions | undefined, request: CreateExportRequest): boolean {
  if (!options?.can_export) return false;
  return options.sources.some((source) => source.source_type === request.source_type && source.formats.includes(request.format));
}
