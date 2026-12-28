import { execFileSync } from "node:child_process";
import fs from "node:fs";
import os from "node:os";
import path from "node:path";

import { expect, test, type APIRequestContext, type Page } from "@playwright/test";

import { getE2eAuthHeaders, injectAccessToken, opsPath } from "./auth";

type SceneKey =
  | "product_direct"
  | "brand_campaign"
  | "influencer_remix"
  | "live_shoot_to_video"
  | "brand_vlog"
  | "fast_mode";

interface VideoProjectApi {
  id: string;
  scene_key: SceneKey;
  status: string;
  current_step_index: number;
  steps: Array<{
    key: string;
    label: string;
    gate_after: string | null;
    status: string;
    error_code: string | null;
    output: Record<string, unknown> | null;
  }>;
  assets: Array<{ id: string; kind: string }>;
}

const FAKE_PROVIDER_BASE = "http://dev-oidc:8090";

async function loadFakeMp4(request: APIRequestContext): Promise<Buffer> {
  const oidcBase = (
    process.env.E2E_OIDC_BASE_URL ?? `http://127.0.0.1:${process.env.E2E_OIDC_PORT ?? "8090"}`
  ).replace(/\/$/, "");
  const res = await request.get(`${oidcBase}/fake-provider/media/clip.mp4`);
  if (res.ok()) {
    const body = await res.body();
    if (body.length > 0) return body;
  }
  const out = path.join(os.tmpdir(), `m36-e2e-upload-${process.pid}.mp4`);
  if (!fs.existsSync(out) || fs.statSync(out).size === 0) {
    execFileSync(
      "ffmpeg",
      [
        "-y",
        "-f",
        "lavfi",
        "-i",
        "testsrc=size=320x568:rate=24:duration=4",
        "-f",
        "lavfi",
        "-i",
        "sine=frequency=440:duration=4",
        "-c:v",
        "libx264",
        "-pix_fmt",
        "yuv420p",
        "-c:a",
        "aac",
        "-shortest",
        "-movflags",
        "+faststart",
        out,
      ],
      { stdio: "pipe", timeout: 30_000 },
    );
  }
  return fs.readFileSync(out);
}

async function ensureFakeProviders(
  request: APIRequestContext,
  headers: Record<string, string>,
): Promise<void> {
  const entries = [
    {
      key: "tokenhub",
      body: {
        base_url: `${FAKE_PROVIDER_BASE}/fake-provider/v1`,
        model: "deepseek-v4-flash",
        api_key: "sk-fake-e2e-tokenhub-m36",
        enabled: true,
      },
    },
    {
      key: "tencent_vod_aigc",
      body: {
        base_url: `${FAKE_PROVIDER_BASE}/fake-provider/tencent-vod`,
        model: "OG:image2_high",
        api_key: JSON.stringify({
          sub_app_id: 123456,
          secret_id: "fake-vod-id",
          secret_key: "fake-vod-key",
        }),
        enabled: true,
      },
    },
    {
      key: "tencent_mps",
      body: {
        base_url: `${FAKE_PROVIDER_BASE}/fake-provider/tencent-mps`,
        model: "tts-l1-v3",
        api_key: "fake-mps-id:fake-mps-key",
        enabled: true,
      },
    },
  ];
  for (const item of entries) {
    const res = await request.put(`/api/desktop/v1/settings/providers/${item.key}`, {
      headers,
      data: item.body,
    });
    expect(res.ok(), `PUT provider ${item.key} failed: ${res.status()} ${await res.text()}`).toBe(
      true,
    );
  }
}

async function cleanupFakeProviders(
  request: APIRequestContext,
  headers: Record<string, string>,
): Promise<void> {
  for (const key of ["tokenhub", "tencent_vod_aigc", "tencent_mps"]) {
    await request.delete(`/api/desktop/v1/settings/providers/${key}`, { headers });
  }
}

