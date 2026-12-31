import { expect, test } from "@playwright/test";

const JOB_ID = "55555555-5555-4555-8555-555555555501";
const BATCH_ID = "66666666-6666-4666-8666-666666666601";
const PROJECT_ID = "22222222-2222-4222-8222-222222222201";

const VIEWPORTS = [
  { name: "1440x900", width: 1440, height: 900 },
  { name: "1024x768", width: 1024, height: 768 },
];

async function setupF4VisualRoutes(page: import("@playwright/test").Page) {
  await page.route("**/api/v1/studio/metadata", async (route) => {
    await route.fulfill({
      status: 200,
      contentType: "application/json",
      body: JSON.stringify({
        durations_seconds: [15, 30],
        aspect_ratios: ["9:16", "16:9", "1:1"],
        quality_tiers: [{ key: "standard", label: "标准" }],
        transitions: [{ key: "none", label: "无转场" }],
        voices: [{ id: "v1", label: "默认音色", language: "zh-CN" }],
        upload_limits: {
          image_max_bytes: 20 * 1024 * 1024,
          video_max_bytes: 200 * 1024 * 1024,
          image_mime_types: ["image/png", "image/jpeg", "image/webp"],
          video_mime_types: ["video/mp4"],
        },
        feature_flags: {
          reference_video_intent: true,
          viral_replication: true,
          batch_variants: true,
          multi_aspect_ratio: true,
          avatar_dubbing: false,
          ticket_auth: false,
        },
        links: { billing_manage_url: null, help_url: null, terms_url: null, privacy_url: null },
      }),
    });
  });

  await page.route(`**/api/v1/viral-replications/${JOB_ID}`, async (route) => {
    await route.fulfill({
      status: 200,
      contentType: "application/json",
      body: JSON.stringify({
        job_id: JOB_ID,
        status: "decomposed",
        reference_upload_id: "44444444-4444-4444-8444-444444444401",
        reference_sha256: "a".repeat(64),
        reference_duration_seconds: 12.0,
        reference_purged: false,
        product_id: "33333333-3333-4333-8333-333333333301",
        primary_mechanism: "proof-demonstration",
        target_duration_seconds: 15,
        aspect_ratio: "9:16",
        language: "zh-CN",
        sell_price_card_version: "sell-provisional-v2",
        provisional: true,
        has_rights_declaration: true,
        decompose_credits: 60,
        adapt_credits: 120,
        decomposition_summary: {
          primary_mechanism: "proof-demonstration",
          cut_count: 3,
          transcript_availability: "unavailable",
          timeline_segments: [
            { start_seconds: 0, end_seconds: 3, dimension: "hook", availability: "observed" },
            { start_seconds: 3, end_seconds: 8, dimension: "audio_cadence", availability: "unknown" },
          ],
          unknowns: ["bgm_tempo"],
        },
        pattern_hypothesis: {
          invariant_elements: ["开场直击痛点", "先结果后细节"],
          replaceable_elements: ["商品画面", "已确认卖点表达"],
          prohibited_elements: ["原视频画面", "原视频音频"],
        },
        fact_mapping_summary: {
          bound_count: 1,
          excluded_count: 0,
          unsupported_count: 1,
          unsupported_claims: ["缺少依据的宣称"],
        },
        created_at: "2026-12-30T00:00:00Z",
        updated_at: "2026-12-30T00:05:00Z",
      }),
    });
  });

  await page.route("**/api/v1/uploads/*/file*", async (route) => {
    await route.fulfill({ status: 403, contentType: "application/problem+json", body: JSON.stringify({ code: "UPLOAD_DOWNLOAD_RESTRICTED" }) });
  });

  await page.route(`**/api/v1/studio/batches/${BATCH_ID}`, async (route) => {
    await route.fulfill({
      status: 200,
      contentType: "application/json",
      body: JSON.stringify({
        id: BATCH_ID,
        product_id: "33333333-3333-4333-8333-333333333301",
        title: "春季多开头测试",
        status: "paused_insufficient_credits",
        pause_reason: "INSUFFICIENT_CREDITS",
        variant_count: 3,
        estimated_credits: 1260,
        credits_settled_total: 420,
        shared_artifact_count: 1,
        price_card_version: "sell-provisional-v2",
        provisional: true,
        latest_event_sequence: 2,
        variants: [
          { project_id: "v1", label: "开头A-卖点1", status: "completed", aspect_ratio: "9:16", credits_settled: 420, credits_reserved: 0, delivery_envelope_ready: true },
          { project_id: "v2", label: "开头B-卖点1", status: "failed", aspect_ratio: "16:9", credits_settled: 0, credits_reserved: 0, delivery_envelope_ready: false },
          { project_id: "v3", label: "开头C-卖点1", status: "draft", aspect_ratio: "1:1", credits_settled: 0, credits_reserved: 0, delivery_envelope_ready: false },
        ],
        created_at: "2026-12-30T00:00:00Z",
        updated_at: "2026-12-30T00:05:00Z",
      }),
    });
  });

  await page.route(`**/api/v1/studio/batches/${BATCH_ID}/events/stream*`, async (route) => {
    await route.fulfill({ status: 200, headers: { "Content-Type": "text/event-stream" }, body: ": keep\n\n" });
  });

  await page.route("**/api/v1/studio/quotas", async (route) => {
    await route.fulfill({
      status: 200,
      contentType: "application/json",
      body: JSON.stringify({
        quota_timezone: "Asia/Shanghai",
        daily_credit_limit: 5000,
        daily_credits_used: 3200,
        monthly_credit_limit: 50000,
        monthly_credits_used: 48500,
        single_run_credit_limit: 2000,
        batch_credit_limit: 3000,
        max_variants_per_batch: 10,
        max_concurrent_projects: 3,
        active_concurrent_projects: 1,
        max_concurrent_shots: 4,
        active_concurrent_shots: 4,
        policy_source: "default",
      }),
    });
  });

  await page.route(`**/api/v1/video-projects/${PROJECT_ID}/events/stream*`, async (route) => {
    await route.fulfill({ status: 200, headers: { "Content-Type": "text/event-stream" }, body: ": keep\n\n" });
  });
}

