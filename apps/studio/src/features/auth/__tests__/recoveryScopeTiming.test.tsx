import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, waitFor } from "@testing-library/react";
import { useEffect, useMemo, type ReactElement } from "react";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { beforeEach, describe, expect, it } from "vitest";

import { I18nProvider } from "../../../i18n/I18nContext";
import { resetStudioMockState } from "../../../mocks/handlers";
import {
  readOperationRecords,
  readScopedRecoveryRecord,
  resetStorageDegradedForTests,
  safeSessionGetItem,
  setActiveRecoveryScope,
} from "../../operationRecovery";
import { AuthProvider } from "../AuthContext";
import { RequireAuth } from "../RequireAuth";

const PROBE_KEY = "sv-studio.coord-probe.v1";
const OPS_KEY = "sv-studio.operation-recovery.v1";
const MOCK_TENANT_ID = "11111111-1111-4111-8111-111111111101";
const MOCK_USER_ID = "usr_demo_001";

const MATCHING_RECORD = JSON.stringify({
  v: 1,
  tenant_id: MOCK_TENANT_ID,
  user_id: MOCK_USER_ID,
});

const MATCHING_OPERATION_LIST = JSON.stringify([
  {
    schema_version: 1,
    tenant_id: MOCK_TENANT_ID,
    user_id: MOCK_USER_ID,
    idempotency_key: "idem-1",
    kind: "product_import",
    request: { route: "/api/v1/products/import", body: { url: "https://example.com" } },
    request_digest: "abcd1234",
    job_path: null,
    state: "unknown",
    last_known_job_state: null,
    last_read_at: null,
    created_at: "2026-12-31T00:00:00Z",
    updated_at: "2026-12-31T00:00:00Z",
  },
]);

function mountWithAuth(element: ReactElement) {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <I18nProvider>
      <QueryClientProvider client={qc}>
        <MemoryRouter initialEntries={["/create"]}>
          <AuthProvider>
            <Routes>
              <Route path="/create" element={<RequireAuth>{element}</RequireAuth>} />
            </Routes>
          </AuthProvider>
        </MemoryRouter>
      </QueryClientProvider>
    </I18nProvider>,
  );
}

describe("recovery scope first-frame timing inside AuthProvider", () => {
  beforeEach(() => {
    sessionStorage.clear();
    resetStorageDegradedForTests();
    resetStudioMockState({ signedIn: true });
  });

  it("reads matching scoped record via useMemo on first authenticated render and preserves storage", async () => {
    sessionStorage.setItem(PROBE_KEY, MATCHING_RECORD);

    function MemoPage() {
      const rec = useMemo(() => readScopedRecoveryRecord<{ v: number }>(PROBE_KEY), []);
      return <span data-testid="rec">{rec ? "found" : "missing"}</span>;
    }

    mountWithAuth(<MemoPage />);
    await waitFor(() => expect(screen.getByTestId("rec")).toBeInTheDocument());
    expect(screen.getByTestId("rec")).toHaveTextContent("found");
    expect(safeSessionGetItem(PROBE_KEY)).toBe(MATCHING_RECORD);
  });

  it("reads matching scoped record via useEffect on first authenticated render and preserves storage", async () => {
    sessionStorage.setItem(PROBE_KEY, MATCHING_RECORD);
    let effectResult: string | null = null;

    function EffectPage() {
      useEffect(() => {
        effectResult = readScopedRecoveryRecord<{ v: number }>(PROBE_KEY) ? "found" : "missing";
      }, []);
      return <span data-testid="mounted">ready</span>;
    }

    mountWithAuth(<EffectPage />);
    await waitFor(() => expect(screen.getByTestId("mounted")).toBeInTheDocument());
    await waitFor(() => expect(effectResult).toBe("found"));
    expect(safeSessionGetItem(PROBE_KEY)).toBe(MATCHING_RECORD);
  });

  it("discards and deletes records with mismatched tenant_id or user_id once authenticated", async () => {
    const wrongTenant = JSON.stringify({
      v: 1,
      tenant_id: "99999999-9999-4999-8999-999999999999",
      user_id: MOCK_USER_ID,
    });
    sessionStorage.setItem(PROBE_KEY, wrongTenant);

    function TenantCheckPage() {
      const rec = useMemo(() => readScopedRecoveryRecord<{ v: number }>(PROBE_KEY), []);
      return <span data-testid="rec-tenant">{rec ? "found" : "missing"}</span>;
    }

    const { unmount } = mountWithAuth(<TenantCheckPage />);
    await waitFor(() => expect(screen.getByTestId("rec-tenant")).toHaveTextContent("missing"));
    expect(safeSessionGetItem(PROBE_KEY)).toBeNull();
    unmount();

    resetStorageDegradedForTests();
    const wrongUser = JSON.stringify({
      v: 1,
      tenant_id: MOCK_TENANT_ID,
      user_id: "usr_other_999",
    });
    sessionStorage.setItem(PROBE_KEY, wrongUser);

    function UserCheckPage() {
      const rec = useMemo(() => readScopedRecoveryRecord<{ v: number }>(PROBE_KEY), []);
      return <span data-testid="rec-user">{rec ? "found" : "missing"}</span>;
    }

    mountWithAuth(<UserCheckPage />);
    await waitFor(() => expect(screen.getByTestId("rec-user")).toHaveTextContent("missing"));
    expect(safeSessionGetItem(PROBE_KEY)).toBeNull();
  });

  it("returns empty without deleting storage while session is loading (scope is null), then finds record after auth", async () => {
    sessionStorage.setItem(PROBE_KEY, MATCHING_RECORD);
    sessionStorage.setItem(OPS_KEY, MATCHING_OPERATION_LIST);
    setActiveRecoveryScope(null);

    // While session is loading / scope is null, reads fail closed WITHOUT deleting storage.
    expect(readScopedRecoveryRecord<{ v: number }>(PROBE_KEY)).toBeNull();
    expect(readOperationRecords()).toEqual([]);
    expect(safeSessionGetItem(PROBE_KEY)).toBe(MATCHING_RECORD);
    expect(safeSessionGetItem(OPS_KEY)).toBe(MATCHING_OPERATION_LIST);

    function MemoPage() {
      const rec = useMemo(() => readScopedRecoveryRecord<{ v: number }>(PROBE_KEY), []);
      const ops = useMemo(() => readOperationRecords(), []);
      return (
        <div>
          <span data-testid="rec">{rec ? "found" : "missing"}</span>
          <span data-testid="ops">{ops.length}</span>
        </div>
      );
    }

    mountWithAuth(<MemoPage />);
    await waitFor(() => expect(screen.getByTestId("rec")).toHaveTextContent("found"));
    expect(screen.getByTestId("ops")).toHaveTextContent("1");
    expect(safeSessionGetItem(PROBE_KEY)).toBe(MATCHING_RECORD);
    expect(safeSessionGetItem(OPS_KEY)).toBe(MATCHING_OPERATION_LIST);
  });
});
