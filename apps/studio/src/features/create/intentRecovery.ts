import {
  generateClientId,
  readScopedRecoveryRecord,
  safeSessionRemoveItem,
  STUDIO_RECOVERY_KEY_PREFIX,
  writeScopedRecoveryRecord,
  type RecoverySessionScope,
} from "../operationRecovery";
import type { StudioIntentInput } from "../../api/types";

export const INTENT_RECOVERY_STORAGE_KEY = `${STUDIO_RECOVERY_KEY_PREFIX}create-intent-recovery.v1`;

export type PendingIntentState = "submitting" | "unknown";

export interface PendingIntentRecord {
  version: 1;
  idempotency_key: string;
  input: StudioIntentInput;
  state: PendingIntentState;
  created_at: string;
  updated_at: string;
  tenant_id?: string;
  user_id?: string;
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

export function readPendingIntent(scope?: RecoverySessionScope | null): PendingIntentRecord | null {
  const parsed = readScopedRecoveryRecord<Record<string, unknown>>(
    INTENT_RECOVERY_STORAGE_KEY,
    scope,
  );
  if (!parsed) return null;
  if (!isPendingIntentRecord(parsed)) {
    safeSessionRemoveItem(INTENT_RECOVERY_STORAGE_KEY);
    return null;
  }
  return parsed;
}

export function savePendingIntent(
  record: PendingIntentRecord,
  scope?: RecoverySessionScope | null,
): void {
  writeScopedRecoveryRecord(
    INTENT_RECOVERY_STORAGE_KEY,
    record as unknown as Record<string, unknown>,
    scope,
  );
}

export function clearPendingIntent(): void {
  safeSessionRemoveItem(INTENT_RECOVERY_STORAGE_KEY);
}

export function createPendingIntent(
  input: StudioIntentInput,
  scope?: RecoverySessionScope | null,
): PendingIntentRecord {
  const now = new Date().toISOString();
  const record: PendingIntentRecord = {
    version: 1,
    idempotency_key: generateClientId(),
    input,
    state: "submitting",
    created_at: now,
    updated_at: now,
  };
  savePendingIntent(record, scope);
  return record;
}

export function markPendingIntentUnknown(
  record: PendingIntentRecord,
  scope?: RecoverySessionScope | null,
): PendingIntentRecord {
  const next: PendingIntentRecord = {
    ...record,
    state: "unknown",
    updated_at: new Date().toISOString(),
  };
  savePendingIntent(next, scope);
  return next;
}
