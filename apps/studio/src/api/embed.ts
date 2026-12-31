import { apiUrl, clearCsrfToken, encodePathSegment, ensureCsrfToken, request } from "./http";
import type {
  DeliveryEnvelopeOutput,
  RequestOptions,
  StudioProductListOutput,
  StudioProjectCreateInput,
  StudioProjectDetailOutput,
  StudioSession,
} from "./types";

export interface EmbedConfigPayload {
  allowed_frame_ancestors?: unknown;
}

export async function fetchEmbedConfig(signal?: AbortSignal): Promise<EmbedConfigPayload | null> {
  try {
    const response = await fetch(apiUrl("/embed-config.json"), {
      method: "GET",
      cache: "no-store",
      credentials: "same-origin",
      headers: { Accept: "application/json" },
      signal,
    });
    if (!response.ok) {
      return null;
    }
    return (await response.json()) as EmbedConfigPayload;
  } catch {
    return null;
  }
}

export function exchangeLaunchTicket(ticket: string, options?: RequestOptions) {
  return request<StudioSession>("/api/v1/auth/exchange", {
    method: "POST",
    body: JSON.stringify({ ticket }),
    skipCsrf: true,
    skipAuthRedirect: true,
    signal: options?.signal,
  });
}

export function getEmbedCsrfToken(signal?: AbortSignal) {
  return ensureCsrfToken({ forceRefresh: true, signal });
}

export function listEmbedProducts(options?: RequestOptions) {
  return request<StudioProductListOutput>("/api/v1/studio/products?limit=20", {
    method: "GET",
    skipAuthRedirect: true,
    signal: options?.signal,
  });
}

export function getEmbedStudioProject(projectId: string, options?: RequestOptions) {
  return request<StudioProjectDetailOutput>(
    `/api/v1/studio/video-projects/${encodePathSegment(projectId)}`,
    {
      method: "GET",
      skipAuthRedirect: true,
      signal: options?.signal,
    },
  );
}

export function createEmbedStudioProject(
  input: StudioProjectCreateInput,
  options?: RequestOptions,
) {
  return request<StudioProjectDetailOutput>("/api/v1/studio/video-projects", {
    method: "POST",
    headers: options?.idempotencyKey ? { "Idempotency-Key": options.idempotencyKey } : undefined,
    body: JSON.stringify(input),
    skipAuthRedirect: true,
    signal: options?.signal,
  });
}

export function getEmbedDeliveryEnvelope(projectId: string, options?: RequestOptions) {
  return request<DeliveryEnvelopeOutput>(
    `/api/v1/video-projects/${encodePathSegment(projectId)}/delivery-envelope`,
    {
      method: "GET",
      skipAuthRedirect: true,
      signal: options?.signal,
    },
  );
}

export async function logoutEmbedSession(options?: RequestOptions) {
  try {
    await request<{ logged_out: boolean; redirect_url?: string | null }>("/api/v1/auth/logout", {
      method: "POST",
      body: JSON.stringify({ all_devices: false }),
      skipAuthRedirect: true,
      signal: options?.signal,
    });
  } finally {
    clearCsrfToken();
  }
}

export const embedApi = {
  createEmbedStudioProject,
  exchangeLaunchTicket,
  fetchEmbedConfig,
  getEmbedCsrfToken,
  getEmbedDeliveryEnvelope,
  getEmbedStudioProject,
  listEmbedProducts,
  logoutEmbedSession,
};
