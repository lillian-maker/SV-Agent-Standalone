import { apiUrl, clearCsrfToken, ensureCsrfToken, request } from "./http";
import type { RequestOptions, ResourceTicketOutput, StudioSession } from "./types";

export function validateReturnTo(raw: string | null | undefined, fallback = "/create"): string {
  if (!raw || !raw.startsWith("/") || raw.startsWith("//")) {
    return fallback;
  }
  if (raw.includes("\\") || raw.includes("://")) {
    return fallback;
  }
  return raw;
}

export function buildLoginUrl(returnTo: string): string {
  const safe = validateReturnTo(returnTo);
  return apiUrl(`/api/v1/auth/login?return_to=${encodeURIComponent(safe)}`);
}

export function getSession(options?: RequestOptions & { skipAuthRedirect?: boolean }) {
  return request<StudioSession>("/api/v1/auth/session", {
    method: "GET",
    signal: options?.signal,
    skipAuthRedirect: options?.skipAuthRedirect,
  });
}

export function getCsrfToken(options?: RequestOptions & { forceRefresh?: boolean }) {
  return ensureCsrfToken({
    forceRefresh: options?.forceRefresh,
    signal: options?.signal,
  });
}

export async function switchTenant(tenantId: string, options?: RequestOptions) {
  const session = await request<StudioSession>("/api/v1/auth/tenants/switch", {
    method: "POST",
    body: JSON.stringify({ tenant_id: tenantId }),
    signal: options?.signal,
  });
  // Session cookie rotates after tenant switch; drop cached CSRF token so next write fetches a fresh one.
  clearCsrfToken();
  return session;
}

export async function logout(allDevices = false, options?: RequestOptions) {
  const result = await request<{ logged_out: boolean; redirect_url?: string | null }>(
    "/api/v1/auth/logout",
    {
      method: "POST",
      body: JSON.stringify({ all_devices: allDevices }),
      signal: options?.signal,
    },
  );
  clearCsrfToken();
  return result;
}

export function issueResourceTicket(resourcePath: string, options?: RequestOptions) {
  return request<ResourceTicketOutput>("/api/v1/auth/resource-tickets", {
    method: "POST",
    body: JSON.stringify({ resource_path: resourcePath }),
    signal: options?.signal,
  });
}

export const authApi = {
  buildLoginUrl,
  getCsrfToken,
  getSession,
  issueResourceTicket,
  logout,
  switchTenant,
  validateReturnTo,
};
