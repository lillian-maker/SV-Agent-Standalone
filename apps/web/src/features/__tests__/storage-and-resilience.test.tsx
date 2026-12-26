import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { http, HttpResponse } from "msw";
import { useState } from "react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { QueryClientProvider } from "@tanstack/react-query";
import { MemoryRouter } from "react-router-dom";

import { AppRoutes } from "../../App";
import { api } from "../../api/client";
import { ErrorBoundary } from "../../components/ErrorBoundary";
import { installGlobalErrorHandlers } from "../../globalErrorHandlers";
import { createAppQueryClient } from "../../queryClient";
import { TestApp } from "../../test/TestApp";
import { server } from "../../test/server";
import { clearAccessToken, clearUnauthorized, setAccessToken } from "../auth/accessGuard";
import {
  generateClientId,
  resetStorageDegradedForTests,
} from "../operationRecovery";

const ORIGINAL_SESSION_STORAGE = Object.getOwnPropertyDescriptor(
  window,
  "sessionStorage",
);

function restoreSessionStorage() {
  if (ORIGINAL_SESSION_STORAGE) {
    Object.defineProperty(window, "sessionStorage", ORIGINAL_SESSION_STORAGE);
  }
}

afterEach(() => {
  restoreSessionStorage();
  clearAccessToken();
  clearUnauthorized();
  resetStorageDegradedForTests();
  vi.unstubAllEnvs();
  vi.restoreAllMocks();
});

function blockSessionStorageGetter() {
  Object.defineProperty(window, "sessionStorage", {
    configurable: true,
    get() {
      throw new DOMException("Storage disabled", "SecurityError");
    },
  });
}

function blockSessionStorageMethods() {
  const denied: Storage = {
    length: 0,
    clear() {
      throw new DOMException("Denied", "SecurityError");
    },
    getItem() {
      throw new DOMException("Denied", "SecurityError");
    },
    key() {
      return null;
    },
    removeItem() {
      throw new DOMException("Denied", "SecurityError");
    },
    setItem() {
      throw new DOMException("Quota exceeded", "QuotaExceededError");
    },
  };
  Object.defineProperty(window, "sessionStorage", {
    configurable: true,
    value: denied,
  });
}

