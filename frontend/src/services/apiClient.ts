import { appConfig } from "@/services/config";
import type { ApiErrorResponse } from "@/types/api";

export type ApiErrorCode = "timeout" | "network_error" | "invalid_response" | "http_error" | (string & {});

/** Error raised for every failed API call: HTTP errors, network failures, timeouts and malformed bodies. */
export class ApiError extends Error {
  readonly status: number;
  readonly code: ApiErrorCode;
  readonly details?: unknown;
  readonly requestId?: string;

  constructor(message: string, options: { status: number; code: ApiErrorCode; details?: unknown; requestId?: string }) {
    super(message);
    this.name = "ApiError";
    this.status = options.status;
    this.code = options.code;
    this.details = options.details;
    this.requestId = options.requestId;
  }
}

export interface RequestOptions {
  method?: "GET" | "POST" | "PUT" | "PATCH" | "DELETE";
  body?: unknown;
  signal?: AbortSignal;
  /** HTTP statuses that resolve with the parsed body instead of throwing (e.g. 503 from a health check). */
  acceptStatuses?: readonly number[];
  /** Extra headers for this request only. */
  headers?: Record<string, string>;
  /** Send and accept cookies cross-origin. Only the auth endpoints that use the refresh cookie need it. */
  withCredentials?: boolean;
  /**
   * Skip the authentication layer: no bearer token, and no refresh-and-retry on 401.
   * Used by the auth endpoints themselves.
   */
  anonymous?: boolean;
  /** Resolve a successful response as a Blob (file downloads such as CSV). Errors are still parsed as JSON. */
  asBlob?: boolean;
}

/** Supplies extra headers per request (the bearer token, from the authentication module). */
export type HeadersProvider = () => Record<string, string>;

/**
 * Called when an authenticated request answers 401. Resolves true when a new
 * access token was obtained (the request is then retried once), false otherwise.
 */
export type UnauthorizedHandler = () => Promise<boolean>;

export interface ApiClientOptions {
  baseUrl: string;
  timeoutMs: number;
  fetchImpl?: typeof fetch;
  headersProvider?: HeadersProvider;
}

function isErrorEnvelope(value: unknown): value is ApiErrorResponse {
  if (typeof value !== "object" || value === null || !("error" in value)) return false;
  const error = (value as { error: unknown }).error;
  return typeof error === "object" && error !== null && typeof (error as { message?: unknown }).message === "string";
}

export class ApiClient {
  private readonly baseUrl: string;
  private readonly timeoutMs: number;
  private readonly fetchImpl: typeof fetch;
  private headersProvider?: HeadersProvider;
  private unauthorizedHandler?: UnauthorizedHandler;

  constructor({ baseUrl, timeoutMs, fetchImpl, headersProvider }: ApiClientOptions) {
    this.baseUrl = baseUrl.replace(/\/+$/, "");
    this.timeoutMs = timeoutMs;
    this.fetchImpl = fetchImpl ?? ((...args) => globalThis.fetch(...args));
    this.headersProvider = headersProvider;
  }

  /** Connects the authentication layer: bearer headers and refresh-on-401. */
  useAuthentication(headersProvider: HeadersProvider, unauthorizedHandler: UnauthorizedHandler): void {
    this.headersProvider = headersProvider;
    this.unauthorizedHandler = unauthorizedHandler;
  }

  get<T>(path: string, options: Omit<RequestOptions, "method" | "body"> = {}): Promise<T> {
    return this.request<T>(path, { ...options, method: "GET" });
  }

  post<T>(path: string, body?: unknown, options: Omit<RequestOptions, "method" | "body"> = {}): Promise<T> {
    return this.request<T>(path, { ...options, method: "POST", body });
  }

  patch<T>(path: string, body?: unknown, options: Omit<RequestOptions, "method" | "body"> = {}): Promise<T> {
    return this.request<T>(path, { ...options, method: "PATCH", body });
  }

  delete<T>(path: string, options: Omit<RequestOptions, "method" | "body"> = {}): Promise<T> {
    return this.request<T>(path, { ...options, method: "DELETE" });
  }

