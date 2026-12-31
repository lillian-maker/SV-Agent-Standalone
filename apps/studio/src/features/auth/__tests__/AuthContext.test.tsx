import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { http, HttpResponse } from "msw";
import { MemoryRouter, Route, Routes, useLocation } from "react-router-dom";
import { describe, expect, it, vi } from "vitest";

import type { StudioSession } from "../../../api/types";
import { I18nProvider } from "../../../i18n/I18nContext";
import { resetStudioMockState } from "../../../mocks/handlers";
import { server } from "../../../mocks/server";
import { AuthProvider } from "../AuthContext";
import { LoginPage } from "../LoginPage";
import { RequireAuth } from "../RequireAuth";
import { SESSION_QUERY_KEY, useAuth } from "../useAuth";

const TENANT_B_ID = "11111111-1111-4111-8111-111111111102";

function LocationDisplay() {
  const loc = useLocation();
  return (
    <span data-testid="location">
      {loc.pathname}
      {loc.search}
    </span>
  );
}

function AuthDriver() {
  const { session, switchTenant, logout } = useAuth();
  return (
    <div>
      <span data-testid="tenant-id">{session?.active_tenant.tenant_id ?? "none"}</span>
      <span data-testid="tenant-name">{session?.active_tenant.name ?? "none"}</span>
      <button
        type="button"
        onClick={() => {
          void switchTenant(TENANT_B_ID);
        }}
      >
        switch-tenant
      </button>
      <button
        type="button"
        onClick={() => {
          void logout(false);
        }}
      >
        logout
      </button>
    </div>
  );
}