describe("fail-soft storage and degradation banner", () => {
  it("renders SettingsPage, ScriptPage, and TaskInboxPage when sessionStorage getter throws", async () => {
    blockSessionStorageGetter();
    server.use(
      http.get("/api/desktop/v1/settings/providers", () =>
        HttpResponse.json({
          providers: [],
          encryption_configured: true,
          write_protected: true,
          write_access_mode: "oidc_governance",
          can_write_settings: true,
          paid_calls_enabled: true,
          paid_calls_source: "env",
          live_charge_enabled: false,
          setup_wizard: {
            requirements: [],
            scenes: [],
            fast_mode_ready: false,
            all_scenes_ready: false,
            ready_for_first_project: false,
          },
        }),
      ),
      http.get("/api/desktop/v1/billing/projects-usage", () =>
        HttpResponse.json({
          month: "2026-12",
          current_month: "2026-12",
          previous_month: "2026-11",
          period_timezone: "UTC",
          currency: "CNY",
          live_charge_enabled: false,
          total_credits_reserved_active: 0,
          total_credits_settled: 0,
          total_credits_released: 0,
          total_estimated_cost_cny: "0.000000",
          projects: [],
        }),
      ),
      http.get("/api/desktop/v1/billing/summary", () =>
        HttpResponse.json({
          month: "2026-12",
          ready: 0,
          currency: "CNY",
          total: null,
          products: [],
          source: "tencent_billing",
          attention: "Monthly product totals.",
        }),
      ),
      http.get("/api/desktop/v1/tasks", () =>
        HttpResponse.json({
          schema_version: "sv-task-inbox/v1",
          authority: "postgresql",
          items: [],
          truncated: false,
        }),
      ),
    );

    const user = userEvent.setup();
    const view1 = render(<TestApp initialEntries={["/settings/providers"]} />);
    expect(await screen.findByRole("heading", { name: "API Key 设置" })).toBeVisible();
    expect(
      screen.getByText(/当前环境无法访问浏览器本地存储/),
    ).toBeVisible();
    await user.click(screen.getByRole("button", { name: "知道了" }));
    expect(
      screen.queryByText(/当前环境无法访问浏览器本地存储/),
    ).not.toBeInTheDocument();
    view1.unmount();

    resetStorageDegradedForTests();
    const view2 = render(<TestApp initialEntries={["/tasks"]} />);
    expect(await screen.findByRole("heading", { name: "Task 与决定收件箱" })).toBeVisible();
    expect(
      screen.getByText(/当前环境无法访问浏览器本地存储/),
    ).toBeVisible();
    view2.unmount();

    resetStorageDegradedForTests();
    const view3 = render(<TestApp initialEntries={["/scripts/script-1"]} />);
    expect(await screen.findByRole("heading", { name: "结构化脚本" })).toBeVisible();
    expect(
      screen.getByText(/当前环境无法访问浏览器本地存储/),
    ).toBeVisible();
    view3.unmount();

    resetStorageDegradedForTests();
    const view4 = render(<TestApp initialEntries={["/billing"]} />);
    expect(await screen.findByRole("heading", { name: "账单对账" })).toBeVisible();
    expect(
      screen.getByText(/当前环境无法访问浏览器本地存储/),
    ).toBeVisible();
    view4.unmount();
  });

  it("handles QuotaExceededError / SecurityError on sessionStorage methods fail-soft", async () => {
    blockSessionStorageMethods();
    server.use(
      http.get("/api/desktop/v1/settings/providers", () =>
        HttpResponse.json({
          providers: [],
          encryption_configured: true,
          write_protected: true,
          write_access_mode: "settings_token_required",
          can_write_settings: true,
          paid_calls_enabled: true,
          paid_calls_source: "env",
          live_charge_enabled: false,
          setup_wizard: {
            requirements: [],
            scenes: [],
            fast_mode_ready: false,
            all_scenes_ready: false,
            ready_for_first_project: false,
          },
        }),
      ),
    );

    const user = userEvent.setup();
    render(<TestApp initialEntries={["/settings/providers"]} />);
    const input = await screen.findByLabelText(/^设置写入令牌/);
    await user.type(input, "temp-token");
    expect(input).toHaveValue("temp-token");
    expect(
      screen.getByText(/当前环境无法访问浏览器本地存储/),
    ).toBeVisible();
  });

  it("generates a UUID even when crypto.randomUUID is unavailable or throws", () => {
    const originalCrypto = globalThis.crypto;
    Object.defineProperty(globalThis, "crypto", {
      configurable: true,
      value: {
        getRandomValues: (array: Uint8Array) => {
          for (let i = 0; i < array.length; i += 1) array[i] = i + 1;
          return array;
        },
        randomUUID: () => {
          throw new Error("not allowed");
        },
      },
    });
    try {
      const id = generateClientId();
      expect(id).toMatch(
        /^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/,
      );
    } finally {
      Object.defineProperty(globalThis, "crypto", {
        configurable: true,
        value: originalCrypto,
      });
    }
  });
});

