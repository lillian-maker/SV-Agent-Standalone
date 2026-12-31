import type { DeliveryEnvelopeOutput } from "../../api/types";
import type { EmbedContextPointers } from "../../app/useEmbed";

export const EMBED_PROTOCOL = "sage-embed-v1" as const;

/**
 * Exact parameter names forbidden in embed URL query strings or hash fragments.
 * Generic words such as `key` are intentionally excluded to avoid false positives
 * on ordinary parameters (Q4 amendment #3).
 */
export const FORBIDDEN_CREDENTIAL_PARAMS: ReadonlySet<string> = new Set([
  "token",
  "access_token",
  "authorization",
  "bearer",
  "ticket",
  "id_token",
  "refresh_token",
  "secret",
  "jwt",
  "session_token",
  "api_key",
  "auth_token",
  "client_secret",
  "session_id",
  "csrf_token",
]);

export type EmbedLocale = "zh-CN" | "en-US";

export type ParsedHostEmbedMessage =
  | {
      type: "session";
      origin: string;
      ticket: string;
      contextPointers: EmbedContextPointers | null;
      projectId: string | null;
      locale: EmbedLocale | null;
    }
  | {
      type: "cancel";
      origin: string;
    };

export interface DeliverableHandbackPayload {
  protocol: typeof EMBED_PROTOCOL;
  type: "sage.embed.deliverable";
  deliverable: {
    artifact_id: string;
    source_project_id: string;
    case_id: string | null;
    stage_id: string;
    producer_role_label: string;
    schema_ver: string;
    version: number;
    supersedes_artifact_id: string | null;
    content_hash: string;
    evidence_refs: string[];
    known_unknowns: string[];
    acceptance_status: DeliveryEnvelopeOutput["acceptance_status"];
    context_pointers: EmbedContextPointers;
    created_at: string;
  };
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

function readOptionalTrimmedString(value: unknown): string | null {
  if (typeof value !== "string") return null;
  const trimmed = value.trim();
  return trimmed.length > 0 ? trimmed : null;
}

export function findForbiddenCredentialParam(search: string, hash: string): string | null {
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
    for (const rawKey of params.keys()) {
      const normalized = rawKey.trim().toLowerCase();
      if (FORBIDDEN_CREDENTIAL_PARAMS.has(normalized)) {
        return normalized;
      }
    }
  }
  return null;
}

export function sanitizeEmbedBrowserUrl(): void {
  if (typeof window === "undefined") return;
  if (window.location.search || window.location.hash) {
    window.history.replaceState(null, "", window.location.pathname);
  }
}

export function normalizeOrigin(raw: unknown): string | null {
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
  if (!isRecord(payload)) return [];
  const rawList = payload.allowed_frame_ancestors;
  if (!Array.isArray(rawList)) return [];
  const out = new Set<string>();
  for (const item of rawList) {
    const normalized = normalizeOrigin(item);
    if (normalized) out.add(normalized);
  }
  return [...out];
}

function tryOriginFromUrl(raw: string | undefined | null): string | null {
  if (!raw || typeof raw !== "string") return null;
  const trimmed = raw.trim();
  if (!trimmed) return null;
  try {
    const parsed = new URL(trimmed);
    if (parsed.protocol !== "https:" && parsed.protocol !== "http:") return null;
    return parsed.origin;
  } catch {
    return null;
  }
}

/**
 * Auxiliary check only (Q4 amendment #1): CSP `frame-ancestors` is layer 1 and
 * `postMessage` `event.origin` allowlist is layer 2. Empty `referrer` or
 * `ancestorOrigins` MUST NOT be treated as a block.
 */
export function isAuxiliaryHostOriginMismatched(
  allowedOrigins: readonly string[],
  ancestorOrigins: ArrayLike<string> | undefined | null,
  referrer: string | undefined | null,
  selfOrigin: string | undefined | null = typeof window !== "undefined"
    ? window.location.origin
    : null,
): boolean {
  const firstAncestor =
    ancestorOrigins && ancestorOrigins.length > 0 ? normalizeOrigin(ancestorOrigins[0]) : null;
  if (firstAncestor && !allowedOrigins.includes(firstAncestor)) {
    return true;
  }
  const refOrigin = tryOriginFromUrl(referrer);
  const normalizedSelf = normalizeOrigin(selfOrigin);
  if (refOrigin && refOrigin !== normalizedSelf && !allowedOrigins.includes(refOrigin)) {
    return true;
  }
  return false;
}

/**
 * Prefer targeting `ancestorOrigins[0]` when present and allowlisted;
 * otherwise fall back to iterating allowlisted exact origins (never `*`).
 */
export function resolveReadyTargetOrigins(
  allowedOrigins: readonly string[],
  ancestorOrigins: ArrayLike<string> | undefined | null,
): string[] {
  const firstAncestor =
    ancestorOrigins && ancestorOrigins.length > 0 ? normalizeOrigin(ancestorOrigins[0]) : null;
  if (firstAncestor && allowedOrigins.includes(firstAncestor)) {
    return [firstAncestor];
  }
  const out: string[] = [];
  for (const candidate of allowedOrigins) {
    const normalized = normalizeOrigin(candidate);
    if (normalized && !out.includes(normalized)) {
      out.push(normalized);
    }
  }
  return out;
}

