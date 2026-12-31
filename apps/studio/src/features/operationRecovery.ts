import {
  ApiProblem,
  ApiResponseParseError,
  ApiTransportError,
  isAbortError,
} from "../api/http";
import { PRODUCT_IDENTITY } from "../config/productIdentity";

export type RecoverableOperationKind = "product_import" | "script_generation";

type OperationState = "submitting" | "unknown" | "recovering" | "accepted";

export interface RecoverySessionScope {
  tenant_id: string;
  user_id: string;
}

export interface OperationRecord {
  schema_version: 1;
  tenant_id: string;
  user_id: string;
  idempotency_key: string;
  kind: RecoverableOperationKind;
  request: {
    route: string;
    body: unknown;
  };
  request_digest: string;
  job_path: string | null;
  state: OperationState;
  last_known_job_state: string | null;
  last_read_at: string | null;
  created_at: string;
  updated_at: string;
}

export const STUDIO_RECOVERY_KEY_PREFIX = "sv-studio.";
const LEGACY_RECOVERY_KEY_PREFIX = `${PRODUCT_IDENTITY.slug}.studio.`;
const STORAGE_KEY = `${STUDIO_RECOVERY_KEY_PREFIX}operation-recovery.v1`;
const MAX_RECORDS = 20;
const STORAGE_PROBE_KEY = "__sv_studio_storage_probe__";

let storageDegraded = false;
let activeRecoveryScope: RecoverySessionScope | null = null;
const storageListeners = new Set<() => void>();
const memoryStorageFallback = new Map<string, string>();

function isValidScope(scope: RecoverySessionScope | null | undefined): scope is RecoverySessionScope {
  return Boolean(
    scope &&
      typeof scope.tenant_id === "string" &&
      scope.tenant_id.length > 0 &&
      typeof scope.user_id === "string" &&
      scope.user_id.length > 0,
  );
}

function resolveScope(scope?: RecoverySessionScope | null): RecoverySessionScope | null {
  const candidate = scope !== undefined ? scope : activeRecoveryScope;
  return isValidScope(candidate) ? candidate : null;
}

export function setActiveRecoveryScope(scope: RecoverySessionScope | null): void {
  const next = isValidScope(scope)
    ? { tenant_id: scope.tenant_id, user_id: scope.user_id }
    : null;
  if (activeRecoveryScope === null && next === null) return;
  if (
    activeRecoveryScope !== null &&
    next !== null &&
    activeRecoveryScope.tenant_id === next.tenant_id &&
    activeRecoveryScope.user_id === next.user_id
  ) {
    return;
  }
  activeRecoveryScope = next;
}

export function getActiveRecoveryScope(): RecoverySessionScope | null {
  return activeRecoveryScope;
}

export function matchesRecoveryScope(
  record: { tenant_id?: unknown; user_id?: unknown } | null | undefined,
  scope?: RecoverySessionScope | null,
): boolean {
  const effective = resolveScope(scope);
  if (!effective || !record) return false;
  return record.tenant_id === effective.tenant_id && record.user_id === effective.user_id;
}

function markStorageDegraded() {
  if (storageDegraded) return;
  storageDegraded = true;
  queueMicrotask(() => {
    if (!storageDegraded) return;
    for (const listener of storageListeners) listener();
  });
}

export function isStorageDegraded(): boolean {
  return storageDegraded;
}

export function subscribeStorageDegraded(listener: () => void): () => void {
  storageListeners.add(listener);
  return () => {
    storageListeners.delete(listener);
  };
}

export function resetStorageDegradedForTests(): void {
  storageDegraded = false;
  activeRecoveryScope = null;
  storageListeners.clear();
  memoryStorageFallback.clear();
}

export function generateClientId(): string {
  try {
    if (typeof globalThis.crypto?.randomUUID === "function") {
      return globalThis.crypto.randomUUID();
    }
  } catch {
    // Non-secure context or restricted runtime: fall back to byte generation.
  }
  const bytes = new Uint8Array(16);
  if (typeof globalThis.crypto?.getRandomValues === "function") {
    globalThis.crypto.getRandomValues(bytes);
  } else {
    for (let index = 0; index < bytes.length; index += 1) {
      bytes[index] = Math.floor(Math.random() * 256);
    }
  }
  bytes[6] = (bytes[6] & 0x0f) | 0x40;
  bytes[8] = (bytes[8] & 0x3f) | 0x80;
  const hex = Array.from(bytes, (byte) => byte.toString(16).padStart(2, "0")).join("");
  return `${hex.slice(0, 8)}-${hex.slice(8, 12)}-${hex.slice(12, 16)}-${hex.slice(16, 20)}-${hex.slice(20)}`;
}

export function getSafeSessionStorage(): Storage | null {
  try {
    const store = globalThis.sessionStorage;
    if (!store) {
      markStorageDegraded();
      return null;
    }
    store.getItem(STORAGE_PROBE_KEY);
    return store;
  } catch {
    markStorageDegraded();
    return null;
  }
}