async function createBoundFactFixture(
  request: APIRequestContext,
  headers: Record<string, string>,
  suffix: string,
): Promise<{ productId: string; snapshotId: string; factId: string }> {
  const prodRes = await request.post("/api/desktop/v1/products", {
    headers,
    data: {
      title: `M3-6 合成商品 ${suffix}`,
      description: "Lightweight insulated bottle.",
      price: { amount: "29.00", currency: "USD" },
      facts: [
        {
          claim_type: "feature",
          claim: "Lightweight insulated bottle.",
          value: { summary: "Lightweight insulated bottle" },
          evidence_excerpt: "Lightweight insulated bottle.",
        },
      ],
    },
  });
  expect(prodRes.ok(), `create product failed: ${prodRes.status()} ${await prodRes.text()}`).toBe(
    true,
  );
  const prod = (await prodRes.json()) as {
    product_id: string;
    snapshot: { id: string };
    facts: Array<{ id: string }>;
  };
  const factId = prod.facts[0]?.id;
  expect(factId).toBeTruthy();

  const lockRes = await request.patch(
    `/api/desktop/v1/products/${prod.product_id}/facts/${factId}`,
    {
      headers,
      data: { status: "confirmed" },
    },
  );
  expect(lockRes.ok(), `confirm fact failed: ${lockRes.status()} ${await lockRes.text()}`).toBe(
    true,
  );
  return { productId: prod.product_id, snapshotId: prod.snapshot.id, factId };
}

async function advanceProjectToCompletion(
  request: APIRequestContext,
  headers: Record<string, string>,
  projectId: string,
  options: {
    rejectFirstGateOnce?: boolean;
    reviseNote?: string;
    assertUiPage?: Page;
  } = {},
): Promise<{ project: VideoProjectApi; sawGate: boolean; sawRevision: boolean }> {
  let sawGate = false;
  let sawRevision = false;
  let didRevise = false;

  for (let round = 0; round < 30; round += 1) {
    const getRes = await request.get(`/api/desktop/v1/video-projects/${projectId}`, {
      headers,
    });
    expect(getRes.ok()).toBe(true);
    const proj = (await getRes.json()) as VideoProjectApi;

    if (proj.status === "completed") {
      return { project: proj, sawGate, sawRevision };
    }
    if (proj.status === "failed") {
      throw new Error(
        `Project ${projectId} failed at step ${proj.current_step_index}: ` +
          JSON.stringify(proj.steps[proj.current_step_index]),
      );
    }

    if (proj.status === "awaiting_approval") {
      sawGate = true;
      if (options.rejectFirstGateOnce && !didRevise && options.assertUiPage) {
        didRevise = true;
        sawRevision = true;
        const page = options.assertUiPage;
        await page.goto(opsPath(`/video-projects/${projectId}`));
        await expect(page.getByRole("button", { name: "退回修改" })).toBeVisible({
          timeout: 15_000,
        });
        await page.getByLabel("审批说明").fill(options.reviseNote ?? "请补充更清晰的开场镜头");
        await page.getByRole("button", { name: "退回修改" }).click();
        const dialog = page.getByRole("dialog");
        await expect(dialog).toBeVisible();
        await dialog.getByRole("button", { name: /退回|确认/ }).first().click();
        await expect
          .poll(
            async () => {
              const r = await request.get(`/api/desktop/v1/video-projects/${projectId}`, {
                headers,
              });
              const p = (await r.json()) as VideoProjectApi;
              return p.status;
            },
            { timeout: 15_000, intervals: [500] },
          )
          .toMatch(/draft|running/);
        continue;
      }

      const decideRes = await request.post(
        `/api/desktop/v1/video-projects/${projectId}/approve`,
        {
          headers,
          data: { decision: "approved", rationale: "E2E fake provider gate pass" },
        },
      );
      expect(
        decideRes.ok(),
        `gate approve failed: ${decideRes.status()} ${await decideRes.text()}`,
      ).toBe(true);
      continue;
    }

    const active = proj.steps[proj.current_step_index];
    if (active && active.status === "pending" && (proj.status === "draft" || proj.status === "running")) {
      let runRes = await request.post(`/api/desktop/v1/video-projects/${projectId}/run-next`, {
        headers,
      });
      if (runRes.status() === 429) {
        // Bounded single-window retry respecting Retry-After; 429 is never accepted as success.
        const rawRetryAfter = Number.parseInt(runRes.headers()["retry-after"] ?? "", 10);
        const waitSeconds = Number.isFinite(rawRetryAfter)
          ? Math.min(Math.max(rawRetryAfter, 1), 65)
          : 5;
        await new Promise((resolve) => setTimeout(resolve, (waitSeconds + 1) * 1000));
        runRes = await request.post(`/api/desktop/v1/video-projects/${projectId}/run-next`, {
          headers,
        });
      }
      expect(
        runRes.status() === 202 || runRes.status() === 200 || runRes.status() === 409,
        `run-next failed for ${projectId}: ${runRes.status()} ${await runRes.text()}`,
      ).toBe(true);
    }

    await expect
      .poll(
        async () => {
          const r = await request.get(`/api/desktop/v1/video-projects/${projectId}`, {
            headers,
          });
          const p = (await r.json()) as VideoProjectApi;
          const step = p.steps[p.current_step_index];
          return `${p.status}:${p.current_step_index}:${step?.status ?? "done"}`;
        },
        { timeout: 60_000, intervals: [500] },
      )
      .not.toMatch(/^(running:[0-9]+:running)$/);
  }

  throw new Error(`Project ${projectId} did not complete within 30 rounds`);
}

