import {
  ApiProblem,
  ApiResponseParseError,
  ApiTransportError,
  isAbortError,
} from "../api/client";
import { PRODUCT_IDENTITY } from "../config/productIdentity";

export type RecoverableOperationKind = "product_import" | "script_generation";

type OperationState = "submitting" | "unknown" | "recovering" | "accepted";

export interface OperationRecord {
  schema_version: 1;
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

const STORAGE_KEY = `${PRODUCT_IDENTITY.slug}.operation-recovery.v1`;
const MAX_RECORDS = 20;
const STORAGE_PROBE_KEY = "__sv_storage_probe__";

let storageDegraded = false;
const storageListeners = new Set<() => void>();
const memoryStorageFallback = new Map<string, string>();

function markStorageDegraded() {
  if (storageDegraded) return;
  storageDegraded = true;
  // Notify subscribers on a microtask so reads triggered during another
  // component's render never call setState synchronously in render.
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
    // Read-only probe catches sandboxed/privacy runtimes that throw on access
    // without polluting sessionStorage.length.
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

function readRecords(): OperationRecord[] {
  const value = safeSessionGetItem(STORAGE_KEY);
  if (!value) return [];
  try {
    const records = JSON.parse(value) as unknown;
    if (!Array.isArray(records)) return [];
    return records.filter(isOperationRecord);
  } catch {
    return [];
  }
}

function isOperationRecord(value: unknown): value is OperationRecord {
  if (!value || typeof value !== "object") return false;
  const record = value as Partial<OperationRecord>;
  return record.schema_version === 1
    && typeof record.idempotency_key === "string"
    && (record.kind === "product_import" || record.kind === "script_generation")
    && typeof record.request?.route === "string"
    && typeof record.request_digest === "string"
    && (record.state === "submitting" || record.state === "unknown" || record.state === "recovering" || record.state === "accepted");
}

// Records at the tail are the newest. Evict the oldest accepted records
// first; drop an unknown or recovering record only when nothing else can go.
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
  // Recovery is fail-soft: losing the local ledger must never mask the real
  // operation outcome in the caller's submit handler.
  safeSessionSetItem(STORAGE_KEY, JSON.stringify(evictOverflow(records)));
}

function newKey() {
  return generateClientId();
}

function updateRecord(idempotencyKey: string, change: (record: OperationRecord) => OperationRecord) {
  const records = readRecords();
  const index = records.findIndex((record) => record.idempotency_key === idempotencyKey);
  if (index < 0) return null;
  const next = change(records[index]);
  records[index] = next;
  writeRecords(records);
  return next;
}

export function beginOperation(kind: RecoverableOperationKind, request: OperationRecord["request"]): OperationRecord {
  const digest = fingerprint(request);
  const now = new Date().toISOString();
  const record: OperationRecord = {
    schema_version: 1,
    idempotency_key: newKey(),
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
  writeRecords([...readRecords(), record]);
  return record;
}

// Read-only view of the stored operation ledger. Callers must not mutate the
// returned records; unknown entries may still be needed for replay offers.
export function readOperationRecords(): readonly OperationRecord[] {
  return readRecords();
}

// digest is optional for legacy callers; when provided, a replay offer only
// matches the record whose stored request digest equals it, so an offer cannot
// attach to a different payload than the one that failed.
export function findUnknownOperation(
  kind: RecoverableOperationKind,
  route: string,
  digest?: string,
): OperationRecord | null {
  return readRecords()
    .reverse()
    .find((record) => record.kind === kind
      && record.request.route === route
      && record.state === "unknown"
      && (digest === undefined || record.request_digest === digest)) ?? null;
}

// A 4xx rejection carries the server's stated reason, so only genuinely
// unconfirmed outcomes (transport, parse, or 5xx) may enter the unknown state.
export function isUnknownOperationFailure(error: unknown): boolean {
  if (isAbortError(error)) return false;
  if (error instanceof ApiTransportError) return true;
  if (error instanceof ApiResponseParseError) return true;
  if (error instanceof ApiProblem) return error.problem.status >= 500;
  return false;
}

export function markOperationUnknown(idempotencyKey: string) {
  return updateRecord(idempotencyKey, (record) => ({
    ...record,
    state: "unknown",
    updated_at: new Date().toISOString(),
  }));
}

export function markOperationRecovering(idempotencyKey: string) {
  return updateRecord(idempotencyKey, (record) => ({
    ...record,
    state: "recovering",
    updated_at: new Date().toISOString(),
  }));
}

export function markOperationAccepted(idempotencyKey: string, jobPath: string) {
  return updateRecord(idempotencyKey, (record) => ({
    ...record,
    job_path: jobPath,
    state: "accepted",
    updated_at: new Date().toISOString(),
  }));
}

export function recordJobObservation(jobPath: string, state: string) {
  const records = readRecords();
  const now = new Date().toISOString();
  let changed = false;
  const next = records.map((record) => {
    if (record.job_path !== jobPath) return record;
    changed = true;
    return { ...record, last_known_job_state: state, last_read_at: now, updated_at: now };
  });
  if (changed) writeRecords(next);
}
