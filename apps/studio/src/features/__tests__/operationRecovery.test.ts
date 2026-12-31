import { beforeEach, describe, expect, it } from "vitest";

import {
  beginOperation,
  clearStudioRecoveryStorage,
  findUnknownOperation,
  markOperationUnknown,
  matchesRecoveryScope,
  readOperationRecords,
  readScopedRecoveryRecord,
  resetStorageDegradedForTests,
  setActiveRecoveryScope,
  writeScopedRecoveryRecord,
} from "../operationRecovery";

const SCOPE_A1 = { tenant_id: "tenant-a", user_id: "user-1" };
const SCOPE_A2 = { tenant_id: "tenant-a", user_id: "user-2" };
const SCOPE_B1 = { tenant_id: "tenant-b", user_id: "user-1" };

describe("operationRecovery session scoping and logout cleanup", () => {
  beforeEach(() => {
    sessionStorage.clear();
    resetStorageDegradedForTests();
  });

  it("binds tenant_id and user_id to OperationRecord and discards mismatched records on read", () => {
    setActiveRecoveryScope(SCOPE_A1);
    const op = beginOperation("product_import", { route: "/api/v1/products/import", body: { url: "x" } });
    markOperationUnknown(op.idempotency_key);

    expect(op.tenant_id).toBe(SCOPE_A1.tenant_id);
    expect(op.user_id).toBe(SCOPE_A1.user_id);
    expect(readOperationRecords()).toHaveLength(1);
    expect(findUnknownOperation("product_import", "/api/v1/products/import")?.idempotency_key).toBe(
      op.idempotency_key,
    );

    // Same user switching tenant must NOT see tenant-a's record (and record is discarded).
    setActiveRecoveryScope(SCOPE_B1);
    expect(readOperationRecords()).toEqual([]);
    expect(findUnknownOperation("product_import", "/api/v1/products/import")).toBeNull();
    expect(sessionStorage.getItem("sv-studio.operation-recovery.v1")).toBeNull();

    // Switching back to tenant-a must not resurrect the discarded record.
    setActiveRecoveryScope(SCOPE_A1);
    expect(readOperationRecords()).toEqual([]);
  });

  it("discards records when a different user logs into the same tab and tenant", () => {
    setActiveRecoveryScope(SCOPE_A1);
    beginOperation("script_generation", { route: "/api/v1/scripts", body: { title: "A" } });
    expect(readOperationRecords()).toHaveLength(1);

    setActiveRecoveryScope(SCOPE_A2);
    expect(readOperationRecords()).toEqual([]);
    expect(sessionStorage.getItem("sv-studio.operation-recovery.v1")).toBeNull();
  });

  it("exposes shared scoped helpers for F2a intentRecovery and fails closed when unauthenticated", () => {
    const intentKey = "sv-studio.intent-recovery.v1";

    expect(writeScopedRecoveryRecord(intentKey, { draft_id: "d1" })).toBe(false);
    expect(matchesRecoveryScope(SCOPE_A1)).toBe(false);

    setActiveRecoveryScope(SCOPE_A1);
    expect(writeScopedRecoveryRecord(intentKey, { draft_id: "d1" })).toBe(true);
    expect(readScopedRecoveryRecord<{ draft_id: string }>(intentKey)).toEqual({
      draft_id: "d1",
      tenant_id: SCOPE_A1.tenant_id,
      user_id: SCOPE_A1.user_id,
    });
    expect(matchesRecoveryScope(SCOPE_A1)).toBe(true);
    expect(matchesRecoveryScope(SCOPE_B1)).toBe(false);

    // Reading as user-2 discards the record.
    setActiveRecoveryScope(SCOPE_A2);
    expect(readScopedRecoveryRecord<{ draft_id: string }>(intentKey)).toBeNull();
    expect(sessionStorage.getItem(intentKey)).toBeNull();
  });

  it("clears all sv-studio.* recovery keys while preserving unrelated sessionStorage keys", () => {
    setActiveRecoveryScope(SCOPE_A1);
    beginOperation("product_import", { route: "/api/v1/products/import", body: {} });
    writeScopedRecoveryRecord("sv-studio.intent-recovery.v1", { draft_id: "d2" });
    sessionStorage.setItem("sv-studio.custom-draft.v1", JSON.stringify({ step: 2 }));
    sessionStorage.setItem("unrelated.key", "keep-me");

    clearStudioRecoveryStorage();

    expect(sessionStorage.getItem("sv-studio.operation-recovery.v1")).toBeNull();
    expect(sessionStorage.getItem("sv-studio.intent-recovery.v1")).toBeNull();
    expect(sessionStorage.getItem("sv-studio.custom-draft.v1")).toBeNull();
    expect(sessionStorage.getItem("unrelated.key")).toBe("keep-me");
  });

  it("throws if beginOperation is called without an authenticated scope", () => {
    expect(() => beginOperation("product_import", { route: "/x", body: {} })).toThrow();
  });
});