test.describe("M3-6 full video production flows (S1-S5 & FAST) with fake providers", () => {
  test.setTimeout(240_000);

  test("S1-S5 and FAST run end-to-end with uploads, gate pass/revise, budget cap, and review bundle export", async ({
    page,
    request,
  }) => {
    const headers = await getE2eAuthHeaders();
    const suffix = `${Date.now()}-${Math.floor(Math.random() * 10000)}`;
    await ensureFakeProviders(request, headers);
    try {
      const fixture = await createBoundFactFixture(request, headers, suffix);
    const tinyMp4 = await loadFakeMp4(request);

    const motionRes = await request.post("/api/desktop/v1/video-projects/motion-references", {
      headers,
      multipart: {
        file: {
          name: "motion-ref.mp4",
          mimeType: "video/mp4",
          buffer: tinyMp4,
        },
      },
    });
    expect(
      motionRes.status(),
      `upload motion reference failed: ${motionRes.status()} ${await motionRes.text()}`,
    ).toBe(201);
    const motionRef = (await motionRes.json()) as { object_key: string };
    expect(motionRef.object_key).toBeTruthy();

    await injectAccessToken(page);

    const scenarioConfigs: Array<{
      scene_key: SceneKey;
      title: string;
      brief: Record<string, unknown>;
      factBound: boolean;
      uploadKind?: "source_video" | "live_footage";
      exerciseGateRevise?: boolean;
      exerciseReviewBundle?: boolean;
      exerciseBudgetExhausted?: boolean;
    }> = [
      {
        scene_key: "product_direct",
        title: `M3-6 S1 ${suffix}`,
        brief: {
          product_name: "Insulated Bottle",
          selling_points: ["Lightweight", "Portable"],
          usage_scene: "Daily commute",
          tone: "Bright",
        },
        factBound: true,
        exerciseGateRevise: true,
        exerciseReviewBundle: true,
      },
      {
        scene_key: "brand_campaign",
        title: `M3-6 S2 ${suffix}`,
        brief: {
          brand_package: "Daily Carry",
          campaign_theme: "Morning Light",
          key_message: "Lightweight daily companion",
          target_audience: "Commuters",
        },
        factBound: true,
      },
      {
        scene_key: "influencer_remix",
        title: `M3-6 S3 ${suffix}`,
        brief: {
          product_to_feature: "Insulated Bottle",
          influencer_name: "Alex",
          product_url: "https://example.com/bottle",
          cta_text: "Shop now",
          motion_video_url: "https://example.com/synthetic-motion.mp4",
        },
        factBound: true,
        uploadKind: "source_video",
      },
      {
        scene_key: "live_shoot_to_video",
        title: `M3-6 S4 ${suffix}`,
        brief: {
          brand_package: "Daily Carry",
          brand_name: "Daily Carry",
          cta_text: "Try today",
        },
        factBound: true,
        uploadKind: "live_footage",
      },
      {
        scene_key: "brand_vlog",
        title: `M3-6 S5 ${suffix}`,
        brief: {
          product_sku: "BOTTLE-01",
          model_identity: "Alex",
          scene: "Kitchen counter",
          story_direction: "Morning routine",
        },
        factBound: true,
      },
      {
        scene_key: "fast_mode",
        title: `M3-6 FAST ${suffix}`,
        brief: { prompt: "A bright tabletop bottle showcase" },
        factBound: false,
        exerciseBudgetExhausted: true,
      },
    ];

    for (const cfg of scenarioConfigs) {
      const createRes = await request.post("/api/desktop/v1/video-projects", {
        headers,
        data: {
          scene_key: cfg.scene_key,
          title: cfg.title,
          brief: cfg.brief,
          ...(cfg.factBound
            ? {
                product_id: fixture.productId,
                fact_snapshot_id: fixture.snapshotId,
                selected_fact_ids: [fixture.factId],
              }
            : {}),
        },
      });
      expect(
        createRes.status(),
        `create ${cfg.scene_key} failed: ${createRes.status()} ${await createRes.text()}`,
      ).toBe(201);
      const created = (await createRes.json()) as VideoProjectApi;

      if (cfg.uploadKind) {
        await page.goto(opsPath(`/video-projects/${created.id}`));
        const inputLabel = cfg.uploadKind === "source_video" ? "上传源视频" : "上传实拍素材";
        await page.getByLabel(inputLabel).setInputFiles({
          name: `${cfg.scene_key}.mp4`,
          mimeType: "video/mp4",
          buffer: tinyMp4,
        });
        await page.getByRole("button", { name: "上传素材" }).click();
        await expect
          .poll(
            async () => {
              const r = await request.get(`/api/desktop/v1/video-projects/${created.id}`, {
                headers,
              });
              const p = (await r.json()) as VideoProjectApi;
              return p.assets.some((a) => a.kind === cfg.uploadKind);
            },
            { timeout: 20_000, intervals: [500] },
          )
          .toBe(true);
      }

      const outcome = await advanceProjectToCompletion(request, headers, created.id, {
        rejectFirstGateOnce: Boolean(cfg.exerciseGateRevise),
        assertUiPage: cfg.exerciseGateRevise ? page : undefined,
      });
      expect(outcome.project.status).toBe("completed");
      if (cfg.exerciseGateRevise) {
        expect(outcome.sawGate).toBe(true);
        expect(outcome.sawRevision).toBe(true);
      }

      // Verify user-visible completion and budget attribution on the project page.
      await page.goto(opsPath(`/video-projects/${created.id}`));
      await expect(page.getByText(cfg.title)).toBeVisible({ timeout: 15_000 });
      await expect(page.getByTestId("project-budget-panel")).toBeVisible();

      if (cfg.exerciseReviewBundle) {
        const bundleRes = await request.get(
          `/api/desktop/v1/video-projects/${created.id}/review/bundle`,
          { headers },
        );
        expect(bundleRes.status()).toBe(200);
        expect(bundleRes.headers()["content-type"] ?? "").toContain("application/zip");
        const zipBytes = await bundleRes.body();
        expect(zipBytes.length).toBeGreaterThan(22);
        expect(zipBytes[0]).toBe(0x50); // 'P'
        expect(zipBytes[1]).toBe(0x4b); // 'K'
        await expect(page.getByRole("link", { name: "下载评审包" })).toBeVisible();
      }

      if (cfg.exerciseBudgetExhausted) {
        // Verify budget-exhausted state highlights exceeded dimension and disables run actions.
        const capProjectRes = await request.post("/api/desktop/v1/video-projects", {
          headers,
          data: {
            scene_key: "fast_mode",
            title: `M3-6 Budget Cap ${suffix}`,
            brief: { prompt: "Budget cap check" },
          },
        });
        expect(capProjectRes.status()).toBe(201);
        const capProj = (await capProjectRes.json()) as VideoProjectApi;
        await page.route(`**/api/desktop/v1/video-projects/${capProj.id}/budget`, async (route) => {
          await route.fulfill({
            status: 200,
            contentType: "application/json",
            body: JSON.stringify({
              usage: {
                images: 4,
                video_seconds: 30,
                tts_characters: 0,
                paid_submits: 6,
                text_calls: 20,
                credits: 500,
              },
              limits: {
                images: 4,
                video_seconds: 30,
                tts_characters: 2000,
                paid_submits: 0,
                text_calls: 20,
                credits: 500,
              },
              remaining: {
                images: 0,
                video_seconds: 0,
                tts_characters: 2000,
                paid_submits: 0,
                text_calls: 0,
                credits: 0,
              },
              exceeded_dimensions: ["images", "paid_submits", "credits"],
              exhausted: true,
              credits_reserved: 0,
              credits_settled: 500,
              credits_released: 0,
              estimated_cost_cny: "10.000000",
              price_card_version: "synthetic-2026-12-v1",
              price_card_versions: ["synthetic-2026-12-v1"],
              pricing_mode: "synthetic",
              is_legacy_unpriced: false,
              live_charge_enabled: false,
            }),
          });
        });
        await page.goto(opsPath(`/video-projects/${capProj.id}`));
        const panel = page.getByTestId("project-budget-panel");
        await expect(panel).toContainText("已触顶");
        await expect(panel).toContainText("0（已禁止）");
        await expect(page.getByText(/超限项：图像、付费提交、点数/)).toBeVisible();
        await expect(page.getByRole("button", { name: "运行下一步" })).toBeDisabled();
        await expect(page.getByRole("button", { name: "连续运行至下一个 Gate" })).toBeDisabled();
      }
    }
    } finally {
      await cleanupFakeProviders(request, headers);
    }
  });
});
