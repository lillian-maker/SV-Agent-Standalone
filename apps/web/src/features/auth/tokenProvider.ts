import { PRODUCT_IDENTITY } from "../../config/productIdentity";
import {
  safeSessionGetItem,
  safeSessionRemoveItem,
  safeSessionSetItem,
} from "../operationRecovery";

export const BEARER_TOKEN_STORAGE_KEY = `${PRODUCT_IDENTITY.slug}.bearer-token`;
export const BILLING_ACCOUNT_STORAGE_KEY = `${PRODUCT_IDENTITY.slug}.billing-account-id`;
export const DEFAULT_DESKTOP_VERSION = "0.2.11";
export const DEFAULT_CONTRACT_EPOCH = "1.4";

export interface AuthSessionContext {
  accessToken: string | null;
  billingAccountId: string | null;
  desktopVersion?: string;
  contractEpoch?: string;
}

export interface AuthFailureEvent {
  status: 401 | 403 | 426;
  code: string;
  detail: string;
  reason?: string;
}

export interface AuthTokenProvider {
  mode: "standalone" | "sage_shell";
  getSession(): AuthSessionContext;
  onAuthFailure?(event: AuthFailureEvent): void;
}

const standaloneProvider: AuthTokenProvider = {
  mode: "standalone",
  getSession(): AuthSessionContext {
    // Never read tokens from URL search/hash parameters.
    const token = safeSessionGetItem(BEARER_TOKEN_STORAGE_KEY)?.trim() ?? "";
    const billingAccountId = safeSessionGetItem(BILLING_ACCOUNT_STORAGE_KEY)?.trim() ?? "";
    return {
      accessToken: token || null,
      billingAccountId: billingAccountId || null,
      desktopVersion: DEFAULT_DESKTOP_VERSION,
      contractEpoch: DEFAULT_CONTRACT_EPOCH,
    };
  },
};

let activeProvider: AuthTokenProvider = standaloneProvider;

export function registerAuthTokenProvider(provider: AuthTokenProvider): void {
  activeProvider = provider;
}

export function resetAuthTokenProvider(): void {
  activeProvider = standaloneProvider;
}

export function getAuthTokenProvider(): AuthTokenProvider {
  return activeProvider;
}

export function setStandaloneBearerToken(token: string): void {
  const trimmed = token.trim();
  if (trimmed) {
    safeSessionSetItem(BEARER_TOKEN_STORAGE_KEY, trimmed);
  } else {
    safeSessionRemoveItem(BEARER_TOKEN_STORAGE_KEY);
  }
}

export function clearStandaloneBearerToken(): void {
  safeSessionRemoveItem(BEARER_TOKEN_STORAGE_KEY);
}

export function setStandaloneBillingAccountId(accountId: string): void {
  const trimmed = accountId.trim();
  if (trimmed) {
    safeSessionSetItem(BILLING_ACCOUNT_STORAGE_KEY, trimmed);
  } else {
    safeSessionRemoveItem(BILLING_ACCOUNT_STORAGE_KEY);
  }
}

export function clearStandaloneBillingAccountId(): void {
  safeSessionRemoveItem(BILLING_ACCOUNT_STORAGE_KEY);
}
