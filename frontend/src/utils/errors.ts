import { ApiError } from "@/services/apiClient";

/** A message that is safe and useful to show for a failed API call. */
export function errorMessage(error: unknown, fallback = "Something went wrong. Try again."): string {
  if (error instanceof ApiError) {
    // The concurrency limit explains itself; other 429s are rate limits.
    if (error.status === 429 && error.code !== "SQL_EXECUTION_CONCURRENCY_LIMIT") return "Too many attempts. Wait a few minutes and try again.";
    return error.message || fallback;
  }
  return fallback;
}
