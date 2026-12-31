import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import axe from "axe-core";
import { http, HttpResponse } from "msw";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { beforeEach, describe, expect, it } from "vitest";

import { AuthProvider } from "../../auth/AuthContext";
import { GlobalTaskProvider } from "../../../app/GlobalTaskContext";
import { useGlobalTasks } from "../../../app/useGlobalTasks";
import { clearCsrfToken } from "../../../api/http";
import { I18nProvider } from "../../../i18n/I18nContext";
import { resetStudioMockState } from "../../../mocks/handlers";
import { server } from "../../../mocks/server";
import { AccountPage } from "../AccountPage";

function SeedRunningTask() {
  const { upsertTask } = useGlobalTasks();
  return (
    <button
      type="button"
      onClick={() =>
        upsertTask({
          id: "running-1",
          projectId: "proj-1",
          title: "生成中任务",
          summary: "正在处理",
          status: "running",
        })
      }
    >
      seed-task
    </button>
  );
}

function renderAccount(options?: {
  locale?: "zh-CN" | "en-US";
  queryClient?: QueryClient;
  withTaskSeed?: boolean;
}) {
  const queryClient =
    options?.queryClient ??
    new QueryClient({
      defaultOptions: { queries: { retry: false } },
    });
  return {
    queryClient,
    ...render(
      <QueryClientProvider client={queryClient}>
        <I18nProvider initialLocale={options?.locale ?? "zh-CN"}>
          <MemoryRouter initialEntries={["/account"]}>
            <AuthProvider>
              <GlobalTaskProvider>
                {options?.withTaskSeed ? <SeedRunningTask /> : null}
                <Routes>
                  <Route path="/account" element={<AccountPage />} />
                  <Route path="/account/about" element={<div>About page</div>} />
                  <Route path="/login" element={<div data-testid="login-page">Login page</div>} />
                </Routes>
              </GlobalTaskProvider>
            </AuthProvider>
          </MemoryRouter>
        </I18nProvider>
      </QueryClientProvider>,
    ),
  };
}

describe("AccountPage", () => {
  beforeEach(() => {
    clearCsrfToken();
    resetStudioMockState({ signedIn: true });
  });

  it("renders read-only profile without internal user_id, lists workspaces with role labels, and passes axe", async () => {
    const { container } = renderAccount();

    expect((await screen.findAllByText("林晓")).length).toBeGreaterThanOrEqual(1);
    expect(screen.getByText("Northwind Home")).toBeInTheDocument();
    expect(screen.getAllByText("个人工作区").length).toBeGreaterThanOrEqual(1);
    expect(screen.getAllByText("所有者").length).toBeGreaterThanOrEqual(1);

    const text = container.textContent ?? "";
    expect(text).not.toMatch(/usr_|user_id/i);
    expect(text).not.toMatch(/租户|Tenant/);

    const results = await axe.run(container);
    expect(results.violations).toEqual([]);
  });

  it("clears non-auth query cache immediately when switching workspace", async () => {
    const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    queryClient.setQueryData(["studio", "assets", "tenant-a"], { items: ["OLD_TEAM_ITEM"] });
    queryClient.setQueryData(["studio", "billing", "balance", "tenant-a"], { available_credits: 9999 });

    const user = userEvent.setup();
    renderAccount({ queryClient });

    const switchBtn = await screen.findByRole("button", { name: "切换至此团队" });
    await user.click(switchBtn);

    await waitFor(() => {
      expect(queryClient.getQueryData(["studio", "assets", "tenant-a"])).toBeUndefined();
      expect(queryClient.getQueryData(["studio", "billing", "balance", "tenant-a"])).toBeUndefined();
    });
  });

  it("warns before switching when background tasks are running", async () => {
    const user = userEvent.setup();
    renderAccount({ withTaskSeed: true });

    await screen.findByText("Northwind Home");
    await user.click(screen.getByRole("button", { name: "seed-task" }));
    await user.click(screen.getByRole("button", { name: "切换至此团队" }));

    const dialog = await screen.findByRole("dialog", { name: "切换团队提醒" });
    expect(dialog).toHaveTextContent("切换后原团队任务仍在后台继续运行");
    await user.click(within(dialog).getByRole("button", { name: "取消" }));
    expect(screen.getByText("当前使用")).toBeInTheDocument();
  });

  it("handles switch 403 error, language toggle, and logout / sign-out all devices confirm", async () => {
    server.use(
      http.post("/api/v1/auth/tenants/switch", () =>
        HttpResponse.json(
          {
            type: "/problems/forbidden",
            title: "Forbidden",
            status: 403,
            detail: "Removed",
            code: "FORBIDDEN",
            request_id: "req-acc-403",
          },
          { status: 403 },
        ),
      ),
    );

    const user = userEvent.setup();
    renderAccount();

    await user.click(await screen.findByRole("button", { name: "切换至此团队" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("您已无权访问该团队");

    // Language toggle updates UI in-memory without touching localStorage
    await user.click(screen.getByRole("tab", { name: "English" }));
    expect(await screen.findByRole("heading", { name: "Account" })).toBeInTheDocument();

    // Sign out all devices dialog: cancel keeps signed in, confirm logs out
    await user.click(screen.getByRole("button", { name: "Sign out all devices" }));
    const confirmDialog = await screen.findByRole("dialog", { name: "Sign out of all devices" });
    await user.click(within(confirmDialog).getByRole("button", { name: "Cancel" }));
    expect(screen.getByRole("heading", { name: "Account" })).toBeInTheDocument();

    await user.click(screen.getByRole("button", { name: "Sign out all devices" }));
    const confirmDialog2 = await screen.findByRole("dialog", { name: "Sign out of all devices" });
    await user.click(within(confirmDialog2).getByRole("button", { name: "Sign out all" }));
    await waitFor(() => {
      expect(screen.getByTestId("login-page")).toBeInTheDocument();
    });
  });

  it("navigates away from /account to /login on single-device sign out", async () => {
    const user = userEvent.setup();
    renderAccount();

    expect(await screen.findByRole("heading", { name: "账户" })).toBeInTheDocument();
    await user.click(await screen.findByRole("button", { name: "退出当前设备" }));
    await waitFor(() => {
      expect(screen.getByTestId("login-page")).toBeInTheDocument();
    });
    expect(screen.queryByRole("heading", { name: "账户" })).not.toBeInTheDocument();
  });

  it("renders empty workspaces edge case and 403 state", async () => {
    server.use(
      http.get("/api/v1/auth/session", () =>
        HttpResponse.json({
          user_id: "u1",
          display_name: "Demo",
          email_masked: "d***@example.com",
          active_tenant: {
            tenant_id: "t1",
            name: "Demo",
            kind: "personal",
            role: "owner",
          },
          tenants: [],
          expires_at: "2026-12-31T00:00:00Z",
        }),
      ),
    );
    const { unmount } = renderAccount();
    expect(await screen.findByText("未找到可用团队")).toBeInTheDocument();
    unmount();

    server.use(
      http.get("/api/v1/auth/session", () =>
        HttpResponse.json(
          {
            type: "/problems/forbidden",
            title: "Forbidden",
            status: 403,
            detail: "Denied",
            code: "FORBIDDEN",
            request_id: "req-acc-s-403",
          },
          { status: 403 },
        ),
      ),
    );
    renderAccount();
    expect(await screen.findByText("无权访问账户页面")).toBeInTheDocument();
  });
});
