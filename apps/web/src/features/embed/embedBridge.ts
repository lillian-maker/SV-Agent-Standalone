import {
  DEFAULT_CONTRACT_EPOCH,
  DEFAULT_DESKTOP_VERSION,
  registerAuthTokenProvider,
  resetAuthTokenProvider,
  type AuthFailureEvent,
  type AuthSessionContext,
} from "../auth/tokenProvider";
import type { EmbedSubworkbench } from "../../api/embed";
import { applyTheme, type ThemeMode } from "../theme/theme";

export const EMBED_PROTOCOL = "sage-embed-v1" as const;

export const ALLOWED_EMBED_SUBWORKBENCHES: readonly EmbedSubworkbench[] = [
  "review",
  "timeline-diff",
  "media-upload",
  "assets",
] as const;

const MATTER_REF_PATTERN = /^mr_[A-Za-z0-9_-]{16,128}$/;

const FORBIDDEN_CREDENTIAL_PARAMS: ReadonlySet<string> = new Set([
  "token",
  "access_token",
  "authorization",
  "bearer",
  "ticket",
  "id_token",
  "refresh_token",
  "key",
  "secret",
  "jwt",
  "session_token",
  "api_key",
]);

export function isAllowedEmbedSubworkbench(
  value: string | undefined | null,
): value is EmbedSubworkbench {
  return (
    value === "review" ||
    value === "timeline-diff" ||
    value === "media-upload" ||
    value === "assets"
  );
}

export function isValidMatterRef(value: string | null | undefined): value is string {
  return typeof value === "string" && MATTER_REF_PATTERN.test(value);
}

export function findForbiddenCredentialParam(
  search: string,
  hash: string,
): string | null {
  const candidates: URLSearchParams[] = [];
  if (search) {
    candidates.push(new URLSearchParams(search.startsWith("?") ? search.slice(1) : search));
  }
  if (hash) {
    const rawHash = hash.startsWith("#") ? hash.slice(1) : hash;
    const queryIdx = rawHash.indexOf("?");
    const hashParams = queryIdx >= 0 ? rawHash.slice(queryIdx + 1) : rawHash;
    candidates.push(new URLSearchParams(hashParams));
  }
  for (const params of candidates) {
    for (const key of params.keys()) {
      const normalized = key.trim().toLowerCase();
      if (FORBIDDEN_CREDENTIAL_PARAMS.has(normalized)) {
        return normalized;
      }
    }
  }
  return null;
}

function normalizeOrigin(raw: unknown): string | null {
  if (typeof raw !== "string") return null;
  const trimmed = raw.trim();
  if (!trimmed || trimmed === "*" || trimmed.includes("*")) return null;
  try {
    const parsed = new URL(trimmed);
    if (parsed.protocol !== "https:" && parsed.protocol !== "http:") return null;
    if (parsed.pathname !== "/" || parsed.search || parsed.hash) return null;
    return parsed.origin;
  } catch {
    return null;
  }
}

export function parseAllowedFrameAncestors(payload: unknown): string[] {
  if (!payload || typeof payload !== "object") return [];
  const rawList = (payload as { allowed_frame_ancestors?: unknown }).allowed_frame_ancestors;
  if (!Array.isArray(rawList)) return [];
  const out = new Set<string>();
  for (const item of rawList) {
    const normalized = normalizeOrigin(item);
    if (normalized) out.add(normalized);
  }
  return [...out];
}

export async function fetchAllowedFrameAncestors(
  signal?: AbortSignal,
): Promise<string[]> {
  try {
    const response = await fetch("/embed-config.json", {
      cache: "no-store",
      credentials: "same-origin",
      signal,
    });
    if (!response.ok) return [];
    const payload: unknown = await response.json();
    return parseAllowedFrameAncestors(payload);
  } catch {
    return [];
  }
}

export interface EmbedSessionPayload {
  accessToken: string;
  billingAccountId: string | null;
  desktopVersion?: string;
  contractEpoch?: string;
  theme?: ThemeMode;
}