describe("ErrorBoundary and global rejection handler", () => {
  it("renders a recoverable error page when a child component throws and resets cleanly", () => {
    const consoleSpy = vi.spyOn(console, "error").mockImplementation(() => {});
    function FlakyChild({ shouldThrow }: { shouldThrow: boolean }) {
      if (shouldThrow) throw new Error("boom");
      return <div>Recovered content</div>;
    }
    function Wrapper() {
      const [shouldThrow, setShouldThrow] = useState(true);
      return (
        <div>
          <button type="button" onClick={() => setShouldThrow(false)}>
            fix
          </button>
          <ErrorBoundary>
            <FlakyChild shouldThrow={shouldThrow} />
          </ErrorBoundary>
        </div>
      );
    }

    render(<Wrapper />);
    expect(screen.getByRole("heading", { name: "页面发生意外错误" })).toBeVisible();
    expect(screen.getByRole("button", { name: "重试当前视图" })).toBeVisible();

    fireEvent.click(screen.getByRole("button", { name: "fix" }));
    fireEvent.click(screen.getByRole("button", { name: "重试当前视图" }));
    expect(screen.getByText("Recovered content")).toBeVisible();
    expect(consoleSpy).toHaveBeenCalled();
  });

  it("prevents default on unhandledrejection and logs a bounded message", () => {
    const consoleSpy = vi.spyOn(console, "error").mockImplementation(() => {});
    const target = new EventTarget() as unknown as Window;
    const uninstall = installGlobalErrorHandlers(target);
    const event = new Event("unhandledrejection", { cancelable: true }) as PromiseRejectionEvent;
    Object.defineProperty(event, "reason", {
      value: new Error("async boom"),
    });

    target.dispatchEvent(event);

    expect(event.defaultPrevented).toBe(true);
    expect(consoleSpy).toHaveBeenCalledWith(
      "Unhandled promise rejection",
      "Error: async boom",
    );
    uninstall();
  });
});

describe("QueryClient retry policy", () => {
  it("does not retry 4xx responses (404, 422)", async () => {
    let calls404 = 0;
    let calls422 = 0;
    server.use(
      http.get("/api/desktop/v1/products/missing-404", () => {
        calls404 += 1;
        return HttpResponse.json(
          { type: "about:blank", title: "Not Found", status: 404, detail: "missing", code: "PRODUCT_NOT_FOUND", request_id: "r1" },
          { status: 404 },
        );
      }),
      http.get("/api/desktop/v1/products/invalid-422", () => {
        calls422 += 1;
        return HttpResponse.json(
          { type: "about:blank", title: "Invalid", status: 422, detail: "invalid", code: "INVALID_INPUT", request_id: "r2" },
          { status: 422 },
        );
      }),
    );

    const client = createAppQueryClient();
    await expect(
      client.fetchQuery({ queryKey: ["p404"], queryFn: () => api.getProduct("missing-404") }),
    ).rejects.toThrow();
    await expect(
      client.fetchQuery({ queryKey: ["p422"], queryFn: () => api.getProduct("invalid-422") }),
    ).rejects.toThrow();

    expect(calls404).toBe(1);
    expect(calls422).toBe(1);
  });

  it("retries 503 and network errors once", async () => {
    let calls503 = 0;
    let callsNet = 0;
    server.use(
      http.get("/api/desktop/v1/products/err-503", () => {
        calls503 += 1;
        return HttpResponse.json(
          { type: "about:blank", title: "Unavailable", status: 503, detail: "down", code: "SERVICE_UNAVAILABLE", request_id: "r3" },
          { status: 503 },
        );
      }),
      http.get("/api/desktop/v1/products/err-net", () => {
        callsNet += 1;
        return HttpResponse.error();
      }),
    );

    const client = createAppQueryClient();
    await expect(
      client.fetchQuery({ queryKey: ["p503"], queryFn: () => api.getProduct("err-503") }),
    ).rejects.toThrow();
    await expect(
      client.fetchQuery({ queryKey: ["pnet"], queryFn: () => api.getProduct("err-net") }),
    ).rejects.toThrow();

    await waitFor(() => expect(calls503).toBe(2));
    expect(callsNet).toBe(2);
  });
});

describe("legacy factory link toggle (SUP-007)", () => {
  it("hides the legacy link by default and shows it when enabled", async () => {
    server.use(
      http.get("/api/desktop/v1/video-scenes", () => HttpResponse.json([])),
      http.get("/api/desktop/v1/video-projects", () => HttpResponse.json([])),
    );
    const defaultRender = render(<TestApp initialEntries={["/video-projects"]} />);
    await screen.findByRole("heading", { name: "视频创作场景" });
    expect(screen.queryByRole("link", { name: "短视频工厂" })).not.toBeInTheDocument();
    defaultRender.unmount();

    vi.stubEnv("VITE_SHOW_LEGACY_FACTORY_LINK", "true");
    render(<TestApp initialEntries={["/video-projects"]} />);
    await screen.findByRole("heading", { name: "视频创作场景" });
    expect(screen.getByRole("link", { name: "短视频工厂" })).toHaveAttribute("href", "/");
  });
});