export function safeSessionGetItem(key: string): string | null {
  const store = getSafeSessionStorage();
  if (!store) return memoryStorageFallback.get(key) ?? null;
  try {
    return store.getItem(key);
  } catch {
    markStorageDegraded();
    return memoryStorageFallback.get(key) ?? null;
  }
}

export function safeSessionSetItem(key: string, value: string): boolean {
  memoryStorageFallback.set(key, value);
  const store = getSafeSessionStorage();
  if (!store) return false;
  try {
    store.setItem(key, value);
    return true;
  } catch {
    markStorageDegraded();
    return false;
  }
}

export function safeSessionRemoveItem(key: string): boolean {
  memoryStorageFallback.delete(key);
  const store = getSafeSessionStorage();
  if (!store) return false;
  try {
    store.removeItem(key);
    return true;
  } catch {
    markStorageDegraded();
    return false;
  }
}

function isStudioRecoveryKey(key: string): boolean {
  return key.startsWith(STUDIO_RECOVERY_KEY_PREFIX) || key.startsWith(LEGACY_RECOVERY_KEY_PREFIX);
}

/**
 * Remove all `sv-studio.*` (and legacy `<slug>.studio.*`) recovery keys from sessionStorage
 * and the in-memory fallback. Called automatically during logout.
 */
export function clearStudioRecoveryStorage(): void {
  for (const key of [...memoryStorageFallback.keys()]) {
    if (isStudioRecoveryKey(key)) {
      memoryStorageFallback.delete(key);
    }
  }
  const store = getSafeSessionStorage();
  if (!store) return;
  try {
    const keysToRemove: string[] = [];
    for (let i = 0; i < store.length; i += 1) {
      const key = store.key(i);
      if (key && isStudioRecoveryKey(key)) {
        keysToRemove.push(key);
      }
    }
    for (const key of keysToRemove) {
      store.removeItem(key);
    }
  } catch {
    markStorageDegraded();
  }
}

/**
 * Shared session-scoped writer for recovery modules (e.g. F2a `intentRecovery`).
 * Attaches `tenant_id` and `user_id` and fails closed when unauthenticated.
 */
export function writeScopedRecoveryRecord<T extends Record<string, unknown>>(
  key: string,
  payload: T,
  scope?: RecoverySessionScope | null,
): boolean {
  const effective = resolveScope(scope);
  if (!effective) return false;
  const scoped: T & RecoverySessionScope = {
    ...payload,
    tenant_id: effective.tenant_id,
    user_id: effective.user_id,
  };
  return safeSessionSetItem(key, JSON.stringify(scoped));
}

/**
 * Shared session-scoped reader for recovery modules (e.g. F2a `intentRecovery`).
 * Discards and removes any record whose `tenant_id`/`user_id` does not match the current session.
 */
export function readScopedRecoveryRecord<T extends Record<string, unknown>>(
  key: string,
  scope?: RecoverySessionScope | null,
): (T & RecoverySessionScope) | null {
  const effective = resolveScope(scope);
  // While session is loading or unauthenticated, fail closed without deleting persisted records.
  if (!effective) return null;
  const raw = safeSessionGetItem(key);
  if (!raw) return null;
  try {
    const parsed = JSON.parse(raw) as unknown;
    if (!parsed || typeof parsed !== "object" || Array.isArray(parsed)) {
      safeSessionRemoveItem(key);
      return null;
    }
    const record = parsed as Record<string, unknown>;
    if (!matchesRecoveryScope(record, effective)) {
      safeSessionRemoveItem(key);
      return null;
    }
    return record as T & RecoverySessionScope;
  } catch {
    safeSessionRemoveItem(key);
    return null;
  }
}

function stableJson(value: unknown): string {
  if (Array.isArray(value)) return `[${value.map(stableJson).join(",")}]`;
  if (value && typeof value === "object") {
    const record = value as Record<string, unknown>;
    return `{${Object.keys(record).sort().map((key) => `${JSON.stringify(key)}:${stableJson(record[key])}`).join(",")}}`;
  }
  return JSON.stringify(value);
}

function fingerprint(value: unknown): string {
  let hash = 0x811c9dc5;
  for (const char of stableJson(value)) {
    hash ^= char.charCodeAt(0);
    hash = Math.imul(hash, 0x01000193);
  }
  return (hash >>> 0).toString(16).padStart(8, "0");
}

function readRecords(scope?: RecoverySessionScope | null): OperationRecord[] {
  const effective = resolveScope(scope);
  // While session is loading or unauthenticated, fail closed without deleting persisted records.
  if (!effective) return [];
  const value = safeSessionGetItem(STORAGE_KEY);
  if (!value) return [];
  try {
    const parsed = JSON.parse(value) as unknown;
    if (!Array.isArray(parsed)) {
      safeSessionRemoveItem(STORAGE_KEY);
      return [];
    }
    const matched = parsed.filter(
      (item): item is OperationRecord => isOperationRecord(item) && matchesRecoveryScope(item, effective),
    );
    if (matched.length !== parsed.length) {
      if (matched.length === 0) {
        safeSessionRemoveItem(STORAGE_KEY);
      } else {
        writeRecords(matched);
      }
    }
    return matched;
  } catch {
    safeSessionRemoveItem(STORAGE_KEY);
    return [];
  }
}

