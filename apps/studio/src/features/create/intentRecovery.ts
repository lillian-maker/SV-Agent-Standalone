import {
  generateClientId,
  safeSessionGetItem,
  safeSessionRemoveItem,
  safeSessionSetItem,
} from "../operationRecovery";
import type { StudioIntentInput } from "../../api/types";

const STORAGE_KEY = "sv-studio.create-intent-recovery.v1";

export type PendingIntentState = "submitting" | "unknown";

export interface PendingIntentRecord {
  version: 1;
  idempotency_key: string;
  input: StudioIntentInput;
  state: PendingIntentState;
  created_at: string;
  updated_at: string;
}

function isPendingIntentRecord(value: unknown): value is PendingIntentRecord {
  if (!value || typeof value !== "object") return false;
  const candidate = value as Partial<PendingIntentRecord>;
  return (
    candidate.version === 1 &&
    typeof candidate.idempotency_key === "string" &&
    candidate.idempotency_key.length > 0 &&
    Boolean(candidate.input && typeof candidate.input === "object") &&
    (candidate.state === "submitting" || candidate.state === "unknown")
  );
}

export function readPendingIntent(): PendingIntentRecord | null {
  const raw = safeSessionGetItem(STORAGE_KEY);
  if (!raw) return null;
  try {
    const parsed: unknown = JSON.parse(raw);
    return isPendingIntentRecord(parsed) ? parsed : null;
  } catch {
    return null;
  }
}

export function savePendingIntent(record: PendingIntentRecord): void {
  safeSessionSetItem(STORAGE_KEY, JSON.stringify(record));
}

export function clearPendingIntent(): void {
  safeSessionRemoveItem(STORAGE_KEY);
}

export function createPendingIntent(input: StudioIntentInput): PendingIntentRecord {
  const now = new Date().toISOString();
  const record: PendingIntentRecord = {
    version: 1,
    idempotency_key: generateClientId(),
    input,
    state: "submitting",
    created_at: now,
    updated_at: now,
  };
  savePendingIntent(record);
  return record;
}

export function markPendingIntentUnknown(record: PendingIntentRecord): PendingIntentRecord {
  const next: PendingIntentRecord = {
    ...record,
    state: "unknown",
    updated_at: new Date().toISOString(),
  };
  savePendingIntent(next);
  return next;
}
