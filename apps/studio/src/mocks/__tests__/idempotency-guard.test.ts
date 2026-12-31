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

  it("allows dry_run=true without Idempotency-Key (HTTP 200 parity), enforces credits/estimate scope, and rejects disabled regions", async () => {
    const csrf = await csrfHeader();

    // derive-locales dry_run -> 200, project_id=null, matches 201 estimated_credits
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
    expect(dryRunRes.status).toBe(200);
    const dryRunJson = (await dryRunRes.json()) as {
      dry_run: boolean;
      project_id: string | null;
      estimated_credits: number;
    };
    expect(dryRunJson.dry_run).toBe(true);
    expect(dryRunJson.project_id).toBeNull();

    const realDeriveRes = await fetch(
      "/api/v1/studio/video-projects/22222222-2222-4222-8222-222222222201/derive-locales",
      {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
          "X-CSRF-Token": csrf,
          "Idempotency-Key": "derive-key-001",
        },
        body: JSON.stringify({ target_locale: "en-US", target_region: "US", dry_run: false }),
      },
    );
    expect(realDeriveRes.status).toBe(201);
    const realDeriveJson = (await realDeriveRes.json()) as { estimated_credits: number };
    expect(dryRunJson.estimated_credits).toBe(realDeriveJson.estimated_credits);

    // derive-locales disabled region -> 422 TARGET_REGION_NOT_ENABLED
    const badRegionRes = await fetch(
      "/api/v1/studio/video-projects/22222222-2222-4222-8222-222222222201/derive-locales",
      {
        method: "POST",
        headers: { "Content-Type": "application/json", "X-CSRF-Token": csrf },
        body: JSON.stringify({ target_locale: "en-US", target_region: "JP", dry_run: true }),
      },
    );
    expect(badRegionRes.status).toBe(422);
    expect(((await badRegionRes.json()) as { code: string }).code).toBe("TARGET_REGION_NOT_ENABLED");

    // derive-aspect-ratios dry_run -> 200 matches 201 total_estimated_credits
    const aspectDry = await fetch(
      "/api/v1/studio/video-projects/22222222-2222-4222-8222-222222222201/derive-aspect-ratios",
      {
        method: "POST",
        headers: { "Content-Type": "application/json", "X-CSRF-Token": csrf },
        body: JSON.stringify({ target_aspect_ratios: ["16:9", "1:1"], dry_run: true }),
      },
    );
    expect(aspectDry.status).toBe(200);
    const aspectDryJson = (await aspectDry.json()) as { total_estimated_credits: number };
    const aspectReal = await fetch(
      "/api/v1/studio/video-projects/22222222-2222-4222-8222-222222222201/derive-aspect-ratios",
      {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
          "X-CSRF-Token": csrf,
          "Idempotency-Key": "aspect-key-001",
        },
        body: JSON.stringify({ target_aspect_ratios: ["16:9", "1:1"], dry_run: false }),
      },
    );
    expect(aspectReal.status).toBe(201);
    expect(aspectDryJson.total_estimated_credits).toBe(
      ((await aspectReal.json()) as { total_estimated_credits: number }).total_estimated_credits,
    );

    // credits/estimate: missing scope (default "project") with mismatched duration sum -> 422
    const mismatchRes = await fetch("/api/v1/credits/estimate", {
      method: "POST",
      headers: { "Content-Type": "application/json", "X-CSRF-Token": csrf },
      body: JSON.stringify({
        target_duration_seconds: 15,
        aspect_ratio: "9:16",
        shot_count: 1,
        shot_specs: [{ duration_seconds: 5, shot_kind: "avatar_talking_head", lip_sync_enabled: true }],
      }),
    });
    expect(mismatchRes.status).toBe(422);
    expect(((await mismatchRes.json()) as { code: string }).code).toBe("REQUEST_VALIDATION_FAILED");

    // credits/estimate: scope="shots" -> 200 with single-shot quote (304)
    const scopedRes = await fetch("/api/v1/credits/estimate", {
      method: "POST",
      headers: { "Content-Type": "application/json", "X-CSRF-Token": csrf },
      body: JSON.stringify({
        scope: "shots",
        target_duration_seconds: 15,
        aspect_ratio: "9:16",
        shot_count: 1,
        shot_specs: [{ duration_seconds: 5, shot_kind: "avatar_talking_head", lip_sync_enabled: true }],
      }),
    });
    expect(scopedRes.status).toBe(200);
    expect(((await scopedRes.json()) as { estimated_credits: number }).estimated_credits).toBe(304);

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