function isOperationRecord(value: unknown): value is OperationRecord {
  if (!value || typeof value !== "object") return false;
  const record = value as Partial<OperationRecord>;
  return record.schema_version === 1
    && typeof record.tenant_id === "string"
    && record.tenant_id.length > 0
    && typeof record.user_id === "string"
    && record.user_id.length > 0
    && typeof record.idempotency_key === "string"
    && (record.kind === "product_import" || record.kind === "script_generation")
    && typeof record.request?.route === "string"
    && typeof record.request_digest === "string"
    && (record.state === "submitting" || record.state === "unknown" || record.state === "recovering" || record.state === "accepted");
}

function evictOverflow(records: OperationRecord[]): OperationRecord[] {
  const overflow = records.length - MAX_RECORDS;
  if (overflow <= 0) return records;
  let remaining = overflow;
  const kept = records.filter((record) => {
    if (remaining > 0 && record.state === "accepted") {
      remaining -= 1;
      return false;
    }
    return true;
  });
  if (remaining > 0) kept.splice(0, remaining);
  return kept;
}

function writeRecords(records: OperationRecord[]) {
  safeSessionSetItem(STORAGE_KEY, JSON.stringify(evictOverflow(records)));
}

function updateRecord(
  idempotencyKey: string,
  change: (record: OperationRecord) => OperationRecord,
  scope?: RecoverySessionScope | null,
) {
  const records = readRecords(scope);
  const index = records.findIndex((record) => record.idempotency_key === idempotencyKey);
  if (index < 0) return null;
  const next = change(records[index]);
  records[index] = next;
  writeRecords(records);
  return next;
}

export function beginOperation(
  kind: RecoverableOperationKind,
  request: OperationRecord["request"],
  scope?: RecoverySessionScope | null,
): OperationRecord {
  const effective = resolveScope(scope);
  if (!effective) {
    throw new Error("Cannot record recoverable operation without an authenticated tenant/user scope.");
  }
  const digest = fingerprint(request);
  const now = new Date().toISOString();
  const record: OperationRecord = {
    schema_version: 1,
    tenant_id: effective.tenant_id,
    user_id: effective.user_id,
    idempotency_key: generateClientId(),
    kind,
    request: JSON.parse(JSON.stringify(request)) as OperationRecord["request"],
    request_digest: digest,
    job_path: null,
    state: "submitting",
    last_known_job_state: null,
    last_read_at: null,
    created_at: now,
    updated_at: now,
  };
  writeRecords([...readRecords(effective), record]);
  return record;
}

export function readOperationRecords(scope?: RecoverySessionScope | null): readonly OperationRecord[] {
  return readRecords(scope);
}

export function findUnknownOperation(
  kind: RecoverableOperationKind,
  route: string,
  digest?: string,
  scope?: RecoverySessionScope | null,
): OperationRecord | null {
  return readRecords(scope)
    .reverse()
    .find((record) => record.kind === kind
      && record.request.route === route
      && record.state === "unknown"
      && (digest === undefined || record.request_digest === digest)) ?? null;
}

export function isUnknownOperationFailure(error: unknown): boolean {
  if (isAbortError(error)) return false;
  if (error instanceof ApiTransportError) return true;
  if (error instanceof ApiResponseParseError) return true;
  if (error instanceof ApiProblem) return error.problem.status >= 500;
  return false;
}

export function markOperationUnknown(idempotencyKey: string, scope?: RecoverySessionScope | null) {
  return updateRecord(
    idempotencyKey,
    (record) => ({
      ...record,
      state: "unknown",
      updated_at: new Date().toISOString(),
    }),
    scope,
  );
}

export function markOperationRecovering(idempotencyKey: string, scope?: RecoverySessionScope | null) {
  return updateRecord(
    idempotencyKey,
    (record) => ({
      ...record,
      state: "recovering",
      updated_at: new Date().toISOString(),
    }),
    scope,
  );
}

export function markOperationAccepted(
  idempotencyKey: string,
  jobPath: string,
  scope?: RecoverySessionScope | null,
) {
  return updateRecord(
    idempotencyKey,
    (record) => ({
      ...record,
      job_path: jobPath,
      state: "accepted",
      updated_at: new Date().toISOString(),
    }),
    scope,
  );
}

export function recordJobObservation(
  jobPath: string,
  state: string,
  scope?: RecoverySessionScope | null,
) {
  const records = readRecords(scope);
  const now = new Date().toISOString();
  let changed = false;
  const next = records.map((record) => {
    if (record.job_path !== jobPath) return record;
    changed = true;
    return { ...record, last_known_job_state: state, last_read_at: now, updated_at: now };
  });
  if (changed) writeRecords(next);
}