export interface EmbedHostMessageHandlers {
  allowedOrigins: readonly string[];
  onSession: (session: EmbedSessionPayload, origin: string) => void;
  onTheme?: (theme: ThemeMode, origin: string) => void;
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

function isThemeMode(value: unknown): value is ThemeMode {
  return value === "light" || value === "dark";
}

export function handleEmbedMessageEvent(
  event: Pick<MessageEvent, "origin" | "data">,
  handlers: EmbedHostMessageHandlers,
): boolean {
  if (!handlers.allowedOrigins.includes(event.origin)) {
    return false;
  }
  if (!isRecord(event.data)) return false;
  if (event.data.protocol !== EMBED_PROTOCOL) return false;

  const messageType = event.data.type;
  if (messageType === "sage.embed.theme") {
    if (!isThemeMode(event.data.theme)) return false;
    applyTheme(event.data.theme, { persist: false });
    handlers.onTheme?.(event.data.theme, event.origin);
    return true;
  }

  if (messageType === "sage.embed.session") {
    const rawToken = event.data.access_token ?? event.data.accessToken;
    if (typeof rawToken !== "string" || rawToken.trim().length === 0) {
      return false;
    }
    const rawBilling =
      event.data.billing_account_id ?? event.data.billingAccountId;
    const billingAccountId =
      typeof rawBilling === "string" && rawBilling.trim().length > 0
        ? rawBilling.trim()
        : null;
    const desktopVersion =
      typeof event.data.desktop_version === "string" && event.data.desktop_version.trim()
        ? event.data.desktop_version.trim()
        : DEFAULT_DESKTOP_VERSION;
    const contractEpoch =
      typeof event.data.contract_epoch === "string" && event.data.contract_epoch.trim()
        ? event.data.contract_epoch.trim()
        : DEFAULT_CONTRACT_EPOCH;
    const theme = isThemeMode(event.data.theme) ? event.data.theme : undefined;
    if (theme) {
      applyTheme(theme, { persist: false });
    }
    handlers.onSession(
      {
        accessToken: rawToken.trim(),
        billingAccountId,
        desktopVersion,
        contractEpoch,
        theme,
      },
      event.origin,
    );
    return true;
  }

  return false;
}

export interface InMemoryEmbedAuthHandle {
  updateSession: (session: EmbedSessionPayload) => void;
  clear: () => void;
  dispose: () => void;
}

export function installInMemoryEmbedAuthProvider(
  initial: EmbedSessionPayload,
  onAuthFailure?: (event: AuthFailureEvent) => void,
): InMemoryEmbedAuthHandle {
  // Closure-only memory: never touches sessionStorage, localStorage, or cookies.
  let current: AuthSessionContext = {
    accessToken: initial.accessToken,
    billingAccountId: initial.billingAccountId,
    desktopVersion: initial.desktopVersion ?? DEFAULT_DESKTOP_VERSION,
    contractEpoch: initial.contractEpoch ?? DEFAULT_CONTRACT_EPOCH,
  };

  registerAuthTokenProvider({
    mode: "sage_shell",
    getSession: () => current,
    onAuthFailure,
  });

  return {
    updateSession: (next) => {
      current = {
        accessToken: next.accessToken,
        billingAccountId: next.billingAccountId,
        desktopVersion: next.desktopVersion ?? DEFAULT_DESKTOP_VERSION,
        contractEpoch: next.contractEpoch ?? DEFAULT_CONTRACT_EPOCH,
      };
    },
    clear: () => {
      current = {
        accessToken: null,
        billingAccountId: null,
        desktopVersion: DEFAULT_DESKTOP_VERSION,
        contractEpoch: DEFAULT_CONTRACT_EPOCH,
      };
    },
    dispose: () => {
      current = {
        accessToken: null,
        billingAccountId: null,
        desktopVersion: DEFAULT_DESKTOP_VERSION,
        contractEpoch: DEFAULT_CONTRACT_EPOCH,
      };
      resetAuthTokenProvider();
    },
  };
}

export function notifyParentEmbedReady(
  targetOrigins: readonly string[],
  subworkbench: EmbedSubworkbench,
  matterRef: string,
): void {
  if (typeof window === "undefined" || window.parent === window) return;
  const payload = {
    protocol: EMBED_PROTOCOL,
    type: "sage.embed.ready",
    subworkbench,
    matter_ref: matterRef,
  };
  for (const origin of targetOrigins) {
    if (!origin || origin === "*") continue;
    try {
      window.parent.postMessage(payload, origin);
    } catch {
      // Ignore postMessage failures when host origin does not match.
    }
  }
}
