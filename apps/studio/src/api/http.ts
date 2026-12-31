import { API_BASE_URL } from "../config/runtime";
import { reportNetworkOffline, reportNetworkOnline } from "./networkStatus";
import type { ProblemDetails } from "./types";

const MUTATING_METHODS = new Set(["POST", "PUT", "PATCH", "DELETE"]);
const CSRF_PATH = "/api/v1/auth/csrf";
const FORBIDDEN_PREFIXES = ["/api/desktop/v1", "/mcp/v1"];
const CSRF_RETRY_CODES = new Set(["CSRF_TOKEN_INVALID", "CSRF_VALIDATION_FAILED"]);

export interface UnauthorizedEvent {
  status: number;
  code: string;
  detail: string;
  reason?: string;
}

export interface StudioRequestInit extends RequestInit {
  skipAuthRedirect?: boolean;
  skipCsrf?: boolean;
}

type UnauthorizedHandler = (event: UnauthorizedEvent) => void;

let unauthorizedHandler: UnauthorizedHandler | null = null;
let cachedCsrfToken: string | null = null;
let inflightCsrfPromise: Promise<string> | null = null;

export function registerUnauthorizedHandler(handler: UnauthorizedHandler | null): void {
  unauthorizedHandler = handler;
}

export function clearCsrfToken(): void {
  cachedCsrfToken = null;
  inflightCsrfPromise = null;
}

export function getCachedCsrfToken(): string | null {
  return cachedCsrfToken;
}

export function encodePathSegment(segment: string): string {
  return encodeURIComponent(segment);
}

export function apiUrl(path: string, base: string = API_BASE_URL): string {
  const normalizedBase = base.trim().replace(/\/+$/, "");
  if (!normalizedBase) return path;
  if (normalizedBase.endsWith("/api") && path.startsWith("/api/")) {
    return `${normalizedBase}${path.slice(4)}`;
  }
  return `${normalizedBase}${path}`;
}

export function isAbortError(error: unknown): boolean {
  if (typeof DOMException !== "undefined" && error instanceof DOMException) {
    return error.name === "AbortError";
  }
  return error instanceof Error && error.name === "AbortError";
}

function createAbortError(reason?: unknown): Error {
  if (isAbortError(reason) && reason instanceof Error) {
    return reason;
  }
  if (typeof DOMException !== "undefined") {
    return new DOMException("The operation was aborted.", "AbortError");
  }
  const err = new Error("The operation was aborted.");
  err.name = "AbortError";
  return err;
}

export class ApiProblem extends Error {
  constructor(public readonly problem: ProblemDetails) {
    super(problem.detail);
    this.name = "ApiProblem";
  }
}

export class ApiTransportError extends Error {
  constructor() {
    super("Request outcome is unknown; please retry or recover the operation.");
    this.name = "ApiTransportError";
  }
}

export class ApiResponseParseError extends Error {
  constructor(public readonly jobPath: string | null) {
    super(jobPath ? "Operation accepted; recovering job status." : "Response could not be parsed.");
    this.name = "ApiResponseParseError";
  }
}

export class ApiForbiddenEndpointError extends Error {
  constructor(public readonly targetPath: string) {
    super(`Forbidden browser endpoint: ${targetPath}`);
    this.name = "ApiForbiddenEndpointError";
  }
}

export class ApiForbiddenHeaderError extends Error {
  constructor(public readonly headerName: string) {
    super(`Forbidden browser request header: ${headerName}`);
    this.name = "ApiForbiddenHeaderError";
  }
}

