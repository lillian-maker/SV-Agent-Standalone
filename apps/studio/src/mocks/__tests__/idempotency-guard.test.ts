import { http, HttpResponse } from "msw";
import { afterEach, beforeEach, describe, expect, it } from "vitest";

import { resetStudioMockState } from "../handlers";
import { server } from "../server";

describe("Q5-B mock handlers Idempotency-Key guard", () => {
  beforeEach(() => {
    resetStudioMockState({ signedIn: true });
  });

  afterEach(() => {
    server.resetHandlers();
  });

  async function csrfHeader(): Promise<string> {
    const res = await fetch("/api/v1/auth/csrf");
    const json = (await res.json()) as { csrf_token: string };
    return json.csrf_token;
  }

  it("rejects missing Idempotency-Key with 422 REQUEST_VALIDATION_FAILED on FastAPI routes", async () => {
    const csrf = await csrfHeader();
    const cases: Array<{ url: string; body?: Record<string, unknown> }> = [
      {
        url: "/api/v1/products/33333333-3333-4333-8333-333333333301/fact-translations/generate",
        body: { target_locale: "en-US" },
      },
      {
        url: "/api/v1/products/33333333-3333-4333-8333-333333333301/fact-translations/77777777-7777-4777-8777-777777777701/confirm",
        body: { decision: "confirm" },
      },
      {
        url: "/api/v1/studio/video-projects/22222222-2222-4222-8222-222222222201/derive-locales",
        body: { target_locale: "en-US", target_region: "US", voice_asset_id: "vc-1" },
      },
      {
        url: "/api/v1/video-projects/22222222-2222-4222-8222-222222222201/shots/generate-all",
      },
      {
        url: "/api/v1/video-projects/22222222-2222-4222-8222-222222222201/shots/s-1/generate",
      },
      {
        url: "/api/v1/video-projects/22222222-2222-4222-8222-222222222201/shots/s-1/regenerate",
      },
      {
        url: "/api/v1/video-projects/22222222-2222-4222-8222-222222222201/assemble",
        body: {},
      },
      {
        url: "/api/v1/studio/storyboard-generations",
        body: { product_id: "33333333-3333-4333-8333-333333333301" },
      },
      {
        url: "/api/v1/storyboards/sb-1/approval-events",
        body: { decision: "approved" },
      },
      {
        url: "/api/v1/studio/video-projects",
        body: { title: "Demo" },
      },
    ];

    for (const c of cases) {
      const res = await fetch(c.url, {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
          "X-CSRF-Token": csrf,
        },
        body: JSON.stringify(c.body ?? {}),
      });
      expect(res.status, `${c.url} status`).toBe(422);
      const data = (await res.json()) as { code: string };
      expect(data.code, `${c.url} code`).toBe("REQUEST_VALIDATION_FAILED");
    }
  });

  it("rejects missing Idempotency-Key with 400 INVALID_REQUEST on studio_batches routes", async () => {
    const csrf = await csrfHeader();
    const cases = [
      "/api/v1/studio/batches",
      "/api/v1/studio/video-projects/22222222-2222-4222-8222-222222222201/derive-aspect-ratios",
    ];
    for (const url of cases) {
      const res = await fetch(url, {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
          "X-CSRF-Token": csrf,
        },
        body: JSON.stringify({}),
      });
      expect(res.status, `${url} status`).toBe(400);
      const data = (await res.json()) as { code: string };
      expect(data.code, `${url} code`).toBe("INVALID_REQUEST");
    }
  });

  it("allows dry_run=true without Idempotency-Key and accepts valid keys", async () => {
    const csrf = await csrfHeader();
    const dryRunRes = await fetch(
      "/api/v1/studio/video-projects/22222222-2222-4222-8222-222222222201/derive-locales",
      {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
          "X-CSRF-Token": csrf,
        },
        body: JSON.stringify({ target_locale: "en-US", target_region: "US", dry_run: true }),
      },
    );
    expect(dryRunRes.status).toBe(201);

    const keyedRes = await fetch(
      "/api/v1/products/33333333-3333-4333-8333-333333333301/fact-translations/generate",
      {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
          "X-CSRF-Token": csrf,
          "Idempotency-Key": "test-key-001",
        },
        body: JSON.stringify({ target_locale: "en-US" }),
      },
    );
    expect(keyedRes.status).toBe(201);

    server.use(
      http.get("/api/v1/studio/talent-assets", () =>
        HttpResponse.json({ items: [], supported_locales: ["zh-CN", "en-US"], tenant_upload_enabled: false }),
      ),
    );
    const listRes = await fetch("/api/v1/studio/talent-assets");
    expect(listRes.status).toBe(200);
  });
});
