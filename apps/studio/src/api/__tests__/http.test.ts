import { http, HttpResponse } from "msw";
import { describe, expect, it, vi } from "vitest";

import {
  ApiForbiddenEndpointError,
  ApiForbiddenHeaderError,
  ApiProblem,
  clearCsrfToken,
  isAbortError,
  registerUnauthorizedHandler,
  request,
} from "../http";
import { resetStudioMockState } from "../../mocks/handlers";
import { server } from "../../mocks/server";

describe("Studio HTTP layer", () => {
  it("attaches X-CSRF-Token and credentials:same-origin on mutating requests without Authorization or desktop version headers", async () => {
    resetStudioMockState({ signedIn: true });
    let capturedHeaders: Headers | null = null;
    let capturedCredentials: RequestCredentials | undefined;

    const origFetch = globalThis.fetch;
    const spy = vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
      const url = typeof input === "string" ? input : input instanceof URL ? input.toString() : input.url;
      if (url.endsWith("/api/v1/auth/tenants/switch")) {
        capturedHeaders = new Headers(init?.headers);
        capturedCredentials = init?.credentials;
      }
      return origFetch(input, init);
    });

    try {
      await request("/api/v1/auth/tenants/switch", {
        method: "POST",
        body: JSON.stringify({ tenant_id: "11111111-1111-4111-8111-111111111102" }),
      });
    } finally {
      spy.mockRestore();
    }

    expect(capturedCredentials).toBe("same-origin");
    expect(capturedHeaders).not.toBeNull();
    expect(capturedHeaders!.get("X-CSRF-Token")).toMatch(/^csrf_/);
    expect(capturedHeaders!.has("Authorization")).toBe(false);
    expect(capturedHeaders!.has("X-Sage-Desktop-Version")).toBe(false);
    expect(capturedHeaders!.has("X-Sage-Contract-Epoch")).toBe(false);
  });

  it.each([
    "WEB_SESSION_REQUIRED",
    "desktop-bearer-required",
    "WEB_SESSION_EXPIRED",
    "WEB_SESSION_REVOKED",
  ])("triggers unauthorized handler on ANY 401 code (%s)", async (code) => {
    const onUnauthorized = vi.fn();
    registerUnauthorizedHandler(onUnauthorized);
    server.use(
      http.get("/api/v1/studio/products", () =>
        HttpResponse.json(
          {
            type: "/problems/auth",
            title: "Auth failed",
            status: 401,
            detail: "Please sign in",
            code,
            request_id: "req-401-test",
          },
          { status: 401, headers: { "Content-Type": "application/problem+json" } },
        ),
      ),
    );

    await expect(request("/api/v1/studio/products")).rejects.toBeInstanceOf(ApiProblem);
    expect(onUnauthorized).toHaveBeenCalledTimes(1);
    expect(onUnauthorized).toHaveBeenCalledWith(expect.objectContaining({ status: 401, code }));
  });

  it("refreshes CSRF token and retries exactly once on 403 CSRF_TOKEN_INVALID", async () => {
    let csrfCalls = 0;
    let mutateCalls = 0;
    const seenTokens: string[] = [];
    clearCsrfToken();

    server.use(
      http.get("/api/v1/auth/csrf", () => {
        csrfCalls += 1;
        return HttpResponse.json({
          csrf_token: `fresh_token_${csrfCalls}`,
          header_name: "X-CSRF-Token",
          expires_at: "2026-12-30T00:00:00Z",
        });
      }),
      http.post("/api/v1/studio/intents", ({ request: req }) => {
        mutateCalls += 1;
        seenTokens.push(req.headers.get("X-CSRF-Token") ?? "");
        if (mutateCalls === 1) {
          return HttpResponse.json(
            {
              type: "/problems/csrf-token-invalid",
              title: "CSRF invalid",
              status: 403,
              detail: "Invalid CSRF token",
              code: "CSRF_TOKEN_INVALID",
              request_id: "req-csrf-1",
            },
            { status: 403, headers: { "Content-Type": "application/problem+json" } },
          );
        }
        return HttpResponse.json({ ok: true }, { status: 201 });
      }),
    );

    const res = await request<{ ok: boolean }>("/api/v1/studio/intents", {
      method: "POST",
      body: JSON.stringify({ intent_kind: "idea_text" }),
    });

    expect(res).toEqual({ ok: true });
    expect(csrfCalls).toBe(2);
    expect(mutateCalls).toBe(2);
    expect(seenTokens).toEqual(["fresh_token_1", "fresh_token_2"]);
  });

  it("stops retrying after one CSRF refresh if the retry also fails with 403", async () => {
    let mutateCalls = 0;
    server.use(
      http.get("/api/v1/auth/csrf", () =>
        HttpResponse.json({
          csrf_token: "still_bad_token",
          header_name: "X-CSRF-Token",
          expires_at: "2026-12-30T00:00:00Z",
        }),
      ),
      http.post("/api/v1/studio/intents", () => {
        mutateCalls += 1;
        return HttpResponse.json(
          {
            type: "/problems/csrf-token-invalid",
            title: "CSRF invalid",
            status: 403,
            detail: "Invalid CSRF token",
            code: "CSRF_TOKEN_INVALID",
            request_id: "req-csrf-fail",
          },
          { status: 403, headers: { "Content-Type": "application/problem+json" } },
        );
      }),
    );

    await expect(
      request("/api/v1/studio/intents", { method: "POST", body: JSON.stringify({}) }),
    ).rejects.toBeInstanceOf(ApiProblem);
    expect(mutateCalls).toBe(2);
  });

  it("rejects Authorization header, /api/desktop/v1, /mcp/v1, and cross-origin URLs before fetch", async () => {
    const spy = vi.spyOn(globalThis, "fetch");
    try {
      await expect(
        request("/api/v1/studio/products", {
          headers: { Authorization: "Bearer forbidden-token" },
        }),
      ).rejects.toBeInstanceOf(ApiForbiddenHeaderError);

      await expect(request("/api/desktop/v1/products")).rejects.toBeInstanceOf(
        ApiForbiddenEndpointError,
      );
      await expect(request("/mcp/v1")).rejects.toBeInstanceOf(ApiForbiddenEndpointError);
      await expect(request("/mcp/v1/tools")).rejects.toBeInstanceOf(ApiForbiddenEndpointError);
      await expect(request("https://evil.example/api/v1/auth/session")).rejects.toBeInstanceOf(
        ApiForbiddenEndpointError,
      );

      expect(spy).not.toHaveBeenCalled();
    } finally {
      spy.mockRestore();
    }
  });

  it("parses Retry-After header and preserves abort errors", async () => {
    server.use(
      http.get("/api/v1/studio/metadata", () =>
        HttpResponse.json(
          {
            type: "/problems/rate-limited",
            title: "Rate limited",
            status: 429,
            detail: "Slow down",
            code: "RATE_LIMITED",
            request_id: "req-429",
          },
          { status: 429, headers: { "Retry-After": "12" } },
        ),
      ),
    );

    let caught: unknown;
    try {
      await request("/api/v1/studio/metadata");
    } catch (err) {
      caught = err;
    }
    expect(caught).toBeInstanceOf(ApiProblem);
    expect((caught as ApiProblem).problem.retry_after_seconds).toBe(12);

    const controller = new AbortController();
    controller.abort();
    let abortErr: unknown;
    try {
      await request("/api/v1/studio/metadata", { signal: controller.signal });
    } catch (err) {
      abortErr = err;
    }
    expect(isAbortError(abortErr)).toBe(true);
  });
});