  async request<T>(path: string, options: RequestOptions = {}): Promise<T> {
    try {
      return await this.send<T>(path, options);
    } catch (error) {
      // One refresh-and-retry per request: a second 401 is final, so this can never loop.
      if (
        error instanceof ApiError &&
        error.status === 401 &&
        !options.anonymous &&
        this.unauthorizedHandler &&
        (await this.unauthorizedHandler())
      ) {
        return this.send<T>(path, options);
      }
      throw error;
    }
  }

  /**
   * Opens a long-lived response (Server-Sent Events) with the same authentication as other calls, retrying once
   * after a refreshed token. No timeout applies: the caller ends it with ``signal``. Errors are thrown as ApiError.
   */
  async openStream(path: string, { signal, headers = {} }: { signal?: AbortSignal; headers?: Record<string, string> } = {}): Promise<Response> {
    const open = () =>
      this.fetchImpl(this.url(path), {
        method: "GET",
        headers: { Accept: "text/event-stream", ...this.headersProvider?.(), ...headers },
        signal,
        credentials: "same-origin",
      });
    let response: Response;
    try {
      response = await open();
      if (response.status === 401 && this.unauthorizedHandler && (await this.unauthorizedHandler())) response = await open();
    } catch (error) {
      if (signal?.aborted) throw error;
      throw new ApiError("Unable to reach the OpsPilot AI server.", { status: 0, code: "network_error" });
    }
    if (response.ok) return response;
    const payload = await this.parseBody(response).catch(() => undefined);
    if (isErrorEnvelope(payload)) {
      throw new ApiError(payload.error.message, { status: response.status, code: payload.error.code, details: payload.error.details });
    }
    throw new ApiError(`The request failed with status ${response.status}.`, { status: response.status, code: "http_error" });
  }

  private async send<T>(path: string, options: RequestOptions): Promise<T> {
    const { method = "GET", body, signal, acceptStatuses = [], headers = {}, withCredentials, anonymous, asBlob } = options;
    const timeoutSignal = AbortSignal.timeout(this.timeoutMs);
    const combinedSignal = signal ? AbortSignal.any([signal, timeoutSignal]) : timeoutSignal;

    let response: Response;
    try {
      response = await this.fetchImpl(this.url(path), {
        method,
        headers: {
          Accept: "application/json",
          ...(body !== undefined ? { "Content-Type": "application/json" } : {}),
          ...(anonymous ? {} : this.headersProvider?.()),
          ...headers,
        },
        body: body !== undefined ? JSON.stringify(body) : undefined,
        signal: combinedSignal,
        credentials: withCredentials ? "include" : "same-origin",
      });
    } catch (error) {
      if (timeoutSignal.aborted) {
        throw new ApiError(`The request timed out after ${this.timeoutMs} ms.`, { status: 0, code: "timeout" });
      }
      if (signal?.aborted) throw error; // caller cancelled (e.g. query unmounted): not an API failure
      throw new ApiError("Unable to reach the OpsPilot AI server.", { status: 0, code: "network_error" });
    }

    const requestId = response.headers.get("X-Request-ID") ?? undefined;
    if (asBlob && response.ok) return (await response.blob()) as T;
    const payload = await this.parseBody(response);

    if (response.ok || acceptStatuses.includes(response.status)) {
      return payload as T;
    }
    if (isErrorEnvelope(payload)) {
      throw new ApiError(payload.error.message, {
        status: response.status,
        code: payload.error.code,
        details: payload.error.details,
        requestId: payload.error.request_id ?? requestId,
      });
    }
    throw new ApiError(`The request failed with status ${response.status}.`, {
      status: response.status,
      code: "http_error",
      requestId,
    });
  }

  private url(path: string): string {
    return `${this.baseUrl}/${path.replace(/^\/+/, "")}`;
  }

  private async parseBody(response: Response): Promise<unknown> {
    if (response.status === 204) return undefined;
    const contentType = response.headers.get("Content-Type") ?? "";
    if (!contentType.includes("application/json")) return undefined;
    try {
      return await response.json();
    } catch {
      throw new ApiError("The server returned a malformed response.", {
        status: response.status,
        code: "invalid_response",
      });
    }
  }
}

export const apiClient = new ApiClient({ baseUrl: appConfig.apiBaseUrl, timeoutMs: appConfig.apiTimeoutMs });
