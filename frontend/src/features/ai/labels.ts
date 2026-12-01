import { humanize } from "@/utils/format";

const CATEGORY_LABELS: Record<string, string> = {
  configuration: "Configuration",
  authentication: "Authentication rejected",
  rate_limited: "Rate limited",
  timeout: "Timed out",
  connection: "Connection failed",
  invalid_request: "Request rejected",
  malformed_response: "Unusable response",
  unavailable: "Provider unavailable",
};

export function categoryLabel(category: string | null): string {
  if (!category) return "";
  return CATEGORY_LABELS[category] ?? humanize(category);
}

export function tokens(value: number | null): string {
  return value === null ? "—" : value.toLocaleString();
}