describe("M1-5 x M1-1 auth & resilience integration", () => {
  it("sends Authorization Bearer through the shared transport for duplicate, brief, and fact APIs", async () => {
    const seen: Record<string, string | null> = {};
    setAccessToken("shared-token");
    server.use(
      http.post("/api/desktop/v1/video-projects/p1/duplicate", ({ request }) => {
        seen.duplicate = request.headers.get("authorization");
        return HttpResponse.json({ id: "p2" }, { status: 201 });
      }),
      http.patch("/api/desktop/v1/video-projects/p1/brief", ({ request }) => {
        seen.brief = request.headers.get("authorization");
        return HttpResponse.json({ id: "p1" });
      }),
      http.post("/api/desktop/v1/products/prod-1/facts", ({ request }) => {
        seen.fact = request.headers.get("authorization");
        return HttpResponse.json({ id: "fact-1" }, { status: 201 });
      }),
    );

    await api.duplicateVideoProject("p1");
    await api.updateVideoProjectBrief("p1", { brief: { prompt: "updated" } });
    await api.createFact("prod-1", {
      claim_type: "feature",
      claim: "BPA-free",
      value: { text: "BPA-free" },
      evidence_excerpt: "label",
    });

    expect(seen).toEqual({
      duplicate: "Bearer shared-token",
      brief: "Bearer shared-token",
      fact: "Bearer shared-token",
    });
  });

  it("keeps access token usable in memory and shows StorageDegradedBanner when sessionStorage throws", async () => {
    Object.defineProperty(window, "sessionStorage", {
      configurable: true,
      get() {
        throw new DOMException("Blocked", "SecurityError");
      },
    });
    let seenToken: string | null = null;
    server.use(
      http.get("/api/desktop/v1/products", ({ request }) => {
        seenToken = request.headers.get("authorization");
        return HttpResponse.json([]);
      }),
    );

    setAccessToken("memory-fallback-token");
    render(<TestApp initialEntries={["/products"]} />);

    await waitFor(() => expect(seenToken).toBe("Bearer memory-fallback-token"));
    expect(
      await screen.findByText(/当前环境无法访问浏览器本地存储/),
    ).toBeVisible();
  });

  it("shows AccessTokenGate without retrying or triggering ErrorBoundary/unhandledrejection on 401", async () => {
    let calls401 = 0;
    const unhandled = vi.fn();
    window.addEventListener("unhandledrejection", unhandled);
    const uninstall = installGlobalErrorHandlers();
    server.use(
      http.get("/api/desktop/v1/products", () => {
        calls401 += 1;
        return HttpResponse.json(
          {
            type: "about:blank",
            title: "Authentication required",
            status: 401,
            detail: "Token required",
            code: "ACCESS_TOKEN_REQUIRED",
            request_id: "r-401",
          },
          { status: 401, headers: { "Content-Type": "application/problem+json" } },
        );
      }),
    );

    try {
      const client = createAppQueryClient();
      render(
        <ErrorBoundary>
          <QueryClientProvider client={client}>
            <MemoryRouter initialEntries={["/products"]}>
              <AppRoutes />
            </MemoryRouter>
          </QueryClientProvider>
        </ErrorBoundary>,
      );

      expect(await screen.findByText("需要访问凭据才能继续")).toBeVisible();
      expect(screen.queryByText(/页面遇到未预期错误/)).toBeNull();
      await waitFor(() => expect(calls401).toBe(1));
      expect(unhandled).not.toHaveBeenCalled();
    } finally {
      uninstall();
      window.removeEventListener("unhandledrejection", unhandled);
    }
  });
});
