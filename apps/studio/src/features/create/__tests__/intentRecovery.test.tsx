import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { http, HttpResponse } from "msw";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { afterEach, beforeEach, describe, expect, it } from "vitest";

import { I18nProvider } from "../../../i18n/I18nContext";
import { resetStudioMockState } from "../../../mocks/handlers";
import { server } from "../../../mocks/server";
import { AuthProvider } from "../../auth/AuthContext";
import { RequireAuth } from "../../auth/RequireAuth";
import { useAuth } from "../../auth/useAuth";
import { setActiveRecoveryScope } from "../../operationRecovery";
import { CreatePage } from "../CreatePage";
import {
  INTENT_RECOVERY_STORAGE_KEY,
  createPendingIntent,
  readPendingIntent,
} from "../intentRecovery";

const SESSION_SCOPE_A = {
  tenant_id: "11111111-1111-4111-8111-111111111101",
  user_id: "usr_demo_001",
};
const SESSION_SCOPE_OTHER_TENANT = {
  tenant_id: "11111111-1111-4111-8111-111111111102",
  user_id: "usr_demo_001",
};
const SESSION_SCOPE_OTHER_USER = {
  tenant_id: "11111111-1111-4111-8111-111111111101",
  user_id: "usr_other_999",
};

function LogoutTrigger() {
  const { logout } = useAuth();
  return (
    <button type="button" onClick={() => void logout(false)}>
      trigger-logout
    </button>
  );
}

describe("intentRecovery session scoping & AuthProvider integration", () => {
  beforeEach(() => {
    resetStudioMockState({ signedIn: true, tenantId: SESSION_SCOPE_A.tenant_id });
    window.sessionStorage.clear();
    setActiveRecoveryScope(null);
  });

  afterEach(() => {
    setActiveRecoveryScope(null);
    window.sessionStorage.clear();
  });

  it("returns null and removes persisted record when tenant_id or user_id mismatches current scope", () => {
    setActiveRecoveryScope(SESSION_SCOPE_A);
    const created = createPendingIntent({
      intent_kind: "idea_text",
      idea_text: "跨租户隔离测试",
      target_duration_seconds: 15,
      aspect_ratio: "9:16",
      fast_mode: false,
    });
    expect(window.sessionStorage.getItem(INTENT_RECOVERY_STORAGE_KEY)).not.toBeNull();
    expect(readPendingIntent()?.idempotency_key).toBe(created.idempotency_key);

    // Mismatched tenant_id -> null AND removed
    setActiveRecoveryScope(SESSION_SCOPE_OTHER_TENANT);
    expect(readPendingIntent()).toBeNull();
    expect(window.sessionStorage.getItem(INTENT_RECOVERY_STORAGE_KEY)).toBeNull();

    // Seed again under A, then mismatch user_id -> null AND removed
    setActiveRecoveryScope(SESSION_SCOPE_A);
    createPendingIntent({
      intent_kind: "idea_text",
      idea_text: "跨用户隔离测试",
      target_duration_seconds: 15,
      aspect_ratio: "9:16",
      fast_mode: false,
    });
    expect(window.sessionStorage.getItem(INTENT_RECOVERY_STORAGE_KEY)).not.toBeNull();

    setActiveRecoveryScope(SESSION_SCOPE_OTHER_USER);
    expect(readPendingIntent()).toBeNull();
    expect(window.sessionStorage.getItem(INTENT_RECOVERY_STORAGE_KEY)).toBeNull();
  });

  it("clears sv-studio.create-intent-recovery.v1 on logout", async () => {
    const user = userEvent.setup();
    setActiveRecoveryScope(SESSION_SCOPE_A);
    createPendingIntent({
      intent_kind: "idea_text",
      idea_text: "登出清理测试",
      target_duration_seconds: 15,
      aspect_ratio: "9:16",
      fast_mode: false,
    });
    expect(window.sessionStorage.getItem(INTENT_RECOVERY_STORAGE_KEY)).not.toBeNull();

    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    render(
      <QueryClientProvider client={client}>
        <I18nProvider initialLocale="zh-CN">
          <MemoryRouter initialEntries={["/create"]}>
            <AuthProvider>
              <Routes>
                <Route
                  path="/create"
                  element={
                    <RequireAuth>
                      <LogoutTrigger />
                    </RequireAuth>
                  }
                />
                <Route path="/login" element={<div>login-target</div>} />
              </Routes>
            </AuthProvider>
          </MemoryRouter>
        </I18nProvider>
      </QueryClientProvider>,
    );

    await waitFor(() => expect(screen.getByRole("button", { name: "trigger-logout" })).toBeVisible());
    await user.click(screen.getByRole("button", { name: "trigger-logout" }));

    await waitFor(() => expect(screen.getByText("login-target")).toBeInTheDocument());
    expect(window.sessionStorage.getItem(INTENT_RECOVERY_STORAGE_KEY)).toBeNull();
  });

  it("reads own scoped record on first frame inside AuthProvider + RequireAuth after reload and replays same idempotency key", async () => {
    // Seed record as if written before reload under the same tenant & user
    setActiveRecoveryScope(SESSION_SCOPE_A);
    const seeded = createPendingIntent({
      intent_kind: "idea_text",
      idea_text: "首帧恢复测试",
      target_duration_seconds: 15,
      aspect_ratio: "9:16",
      fast_mode: false,
    });
    // Reset in-memory scope to simulate a cold page reload
    setActiveRecoveryScope(null);

    const seenKeys: string[] = [];
    server.use(
      http.post("/api/v1/studio/intents", ({ request }) => {
        seenKeys.push(request.headers.get("Idempotency-Key") ?? "");
        return HttpResponse.json(
          {
            product_id: null,
            project_id: "22222222-2222-4222-8222-222222222288",
            import_job_id: null,
            next_step: "workspace",
            proposed_fact_count: 0,
            estimated_credits: 520,
            provisional: true,
          },
          { status: 201 },
        );
      }),
    );

    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    render(
      <QueryClientProvider client={client}>
        <I18nProvider initialLocale="zh-CN">
          <MemoryRouter initialEntries={["/create"]}>
            <AuthProvider>
              <Routes>
                <Route
                  path="/create"
                  element={
                    <RequireAuth>
                      <CreatePage />
                    </RequireAuth>
                  }
                />
                <Route path="/projects/:projectId" element={<div>replayed-workspace</div>} />
              </Routes>
            </AuthProvider>
          </MemoryRouter>
        </I18nProvider>
      </QueryClientProvider>,
    );

    await waitFor(() => expect(screen.getByText("replayed-workspace")).toBeInTheDocument());
    expect(seenKeys).toEqual([seeded.idempotency_key]);
    expect(window.sessionStorage.getItem(INTENT_RECOVERY_STORAGE_KEY)).toBeNull();
  });
});
