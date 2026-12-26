import {
  clearUnauthorized,
  getAuthHeaders,
  notifyAuthFailure,
} from "../features/auth/accessGuard";
import type { ProblemDetails } from "./types";

const API_BASE = import.meta.env.VITE_API_BASE_URL ?? "";
export const DESKTOP_API_PREFIX = "/api/desktop/v1";

export function encodePathSegment(segment: string): string {
  return encodeURIComponent(segment);
}

export function apiUrl(path: string, base: string = API_BASE): string {
  const normalizedBase = base.trim().replace(/\/+$/, "");
  if (!normalizedBase) return path;
  if (normalizedBase.endsWith("/api") && path.startsWith("/api/")) {
    return `${normalizedBase}${path.slice(4)}`;
  }
  return `${normalizedBase}${path}`;
}

/**
 * Rewrite internal `/api/v1/*` paths to the DEC-M2-15 public Bearer ingress
 * prefix `/api/desktop/v1/*`. Direct-load media/export URLs must continue
 * using `apiUrl()` so they remain on `/api/v1/*`.
 */
export function desktopApiUrl(path: string, base: string = API_BASE): string {
  let rewritten = path;
  if (path === "/api/v1") {
    rewritten = DESKTOP_API_PREFIX;
  } else if (path.startsWith("/api/v1/")) {
    rewritten = `${DESKTOP_API_PREFIX}${path.slice("/api/v1".length)}`;
  }
  return apiUrl(rewritten, base);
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
  }
}

export class ApiTransportError extends Error {
  constructor() {
    super("请求状态未知，请恢复原请求。");
  }
}

export class ApiResponseParseError extends Error {
  constructor(public readonly jobPath: string | null) {
    super(jobPath ? "任务已受理，正在恢复任务。" : "请求状态未知，请恢复原请求。");
  }
}

function safeJobPathFromLocation(location: string | null): string | null {
  if (!location) return null;
  try {
    const resolved = new URL(location, globalThis.location?.origin ?? "http://localhost");
    if (resolved.origin !== (globalThis.location?.origin ?? resolved.origin) || resolved.search || resolved.hash) return null;
    const match = resolved.pathname.match(/^(?:\/console)?\/api\/(?:desktop\/)?v1\/jobs\/([A-Za-z0-9-]+)$/);
    return match ? `/jobs/${match[1]}` : null;
  } catch {
    return null;
  }
}

// Single credential injection point (Desktop Bearer v1.2 + X-Billing-Account + version headers).
function accessAuthHeaders(): Record<string, string> {
  return getAuthHeaders();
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

function parseErrorPayload(
  raw: unknown,
  fallback: ProblemDetails,
  response: Response,
): ProblemDetails {
  const reasonHeader = response.headers.get("X-Sage-Auth-Reason") ?? undefined;
  const headerRequestId = response.headers.get("X-Request-Id") ?? fallback.request_id;
  if (!isRecord(raw)) {
    return { ...fallback, reason: reasonHeader };
  }

  // Soul RefusedEnvelope: { state: "refused", code: "..." }
  if (raw.state === "refused" && typeof raw.code === "string") {
    return {
      ...fallback,
      code: raw.code,
      request_id: headerRequestId,
      reason: reasonHeader,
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
  };
}

async function sendRequest(path: string, init?: RequestInit): Promise<Response> {
  let response: Response;
  try {
    const isFormData = init?.body instanceof FormData;
    response = await fetch(desktopApiUrl(path), {
      credentials: "same-origin",
      ...init,
      headers: {
        ...(isFormData ? {} : { "Content-Type": "application/json" }),
        ...accessAuthHeaders(),
        ...init?.headers,
      },
    });
  } catch (error) {
    if (isAbortError(error) || init?.signal?.aborted) {
      throw createAbortError(init?.signal?.reason ?? error);
    }
    throw new ApiTransportError();
  }

  if (!response.ok) {
    const fallback: ProblemDetails = {
      type: "about:blank",
      title: "请求失败",
      status: response.status,
      detail: `请求失败（${response.status}）`,
      code: "HTTP_ERROR",
      request_id: "unknown",
    };
    let problem: ProblemDetails = fallback;
    try {
      const raw: unknown = await response.json();
      problem = parseErrorPayload(raw, fallback, response);
    } catch (error) {
      if (isAbortError(error) || init?.signal?.aborted) {
        throw createAbortError(init?.signal?.reason ?? error);
      }
      // Keep a stable fallback when a proxy returns non-JSON.
    }
    if (response.status === 401 || response.status === 403 || response.status === 426) {
      notifyAuthFailure({
        status: response.status,
        code: problem.code,
        detail: problem.detail,
        reason: problem.reason,
      });
    }
    throw new ApiProblem(problem);
  }

  clearUnauthorized();
  return response;
}

export async function requestVoid(path: string, init?: RequestInit): Promise<void> {
  await sendRequest(path, init);
}

export async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const response = await sendRequest(path, init);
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