test.describe("F4 visual regressions", () => {
  for (const vp of VIEWPORTS) {
    test(`capture F4 pages at ${vp.name}`, async ({ page }) => {
      await setupF4VisualRoutes(page);
      await page.setViewportSize({ width: vp.width, height: vp.height });
      await page.goto(`/replications/${JOB_ID}`);
      await page.getByRole("link", { name: "使用 Sage 账号登录" }).click();

      await expect(page.getByTestId("replicate-detail-page")).toBeVisible();
      await expect(page.getByTestId("vr-unsupported-claims-list")).toBeVisible();
      await expect(page).toHaveScreenshot(`f4-replicate-${vp.name}.png`, { fullPage: true });

      await page.goto(`/batches/${BATCH_ID}`);
      await expect(page.getByTestId("batch-detail-page")).toBeVisible();
      await expect(page.getByTestId("batch-paused-banner")).toBeVisible();
      await expect(page).toHaveScreenshot(`f4-batch-${vp.name}.png`, { fullPage: true });

      await page.goto("/billing");
      await expect(page.getByTestId("billing-quotas-card")).toBeVisible();
      await expect(page).toHaveScreenshot(`f4-billing-quotas-${vp.name}.png`, { fullPage: true });

      await page.goto(`/projects/${PROJECT_ID}`);
      await expect(page.getByTestId("btn-open-multi-aspect")).toBeVisible();
      await page.getByTestId("btn-open-multi-aspect").click();
      await expect(page.getByTestId("multi-aspect-drawer")).toBeVisible();
      await expect(page).toHaveScreenshot(`f4-multi-aspect-${vp.name}.png`, { fullPage: true });
    });
  }
});