export function normalizeContextPointers(raw: unknown): EmbedContextPointers | null {
  if (!isRecord(raw)) return null;
  return {
    tenant_id: readOptionalTrimmedString(raw.tenant_id),
    scope_id: readOptionalTrimmedString(raw.scope_id),
    matter_id: readOptionalTrimmedString(raw.matter_id),
    case_id: readOptionalTrimmedString(raw.case_id),
    metric_version: readOptionalTrimmedString(raw.metric_version),
  };
}

export function contextPointersMatch(
  expected: EmbedContextPointers | null,
  actual: Partial<EmbedContextPointers> | null | undefined,
): boolean {
  if (!expected) return true;
  if (!actual) return false;
  const keys: Array<keyof EmbedContextPointers> = [
    "tenant_id",
    "scope_id",
    "matter_id",
    "case_id",
    "metric_version",
  ];
  for (const field of keys) {
    const expVal = expected[field];
    const actVal = actual[field] ?? null;
    if (expVal !== null && actVal !== expVal) {
      return false;
    }
  }
  return true;
}

/**
 * User-visible business context summary parts. Intentionally omits internal `tenant_id` UUID.
 */
export function formatVisibleContextParts(pointers: EmbedContextPointers | null): string[] {
  if (!pointers) return [];
  const parts: string[] = [];
  if (pointers.matter_id) parts.push(pointers.matter_id);
  if (pointers.case_id) parts.push(pointers.case_id);
  if (pointers.scope_id) parts.push(pointers.scope_id);
  if (pointers.metric_version) parts.push(pointers.metric_version);
  return parts;
}

export function parseHostEmbedMessage(
  event: Pick<MessageEvent, "origin" | "data" | "source">,
  allowedOrigins: readonly string[],
  expectedSource: MessageEventSource | null = typeof window !== "undefined" ? window.parent : null,
): ParsedHostEmbedMessage | null {
  if (!expectedSource || event.source !== expectedSource) {
    return null;
  }
  if (!event.origin || !allowedOrigins.includes(event.origin)) {
    return null;
  }
  if (!isRecord(event.data)) {
    return null;
  }
  if (event.data.protocol !== EMBED_PROTOCOL) {
    return null;
  }

  const messageType = event.data.type;
  if (messageType === "sage.embed.cancel") {
    return { type: "cancel", origin: event.origin };
  }

  if (messageType === "sage.embed.session") {
    const ticket = readOptionalTrimmedString(event.data.ticket);
    if (!ticket || ticket.length < 16) {
      return null;
    }
    const rawLocale = event.data.locale;
    const locale: EmbedLocale | null =
      rawLocale === "zh-CN" || rawLocale === "en-US" ? rawLocale : null;
    return {
      type: "session",
      origin: event.origin,
      ticket,
      contextPointers: normalizeContextPointers(event.data.context_pointers),
      projectId: readOptionalTrimmedString(event.data.project_id),
      locale,
    };
  }

  return null;
}

export function notifyParentEmbedReady(targetOrigins: readonly string[]): void {
  if (typeof window === "undefined" || window.parent === window) return;
  const payload = {
    protocol: EMBED_PROTOCOL,
    type: "sage.embed.ready",
    entry: "embed-studio",
  };
  for (const rawOrigin of targetOrigins) {
    const origin = normalizeOrigin(rawOrigin);
    if (!origin) continue;
    try {
      window.parent.postMessage(payload, origin);
    } catch {
      // Ignore postMessage failure when candidate origin does not match actual parent.
    }
  }
}

/**
 * Build immutable deliverable handback message payload (Q4 amendment #2).
 * Deliberately excludes session-cookie URLs and any tokens or session identifiers.
 */
export function buildDeliverableHandbackPayload(
  envelope: DeliveryEnvelopeOutput,
): DeliverableHandbackPayload {
  return {
    protocol: EMBED_PROTOCOL,
    type: "sage.embed.deliverable",
    deliverable: {
      artifact_id: envelope.artifact_id,
      source_project_id: envelope.source_project_id,
      case_id: envelope.case_id,
      stage_id: envelope.stage_id,
      producer_role_label: envelope.producer_role_label,
      schema_ver: envelope.schema_ver,
      version: envelope.version,
      supersedes_artifact_id: envelope.supersedes_artifact_id,
      content_hash: envelope.content_hash,
      evidence_refs: [...envelope.evidence_refs],
      known_unknowns: [...envelope.known_unknowns],
      acceptance_status: envelope.acceptance_status,
      context_pointers: {
        tenant_id: envelope.context_pointers.tenant_id ?? null,
        scope_id: envelope.context_pointers.scope_id ?? null,
        matter_id: envelope.context_pointers.matter_id ?? null,
        case_id: envelope.context_pointers.case_id ?? null,
        metric_version: envelope.context_pointers.metric_version ?? null,
      },
      created_at: envelope.created_at,
    },
  };
}

export function postDeliverableToHost(
  targetOrigin: string,
  allowedOrigins: readonly string[],
  envelope: DeliveryEnvelopeOutput,
): boolean {
  if (typeof window === "undefined" || window.parent === window) return false;
  const normalizedTarget = normalizeOrigin(targetOrigin);
  if (!normalizedTarget || !allowedOrigins.includes(normalizedTarget)) {
    return false;
  }
  const payload = buildDeliverableHandbackPayload(envelope);
  window.parent.postMessage(payload, normalizedTarget);
  return true;
}
