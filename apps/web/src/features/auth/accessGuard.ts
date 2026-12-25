import {
  safeSessionGetItem,
  safeSessionRemoveItem,
  safeSessionSetItem,
} from "../operationRecovery";

const ACCESS_TOKEN_STORAGE_KEY = "sv-agent.access-token";

export interface UnauthorizedEvent {
  code: string;
  detail: string;
}

type UnauthorizedListener = (event: UnauthorizedEvent | null) => void;

const listeners = new Set<UnauthorizedListener>();
let currentUnauthorized: UnauthorizedEvent | null = null;

export function getAccessToken(): string {
  return safeSessionGetItem(ACCESS_TOKEN_STORAGE_KEY) ?? "";
}

export function setAccessToken(token: string): void {
  const trimmed = token.trim();
  if (trimmed) {
    safeSessionSetItem(ACCESS_TOKEN_STORAGE_KEY, trimmed);
  } else {
    safeSessionRemoveItem(ACCESS_TOKEN_STORAGE_KEY);
  }
}

export function clearAccessToken(): void {
  safeSessionRemoveItem(ACCESS_TOKEN_STORAGE_KEY);
}

export function getUnauthorizedState(): UnauthorizedEvent | null {
  return currentUnauthorized;
}

export function notifyUnauthorized(event: UnauthorizedEvent): void {
  currentUnauthorized = event;
  listeners.forEach((listener) => listener(currentUnauthorized));
}

export function clearUnauthorized(): void {
  if (currentUnauthorized === null) return;
  currentUnauthorized = null;
  listeners.forEach((listener) => listener(null));
}

export function subscribeUnauthorized(listener: UnauthorizedListener): () => void {
  listeners.add(listener);
  return () => {
    listeners.delete(listener);
  };
}