describe("AuthProvider cache safety on switchTenant and logout", () => {
  it("removes non-auth cached queries before invalidating when switching tenants", async () => {
    resetStudioMockState({ signedIn: true });
    const user = userEvent.setup();
    const queryClient = new QueryClient({
      defaultOptions: { queries: { retry: false } },
    });

    const tenantAKey = ["studio", "projects", "tenant-a"] as const;
    queryClient.setQueryData(tenantAKey, { items: ["proj-from-tenant-a"] });
    const removeSpy = vi.spyOn(queryClient, "removeQueries");
    const invalidateSpy = vi.spyOn(queryClient, "invalidateQueries");

    render(
      <I18nProvider>
        <QueryClientProvider client={queryClient}>
          <MemoryRouter initialEntries={["/projects"]}>
            <AuthProvider>
              <AuthDriver />
            </AuthProvider>
          </MemoryRouter>
        </QueryClientProvider>
      </I18nProvider>,
    );

    await waitFor(() =>
      expect(screen.getByTestId("tenant-name")).toHaveTextContent("Northwind Home"),
    );
    expect(queryClient.getQueryData(tenantAKey)).toEqual({ items: ["proj-from-tenant-a"] });

    await user.click(screen.getByRole("button", { name: "switch-tenant" }));

    await waitFor(() =>
      expect(screen.getByTestId("tenant-name")).toHaveTextContent("个人工作区"),
    );
    expect(queryClient.getQueryData(tenantAKey)).toBeUndefined();
    const sessionData = queryClient.getQueryData<StudioSession>(SESSION_QUERY_KEY);
    expect(sessionData?.active_tenant.tenant_id).toBe(TENANT_B_ID);
    expect(removeSpy).toHaveBeenCalledTimes(1);
    expect(invalidateSpy).toHaveBeenCalledTimes(1);
    expect(removeSpy.mock.invocationCallOrder[0]).toBeLessThan(
      invalidateSpy.mock.invocationCallOrder[0],
    );
  });

  it("cancels in-flight queries and clears cache before navigating to /login on logout", async () => {
    resetStudioMockState({ signedIn: true });
    const user = userEvent.setup();
    const queryClient = new QueryClient({
      defaultOptions: { queries: { retry: false } },
    });

    const cachedKey = ["studio", "projects", "list"] as const;
    queryClient.setQueryData(cachedKey, { items: ["p1"] });
    sessionStorage.setItem("sv-studio.operation-recovery.v1", "[]");
    sessionStorage.setItem("sv-studio.intent-recovery.v1", '{"draft_id":"d1"}');
    sessionStorage.setItem("unrelated.key", "preserve-me");
    const cancelSpy = vi.spyOn(queryClient, "cancelQueries");
    const clearSpy = vi.spyOn(queryClient, "clear");

    render(
      <I18nProvider>
        <QueryClientProvider client={queryClient}>
          <MemoryRouter initialEntries={["/projects"]}>
            <AuthProvider>
              <LocationDisplay />
              <Routes>
                <Route path="/login" element={<p>login-screen</p>} />
                <Route
                  path="/projects"
                  element={
                    <RequireAuth>
                      <AuthDriver />
                    </RequireAuth>
                  }
                />
              </Routes>
            </AuthProvider>
          </MemoryRouter>
        </QueryClientProvider>
      </I18nProvider>,
    );

    await waitFor(() => expect(screen.getByRole("button", { name: "logout" })).toBeVisible());
    await user.click(screen.getByRole("button", { name: "logout" }));

    await waitFor(() => expect(screen.getByText("login-screen")).toBeVisible());
    expect(screen.getByTestId("location")).toHaveTextContent(/^\/login$/);
    expect(queryClient.getQueryData(cachedKey)).toBeUndefined();
    expect(sessionStorage.getItem("sv-studio.operation-recovery.v1")).toBeNull();
    expect(sessionStorage.getItem("sv-studio.intent-recovery.v1")).toBeNull();
    expect(sessionStorage.getItem("unrelated.key")).toBe("preserve-me");
    sessionStorage.removeItem("unrelated.key");
    expect(cancelSpy).toHaveBeenCalledTimes(1);
    expect(clearSpy).toHaveBeenCalledTimes(1);
    expect(cancelSpy.mock.invocationCallOrder[0]).toBeLessThan(
      clearSpy.mock.invocationCallOrder[0],
    );
  });

  it("clears local state and navigates to /login?reason=logout_local_only when logout returns 500", async () => {
    resetStudioMockState({ signedIn: true });
    server.use(
      http.post("/api/v1/auth/logout", () =>
        HttpResponse.json(
          {
            type: "about:blank",
            title: "Internal Server Error",
            status: 500,
            detail: "Logout failed",
            code: "INTERNAL_ERROR",
            request_id: "req-logout-500",
          },
          { status: 500, headers: { "Content-Type": "application/problem+json" } },
        ),
      ),
    );
    const user = userEvent.setup();
    const queryClient = new QueryClient({
      defaultOptions: { queries: { retry: false } },
    });
    const cachedKey = ["studio", "projects", "list"] as const;
    queryClient.setQueryData(cachedKey, { items: ["p1"] });
    sessionStorage.setItem("sv-studio.intent-recovery.v1", '{"draft_id":"d1"}');

    render(
      <I18nProvider>
        <QueryClientProvider client={queryClient}>
          <MemoryRouter initialEntries={["/projects"]}>
            <AuthProvider>
              <LocationDisplay />
              <Routes>
                <Route path="/login" element={<LoginPage />} />
                <Route
                  path="/projects"
                  element={
                    <RequireAuth>
                      <AuthDriver />
                    </RequireAuth>
                  }
                />
              </Routes>
            </AuthProvider>
          </MemoryRouter>
        </QueryClientProvider>
      </I18nProvider>,
    );

    await waitFor(() => expect(screen.getByRole("button", { name: "logout" })).toBeVisible());
    await user.click(screen.getByRole("button", { name: "logout" }));

    await waitFor(() =>
      expect(screen.getByTestId("location")).toHaveTextContent(
        /^\/login\?reason=logout_local_only$/,
      ),
    );
    expect(screen.getByRole("alert")).toHaveTextContent("本机已退出并清除本地缓存");
    expect(queryClient.getQueryData(cachedKey)).toBeUndefined();
    expect(sessionStorage.getItem("sv-studio.intent-recovery.v1")).toBeNull();
  });

  it("redirects silently to /login when logout returns 401", async () => {
    resetStudioMockState({ signedIn: true });
    server.use(
      http.post("/api/v1/auth/logout", () =>
        HttpResponse.json(
          {
            type: "about:blank",
            title: "Unauthorized",
            status: 401,
            detail: "Already expired",
            code: "WEB_SESSION_EXPIRED",
            request_id: "req-logout-401",
          },
          { status: 401, headers: { "Content-Type": "application/problem+json" } },
        ),
      ),
    );
    const user = userEvent.setup();
    const queryClient = new QueryClient({
      defaultOptions: { queries: { retry: false } },
    });

    render(
      <I18nProvider>
        <QueryClientProvider client={queryClient}>
          <MemoryRouter initialEntries={["/projects"]}>
            <AuthProvider>
              <LocationDisplay />
              <Routes>
                <Route path="/login" element={<LoginPage />} />
                <Route
                  path="/projects"
                  element={
                    <RequireAuth>
                      <AuthDriver />
                    </RequireAuth>
                  }
                />
              </Routes>
            </AuthProvider>
          </MemoryRouter>
        </QueryClientProvider>
      </I18nProvider>,
    );

    await waitFor(() => expect(screen.getByRole("button", { name: "logout" })).toBeVisible());
    await user.click(screen.getByRole("button", { name: "logout" }));

    await waitFor(() => expect(screen.getByTestId("location")).toHaveTextContent(/^\/login$/));
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
  });
});