function safeJobPathFromLocation(location: string | null): string | null {
  if (!location) return null;
  try {
    const resolved = new URL(location, globalThis.location?.origin ?? "http://localhost");
    if (
      resolved.origin !== (globalThis.location?.origin ?? resolved.origin) ||
      resolved.search ||
      resolved.hash
    ) {
      return null;
    }
    const match = resolved.pathname.match(/^\/api\/v1\/jobs\/([A-Za-z0-9-]+)$/);
    return match ? `/jobs/${match[1]}` : null;
  } catch {
    return null;
  }
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

function readString(value: unknown): string | undefined {
  return typeof value === "string" ? value : undefined;
}

function readNumber(value: unknown): number | undefined {
  return typeof value === "number" && Number.isFinite(value) ? value : undefined;
}

function parseRetryAfter(value: string | null): number | undefined {
  if (!value) return undefined;
  const parsed = Number(value.trim());
  if (Number.isFinite(parsed) && parsed >= 0) {
    return parsed;
  }
  return undefined;
}

export function assertAllowedEndpoint(rawPath: string): string {
  const resolvedBase = globalThis.location?.origin ?? "http://localhost";
  let parsed: URL;
  try {
    parsed = new URL(rawPath, resolvedBase);
  } catch {
    throw new ApiForbiddenEndpointError(rawPath);
  }
  if (parsed.origin !== resolvedBase) {
    throw new ApiForbiddenEndpointError(rawPath);
  }
  for (const prefix of FORBIDDEN_PREFIXES) {
    if (parsed.pathname === prefix || parsed.pathname.startsWith(`${prefix}/`)) {
      throw new ApiForbiddenEndpointError(parsed.pathname);
    }
  }
  return rawPath;
}

function assertNoForbiddenHeaders(headers: Headers): void {
  if (headers.has("authorization")) {
    throw new ApiForbiddenHeaderError("Authorization");
  }
}

function parseErrorPayload(
  raw: unknown,
  fallback: ProblemDetails,
  response: Response,
): ProblemDetails {
  const reasonHeader = response.headers.get("X-Sage-Auth-Reason") ?? undefined;
  const headerRequestId = response.headers.get("X-Request-Id") ?? fallback.request_id;
  const retryAfterSeconds = parseRetryAfter(response.headers.get("Retry-After"));
  if (!isRecord(raw)) {
    return { ...fallback, reason: reasonHeader, retry_after_seconds: retryAfterSeconds };
  }

  // Soul RefusedEnvelope: { state: "refused", code: "..." }
  if (raw.state === "refused" && typeof raw.code === "string") {
    return {
      ...fallback,
      code: raw.code,
      request_id: headerRequestId,
      reason: reasonHeader,
      retry_after_seconds: retryAfterSeconds,
    };
  }

  // Soul ErrorEnvelope: { error: { code, message, field?, reason_code?, reason? }, request_id? }
  if (isRecord(raw.error)) {
    const err = raw.error;
    const errCode = readString(err.code);
    if (errCode !== undefined) {
      const reasonCode = readString(err.reason_code);
      const message = readString(err.message);
      const bodyRequestId = readString(raw.request_id);
      return {
        ...fallback,
        code: reasonCode && reasonCode.length > 0 ? reasonCode : errCode,
        detail: message && message.length > 0 ? message : fallback.detail,
        request_id: bodyRequestId && bodyRequestId.length > 0 ? bodyRequestId : headerRequestId,
        reason: reasonHeader,
        retry_after_seconds: retryAfterSeconds,
      };
    }
  }

  // RFC 9457 Problem Details
  return {
    type: readString(raw.type) ?? fallback.type,
    title: readString(raw.title) ?? fallback.title,
    status: readNumber(raw.status) ?? fallback.status,
    detail: readString(raw.detail) ?? fallback.detail,
    code: readString(raw.code) ?? fallback.code,
    request_id: readString(raw.request_id) ?? headerRequestId,
    reason: readString(raw.reason) ?? reasonHeader,
    retry_after_seconds: retryAfterSeconds,
    promoted_to_project_id: readString(raw.promoted_to_project_id),
  };
}

export async function parseProblemFromResponse(response: Response, signal?: AbortSignal): Promise<ProblemDetails> {
  const fallback: ProblemDetails = {
    type: "about:blank",
    title: "Request failed",
    status: response.status,
    detail: `HTTP ${response.status}`,
    code: "HTTP_ERROR",
    request_id: response.headers.get("X-Request-Id") ?? "unknown",
    retry_after_seconds: parseRetryAfter(response.headers.get("Retry-After")),
  };
  try {
    const raw: unknown = await response.json();
    return parseErrorPayload(raw, fallback, response);
  } catch (error) {
    if (isAbortError(error) || signal?.aborted) {
      throw createAbortError(signal?.reason ?? error);
    }
    return fallback;
  }
}

export function notifyUnauthorized(event: UnauthorizedEvent): void {
  clearCsrfToken();
  unauthorizedHandler?.(event);
}

export async function ensureCsrfToken(options?: {
  forceRefresh?: boolean;
  signal?: AbortSignal;
}): Promise<string> {
  if (!options?.forceRefresh && cachedCsrfToken) {
    return cachedCsrfToken;
  }
  if (!options?.forceRefresh && inflightCsrfPromise) {
    return inflightCsrfPromise;
  }

  const fetchPromise = (async () => {
    let response: Response;
    try {
      response = await fetch(apiUrl(CSRF_PATH), {
        method: "GET",
        credentials: "same-origin",
        headers: { Accept: "application/json" },
        signal: options?.signal,
      });
    } catch (error) {
      if (isAbortError(error) || options?.signal?.aborted) {
        throw createAbortError(options?.signal?.reason ?? error);
      }
      reportNetworkOffline();
      throw new ApiTransportError();
    }
    reportNetworkOnline();
    if (!response.ok) {
      const problem = await parseProblemFromResponse(response, options?.signal);
      if (response.status === 401) {
        notifyUnauthorized({
          status: 401,
          code: problem.code,
          detail: problem.detail,
          reason: problem.reason,
        });
      }
      throw new ApiProblem(problem);
    }
    const payload = (await response.json()) as { csrf_token?: unknown };
    if (typeof payload.csrf_token !== "string" || payload.csrf_token.length === 0) {
      throw new ApiResponseParseError(null);
    }
    cachedCsrfToken = payload.csrf_token;
    return cachedCsrfToken;
  })();

  inflightCsrfPromise = fetchPromise;
  try {
    return await fetchPromise;
  } finally {
    if (inflightCsrfPromise === fetchPromise) {
      inflightCsrfPromise = null;
    }
  }
}

async function sendRequest(
  path: string,
  init: StudioRequestInit | undefined,
  retriedCsrf: boolean,
): Promise<Response> {
  const targetUrl = apiUrl(assertAllowedEndpoint(path));
  const method = (init?.method ?? "GET").toUpperCase();
  const isMutating = MUTATING_METHODS.has(method);
  const isFormData = init?.body instanceof FormData;

  const headers = new Headers(init?.headers);
  if (!isFormData && !headers.has("Content-Type") && init?.body !== undefined) {
    headers.set("Content-Type", "application/json");
  }
  if (!headers.has("Accept")) {
    headers.set("Accept", "application/json");
  }
  assertNoForbiddenHeaders(headers);

  if (isMutating && !init?.skipCsrf && !headers.has("X-CSRF-Token")) {
    const token = await ensureCsrfToken({ signal: init?.signal ?? undefined });
    headers.set("X-CSRF-Token", token);
  }

  let response: Response;
  try {
    response = await fetch(targetUrl, {
      ...init,
      method,
      credentials: "same-origin",
      headers,
    });
  } catch (error) {
    if (isAbortError(error) || init?.signal?.aborted) {
      throw createAbortError(init?.signal?.reason ?? error);
    }
    reportNetworkOffline();
    throw new ApiTransportError();
  }
  reportNetworkOnline();

  if (!response.ok) {
    const problem = await parseProblemFromResponse(response, init?.signal ?? undefined);

    if (response.status === 401) {
      clearCsrfToken();
      if (!init?.skipAuthRedirect) {
        notifyUnauthorized({
          status: 401,
          code: problem.code,
          detail: problem.detail,
          reason: problem.reason,
        });
      }
      throw new ApiProblem(problem);
    }

    if (
      response.status === 403 &&
      isMutating &&
      !init?.skipCsrf &&
      !retriedCsrf &&
      CSRF_RETRY_CODES.has(problem.code)
    ) {
      clearCsrfToken();
      await ensureCsrfToken({ forceRefresh: true, signal: init?.signal ?? undefined });
      const retryHeaders = new Headers(init?.headers);
      retryHeaders.delete("X-CSRF-Token");
      return sendRequest(path, { ...init, headers: retryHeaders }, true);
    }

    throw new ApiProblem(problem);
  }

  return response;
}

export async function probeAuthorizedResource(url: string, signal?: AbortSignal): Promise<void> {
  const safeUrl = assertAllowedEndpoint(url);
  let response: Response;
  try {
    response = await fetch(safeUrl, {
      method: "GET",
      headers: { Range: "bytes=0-0" },
      credentials: "same-origin",
      signal,
    });
  } catch (error) {
    if (isAbortError(error) || signal?.aborted) {
      throw createAbortError(signal?.reason ?? error);
    }
    reportNetworkOffline();
    throw new ApiTransportError();
  }
  reportNetworkOnline();
  if (!response.ok) {
    const problem = await parseProblemFromResponse(response, signal);
    if (response.status === 401) {
      notifyUnauthorized({
        status: 401,
        code: problem.code,
        detail: problem.detail,
        reason: problem.reason,
      });
    }
    throw new ApiProblem(problem);
  }
  void response.body?.cancel();
}

export async function requestVoid(path: string, init?: StudioRequestInit): Promise<void> {
  await sendRequest(path, init, false);
}

export async function request<T>(path: string, init?: StudioRequestInit): Promise<T> {
  const response = await sendRequest(path, init, false);
  try {
    const parsed: Promise<T> = response.json();
    return await parsed;
  } catch (error) {
    if (isAbortError(error) || init?.signal?.aborted) {
      throw createAbortError(init?.signal?.reason ?? error);
    }
    throw new ApiResponseParseError(safeJobPathFromLocation(response.headers.get("Location")));
  }
}
