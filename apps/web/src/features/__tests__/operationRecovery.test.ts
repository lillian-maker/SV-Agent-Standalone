import { afterEach, describe, expect, it, vi } from "vitest";

import { ApiProblem, ApiResponseParseError, ApiTransportError } from "../../api/client";
import {
  beginOperation,
  findUnknownOperation,
  isUnknownOperationFailure,
  markOperationAccepted,
  markOperationUnknown,
} from "../operationRecovery";

// The storage key is part of the persisted-envelope user data contract
// (apps/web/src/features/sv-agent/AGENTS.md), so tests read it back directly.
const STORAGE_KEY = "product-video-workbench.operation-recovery.v1";
const IMPORT_ROUTE = "/api/v1/products/import";
const SCRIPT_ROUTE = "/api/v1/products/prod-1/scripts";

function problem(status: number): ApiProblem {
  return new ApiProblem({
    type: "about:blank",
    title: "title",
    status,
    detail: "detail",
    code: "CODE",
    request_id: "req-1",
  });
}

function storedKeys(): string[] {
  const raw = window.sessionStorage.getItem(STORAGE_KEY);
  if (!raw) return [];
  return (JSON.parse(raw) as Array<{ idempotency_key: string }>).map(
    (record) => record.idempotency_key,
  );
}

afterEach(() => {
  vi.restoreAllMocks();
});

describe("isUnknownOperationFailure", () => {
  it.each([400, 404, 409, 422])("rejects %i because the server stated the reason", (status) => {
    expect(isUnknownOperationFailure(problem(status))).toBe(false);
  });

  it.each([500, 502, 503])("treats %i as an unknown outcome", (status) => {
    expect(isUnknownOperationFailure(problem(status))).toBe(true);
  });

  it("treats transport failures as unknown", () => {
    expect(isUnknownOperationFailure(new ApiTransportError())).toBe(true);
  });

  it("treats response parse failures as unknown", () => {
    expect(isUnknownOperationFailure(new ApiResponseParseError(null))).toBe(true);
  });

  it("rejects non-API errors", () => {
    expect(isUnknownOperationFailure(new Error("boom"))).toBe(false);
  });
});

describe("storage denial", () => {
  // jsdom Storage instances swallow instance-level spies, so denial is
  // installed through the window.sessionStorage getter the module reads.
  function installDeniedWriteStorage(readJson: string | null) {
    const fake = {
      getItem: () => readJson,
      setItem: () => {
        throw new DOMException("quota exceeded", "QuotaExceededError");
      },
    } as unknown as Storage;
    return vi.spyOn(window, "sessionStorage", "get").mockReturnValue(fake);
  }

  it("never throws from the recovery layer when setItem is rejected", () => {
    installDeniedWriteStorage(null);

    const record = beginOperation("product_import", {
      route: IMPORT_ROUTE,
      body: { url: "https://example.com/a" }, // taste-skill-ignore: RFC 2606 reserved domain for fixtures, not user-visible data
    });
    expect(record.state).toBe("submitting");
    expect(() =>
      beginOperation("product_import", { route: IMPORT_ROUTE, body: {} }),
    ).not.toThrow();
  });

  it("still returns the updated record when the write is rejected", () => {
    const record = beginOperation("product_import", {
      route: IMPORT_ROUTE,
      body: { url: "https://example.com/b" }, // taste-skill-ignore: RFC 2606 reserved domain for fixtures, not user-visible data
    });
    const persisted = window.sessionStorage.getItem(STORAGE_KEY);
    installDeniedWriteStorage(persisted);

    const update = () => markOperationUnknown(record.idempotency_key);
    expect(update).not.toThrow();
    expect(update()?.state).toBe("unknown");
  });

  it("treats unreadable storage as empty instead of throwing", () => {
    const fake = {
      getItem: () => {
        throw new DOMException("denied", "SecurityError");
      },
      setItem: () => undefined,
    } as unknown as Storage;
    vi.spyOn(window, "sessionStorage", "get").mockReturnValue(fake);

    expect(findUnknownOperation("product_import", IMPORT_ROUTE)).toBeNull();
    expect(() =>
      beginOperation("product_import", { route: IMPORT_ROUTE, body: {} }),
    ).not.toThrow();
  });
});

describe("eviction", () => {
  it("evicts the oldest accepted records before any unknown record", () => {
    const unknownRecord = beginOperation("product_import", {
      route: IMPORT_ROUTE,
      body: { url: "https://example.com/keep" }, // taste-skill-ignore: RFC 2606 reserved domain for fixtures, not user-visible data
    });
    markOperationUnknown(unknownRecord.idempotency_key);

    const acceptedKeys: string[] = [];
    for (let index = 0; index < 19; index += 1) {
      const record = beginOperation("script_generation", {
        route: SCRIPT_ROUTE,
        body: { index },
      });
      markOperationAccepted(record.idempotency_key, `/api/v1/jobs/job-${index}`);
      acceptedKeys.push(record.idempotency_key);
    }

    beginOperation("product_import", {
      route: IMPORT_ROUTE,
      body: { url: "https://example.com/overflow" }, // taste-skill-ignore: RFC 2606 reserved domain for fixtures, not user-visible data
    });

    const keys = storedKeys();
    expect(keys).toHaveLength(20);
    expect(keys).toContain(unknownRecord.idempotency_key);
    expect(keys).not.toContain(acceptedKeys[0]);
    expect(keys).toContain(acceptedKeys[1]);
  });

  it("evicts the oldest unknown record only when no accepted record can go", () => {
    const keys: string[] = [];
    for (let index = 0; index < 21; index += 1) {
      const record = beginOperation("product_import", {
        route: IMPORT_ROUTE,
        body: { index },
      });
      markOperationUnknown(record.idempotency_key);
      keys.push(record.idempotency_key);
    }

    const stored = storedKeys();
    expect(stored).toHaveLength(20);
    expect(stored).not.toContain(keys[0]);
    expect(stored).toContain(keys[20]);
  });
});

describe("findUnknownOperation digest matching", () => {
  it("returns the record when the caller digest equals the stored request digest", () => {
    const record = beginOperation("product_import", {
      route: IMPORT_ROUTE,
      body: { url: "https://example.com/a" }, // taste-skill-ignore: RFC 2606 reserved domain for fixtures, not user-visible data
    });
    markOperationUnknown(record.idempotency_key);

    const found = findUnknownOperation("product_import", IMPORT_ROUTE, record.request_digest);
    expect(found?.idempotency_key).toBe(record.idempotency_key);
  });

  it("returns no match when the caller digest differs from the stored request digest", () => {
    const record = beginOperation("product_import", {
      route: IMPORT_ROUTE,
      body: { url: "https://example.com/a" }, // taste-skill-ignore: RFC 2606 reserved domain for fixtures, not user-visible data
    });
    markOperationUnknown(record.idempotency_key);

    expect(findUnknownOperation("product_import", IMPORT_ROUTE, "other-digest")).toBeNull();
  });

  it("keeps matching by kind and route when no digest is passed", () => {
    const record = beginOperation("product_import", {
      route: IMPORT_ROUTE,
      body: { url: "https://example.com/a" }, // taste-skill-ignore: RFC 2606 reserved domain for fixtures, not user-visible data
    });
    markOperationUnknown(record.idempotency_key);

    expect(findUnknownOperation("product_import", IMPORT_ROUTE)?.idempotency_key).toBe(
      record.idempotency_key,
    );
  });
});
