import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { http, HttpResponse } from "msw";
import { afterEach, describe, expect, it, vi } from "vitest";

import { apiUrl, desktopApiUrl } from "../../../api/client";
import { TestApp } from "../../../test/TestApp";
import { server } from "../../../test/server";
import {
  clearAccessToken,
  clearBillingAccountId,
  clearUnauthorized,
  setAccessToken,
  setBillingAccountId,
} from "../accessGuard";
import { registerAuthTokenProvider, resetAuthTokenProvider } from "../tokenProvider";

const TEST_BILLING_ID = "22222222-2222-4222-8222-222222222222";

afterEach(() => {
  resetAuthTokenProvider();
  clearAccessToken();
  clearBillingAccountId();
  clearUnauthorized();
  vi.restoreAllMocks();
});

describe("access guard", () => {
  it("injects Authorization Bearer, X-Billing-Account, and version headers at the single client point", async () => {
    let seenAuth: string | null = null;
    let seenBilling: string | null = null;
    let seenDesktopVersion: string | null = null;
    let seenContractEpoch: string | null = null;

    setAccessToken("demo-bearer-token");
    setBillingAccountId(TEST_BILLING_ID);
    server.use(
      http.get("/api/desktop/v1/products", ({ request }) => {
        seenAuth = request.headers.get("authorization");
        seenBilling = request.headers.get("x-billing-account");
        seenDesktopVersion = request.headers.get("x-sage-desktop-version");
        seenContractEpoch = request.headers.get("x-sage-contract-epoch");
        return HttpResponse.json([]);
      }),
    );

    render(<TestApp initialEntries={["/products"]} />);

    await waitFor(() => expect(seenAuth).toBe("Bearer demo-bearer-token"));
    expect(seenBilling).toBe(TEST_BILLING_ID);
    expect(seenDesktopVersion).toBe("0.2.11");
    expect(seenContractEpoch).toBe("1.4");
  });

  it("never reads bearer tokens from URL query string or hash", async () => {
    let seenAuth: string | null = null;
    server.use(
      http.get("/api/desktop/v1/products", ({ request }) => {
        seenAuth = request.headers.get("authorization");
        return HttpResponse.json([]);
      }),
    );

    render(
      <TestApp
        initialEntries={["/products?token=url-secret&access_token=url-secret#token=hash-secret"]}
      />,
    );

    await waitFor(() => expect(seenAuth).toBeNull());
  });

  it("supports an embedded sage_shell in-memory AuthTokenProvider", async () => {
    let seenAuth: string | null = null;
    let seenBilling: string | null = null;
    registerAuthTokenProvider({
      mode: "sage_shell",
      getSession: () => ({
        accessToken: "shell-memory-jwt",
        billingAccountId: TEST_BILLING_ID,
        desktopVersion: "0.3.0",
        contractEpoch: "1.4",
      }),
    });
    server.use(
      http.get("/api/desktop/v1/products", ({ request }) => {
        seenAuth = request.headers.get("authorization");
        seenBilling = request.headers.get("x-billing-account");
        return HttpResponse.json([]);
      }),
    );

    render(<TestApp initialEntries={["/products"]} />);

    await waitFor(() => expect(seenAuth).toBe("Bearer shell-memory-jwt"));
    expect(seenBilling).toBe(TEST_BILLING_ID);
  });

  it("shows a Chinese prompt on 401 and retries after entering Bearer token and billing account", async () => {
    const seenAuths: Array<string | null> = [];
    server.use(
      http.get("/api/desktop/v1/products", ({ request }) => {
        const auth = request.headers.get("authorization");
        seenAuths.push(auth);
        if (auth !== "Bearer valid-bearer") {
          return HttpResponse.json(
            {
              type: "about:blank",
              title: "Bearer token required",
              status: 401,
              detail: "Authorization: Bearer <jwt> is required.",
              code: auth ? "desktop-token-signature-invalid" : "desktop-bearer-required",
              request_id: "req-401",
            },
            { status: 401, headers: { "Content-Type": "application/problem+json" } },
          );
        }
        return HttpResponse.json([]);
      }),
    );

    const user = userEvent.setup();
    render(<TestApp initialEntries={["/products"]} />);

    expect(await screen.findByText("需要访问凭据才能继续")).toBeVisible();
    await user.type(screen.getByLabelText("访问凭据"), "valid-bearer");
    await user.type(screen.getByLabelText("计费账户 UUID"), TEST_BILLING_ID);
    await user.click(screen.getByRole("button", { name: "保存并重试" }));

    await waitFor(() => expect(seenAuths).toContain("Bearer valid-bearer"));
    await waitFor(() => expect(screen.queryByText("需要访问凭据才能继续")).toBeNull());
  });

  it("clears token and shows permanent deletion message on 401 desktop-token-revoked account_deleted", async () => {
    setAccessToken("revoked-jwt");
    server.use(
      http.get("/api/desktop/v1/products", () =>
        HttpResponse.json(
          {
            type: "about:blank",
            title: "Token revoked",
            status: 401,
            detail: "Account deleted.",
            code: "desktop-token-revoked",
            reason: "account_deleted",
            request_id: "req-del",
          },
          { status: 401, headers: { "Content-Type": "application/problem+json" } },
        ),
      ),
    );

    render(<TestApp initialEntries={["/products"]} />);

    expect(await screen.findByText("账号已注销，令牌已永久失效")).toBeVisible();
    expect(window.sessionStorage.getItem("product-video-workbench.bearer-token")).toBeNull();
  });

  it("parses Soul RefusedEnvelope with X-Sage-Auth-Reason header on /api/desktop/v1/*", async () => {
    setAccessToken("revoked-jwt");
    server.use(
      http.get("/api/desktop/v1/products", () =>
        HttpResponse.json(
          {
            state: "refused",
            code: "desktop-token-revoked",
          },
          {
            status: 401,
            headers: {
              "Content-Type": "application/json",
              "X-Sage-Auth-Reason": "account_deleted",
              "X-Request-Id": "req-soul-refused",
            },
          },
        ),
      ),
    );

    render(<TestApp initialEntries={["/products"]} />);

    expect(await screen.findByText("账号已注销，令牌已永久失效")).toBeVisible();
    expect(window.sessionStorage.getItem("product-video-workbench.bearer-token")).toBeNull();
  });

  it("parses Soul ErrorEnvelope on /api/desktop/v1/*", async () => {
    setAccessToken("still-valid-jwt");
    server.use(
      http.get("/api/desktop/v1/products", () =>
        HttpResponse.json(
          {
            error: {
              code: "HOST_VERSION_UNSUPPORTED",
              message: "请升级桌面应用到最新版本后继续使用。",
              reason_code: "HOST_VERSION_UNSUPPORTED",
            },
            request_id: "req-soul-426",
          },
          {
            status: 426,
            headers: { "Content-Type": "application/json" },
          },
        ),
      ),
    );

    render(<TestApp initialEntries={["/products"]} />);

    expect(await screen.findByText(/当前客户端版本过低，请升级后继续/)).toBeVisible();
    expect(screen.getByText("HOST_VERSION_UNSUPPORTED")).toBeVisible();
    expect(window.sessionStorage.getItem("product-video-workbench.bearer-token")).toBe("still-valid-jwt");
  });

  it("shows non-destructive guidance on 403 without clearing valid token", async () => {
    setAccessToken("still-valid-jwt");
    server.use(
      http.get("/api/desktop/v1/products", () =>
        HttpResponse.json(
          {
            type: "about:blank",
            title: "Scope denied",
            status: 403,
            detail: "Missing scope.",
            code: "desktop-token-scope-denied",
            request_id: "req-403",
          },
          { status: 403, headers: { "Content-Type": "application/problem+json" } },
        ),
      ),
    );

    render(<TestApp initialEntries={["/products"]} />);

    expect(await screen.findByText("当前令牌权限范围不足（403）")).toBeVisible();
    expect(window.sessionStorage.getItem("product-video-workbench.bearer-token")).toBe("still-valid-jwt");
  });

  it("shows upgrade banner on 426 without retrying or clearing token", async () => {
    let calls = 0;
    setAccessToken("valid-jwt");
    server.use(
      http.get("/api/desktop/v1/products", () => {
        calls += 1;
        return HttpResponse.json(
          {
            type: "about:blank",
            title: "Host version unsupported",
            status: 426,
            detail: "Upgrade required.",
            code: "HOST_VERSION_UNSUPPORTED",
            request_id: "req-426",
          },
          { status: 426, headers: { "Content-Type": "application/problem+json" } },
        );
      }),
    );

    render(<TestApp initialEntries={["/products"]} />);

    expect(await screen.findByText("当前客户端版本过低，请升级后继续")).toBeVisible();
    expect(calls).toBe(1);
    expect(window.sessionStorage.getItem("product-video-workbench.bearer-token")).toBe("valid-jwt");
  });

  it("falls back to memory storage when sessionStorage throws SecurityError", async () => {
    vi.spyOn(Storage.prototype, "getItem").mockImplementation(() => {
      throw new DOMException("Storage denied", "SecurityError");
    });
    vi.spyOn(Storage.prototype, "setItem").mockImplementation(() => {
      throw new DOMException("Storage denied", "SecurityError");
    });
    let seenAuth: string | null = null;
    server.use(
      http.get("/api/desktop/v1/products", ({ request }) => {
        seenAuth = request.headers.get("authorization");
        return HttpResponse.json([]);
      }),
    );

    setAccessToken("memory-only-token");
    render(<TestApp initialEntries={["/products"]} />);

    await waitFor(() => expect(seenAuth).toBe("Bearer memory-only-token"));
  });

  it("rewrites API calls to /api/desktop/v1 while keeping direct media URLs on /api/v1 (DEC-M2-15)", () => {
    expect(desktopApiUrl("/api/v1/products")).toBe("/api/desktop/v1/products");
    expect(desktopApiUrl("/api/v1/products", "/console/api")).toBe(
      "/console/api/desktop/v1/products",
    );
    expect(desktopApiUrl("/api/v1")).toBe("/api/desktop/v1");
    expect(apiUrl("/api/v1/video-projects/p1/artifact")).toBe(
      "/api/v1/video-projects/p1/artifact",
    );
    expect(apiUrl("/api/v1/scripts/s1/versions/v1/export")).toBe(
      "/api/v1/scripts/s1/versions/v1/export",
    );
  });
});
