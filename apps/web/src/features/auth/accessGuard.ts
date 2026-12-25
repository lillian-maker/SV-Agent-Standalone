import {
  clearStandaloneBearerToken,
  clearStandaloneBillingAccountId,
  DEFAULT_CONTRACT_EPOCH,
  DEFAULT_DESKTOP_VERSION,
  getAuthTokenProvider,
  setStandaloneBearerToken,
  setStandaloneBillingAccountId,
  type AuthFailureEvent,
  type AuthSessionContext,
} from "./tokenProvider";

export type UnauthorizedEvent = AuthFailureEvent;

type AuthFailureListener = (event: AuthFailureEvent | null) => void;

const listeners = new Set<AuthFailureListener>();
let currentFailure: AuthFailureEvent | null = null;

export function getAuthSession(): AuthSessionContext {
  return getAuthTokenProvider().getSession();
}

export function getAccessToken(): string {
  return getAuthSession().accessToken ?? "";
}

export function setAccessToken(token: string): void {
  setStandaloneBearerToken(token);
}

export function clearAccessToken(): void {
  clearStandaloneBearerToken();
}

export function getBillingAccountId(): string {
  return getAuthSession().billingAccountId ?? "";
}

export function setBillingAccountId(accountId: string): void {
  setStandaloneBillingAccountId(accountId);
}

export function clearBillingAccountId(): void {
  clearStandaloneBillingAccountId();
}

export function getAuthHeaders(): Record<string, string> {
  const session = getAuthSession();
  const headers: Record<string, string> = {
    "X-Sage-Desktop-Version": session.desktopVersion ?? DEFAULT_DESKTOP_VERSION,
    "X-Sage-Contract-Epoch": session.contractEpoch ?? DEFAULT_CONTRACT_EPOCH,
  };
  if (session.accessToken) {
    headers.Authorization = `Bearer ${session.accessToken}`;
  }
  if (session.billingAccountId) {
    headers["X-Billing-Account"] = session.billingAccountId;
  }
  return headers;
}

export function getUnauthorizedState(): AuthFailureEvent | null {
  return currentFailure;
}

export function notifyAuthFailure(event: AuthFailureEvent): void {
  if (event.status === 401 && event.code === "desktop-token-revoked") {
    clearStandaloneBearerToken();
  }
  getAuthTokenProvider().onAuthFailure?.(event);
  currentFailure = event;
  listeners.forEach((listener) => listener(currentFailure));
}

export function notifyUnauthorized(event: Omit<AuthFailureEvent, "status"> & { status?: 401 | 403 | 426 }): void {
  notifyAuthFailure({
    status: event.status ?? 401,
    code: event.code,
    detail: event.detail,
    reason: event.reason,
  });
}

export function clearUnauthorized(): void {
  if (currentFailure === null) return;
  currentFailure = null;
  listeners.forEach((listener) => listener(null));
}

export function subscribeUnauthorized(listener: AuthFailureListener): () => void {
  listeners.add(listener);
  return () => {
    listeners.delete(listener);
  };
}
