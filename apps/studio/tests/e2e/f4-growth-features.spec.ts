import axe from "axe-core";
import { expect, test, type Page } from "./fixtures";

const JOB_ID = "55555555-5555-4555-8555-555555555501";
const BATCH_ID = "66666666-6666-4666-8666-666666666601";
const PRODUCT_ID = "33333333-3333-4333-8333-333333333301";
const PROJECT_ID = "22222222-2222-4222-8222-222222222201";
const CHILD_PROJECT_ID = "77777777-7777-4777-8777-777777777701";
const STORYBOARD_ID = "88888888-8888-4888-8888-888888888801";
const FACT_ID = "99999999-9999-4999-8999-999999999901";

const ALL_FLAGS_ON = {
  reference_video_intent: true,
  viral_replication: true,
  batch_variants: true,
  multi_aspect_ratio: true,
  avatar_dubbing: false,
  ticket_auth: false,
};

const REQUIRED_IDEMPOTENT_POST_RULES: Array<{ label: string; pattern: RegExp }> = [
  { label: "POST /api/v1/viral-replications", pattern: /^\/api\/v1\/viral-replications$/ },
  {
    label: "POST /api/v1/viral-replications/{id}/decompose",
    pattern: /^\/api\/v1\/viral-replications\/[^/]+\/decompose$/,
  },
  {
    label: "POST /api/v1/viral-replications/{id}/contract/freeze",
    pattern: /^\/api\/v1\/viral-replications\/[^/]+\/contract\/freeze$/,
  },
  {
    label: "POST /api/v1/viral-replications/{id}/adapt",
    pattern: /^\/api\/v1\/viral-replications\/[^/]+\/adapt$/,
  },
  {
    label: "POST /api/v1/viral-replications/{id}/create-project",
    pattern: /^\/api\/v1\/viral-replications\/[^/]+\/create-project$/,
  },
  {
    label: "POST /api/v1/storyboards/{id}/approval-events",
    pattern: /^\/api\/v1\/storyboards\/[^/]+\/approval-events$/,
  },
  { label: "POST /api/v1/studio/batches", pattern: /^\/api\/v1\/studio\/batches$/ },
  {
    label: "POST /api/v1/studio/video-projects/{id}/derive-aspect-ratios",
    pattern: /^\/api\/v1\/studio\/video-projects\/[^/]+\/derive-aspect-ratios$/,
  },
];

function installIdempotencyKeyAuditor(page: Page) {
  const seenLabels = new Set<string>();
  const missingKeys: string[] = [];
  page.on("request", (req) => {
    if (req.method().toUpperCase() !== "POST") return;
    let pathname = "";
    try {
      pathname = new URL(req.url()).pathname;
    } catch {
      return;
    }
    const rule = REQUIRED_IDEMPOTENT_POST_RULES.find((r) => r.pattern.test(pathname));
    if (!rule) return;
    seenLabels.add(rule.label);
    const key = req.headers()["idempotency-key"];
    if (!key || !key.trim()) {
      missingKeys.push(`${rule.label} (${pathname})`);
    }
  });
  return {
    assertAllObservedWithKeys(expectedLabels: string[]) {
      expect(missingKeys, "Idempotent POST requests missing Idempotency-Key").toEqual([]);
      for (const label of expectedLabels) {
        expect(seenLabels.has(label), `Expected idempotent POST not observed: ${label}`).toBe(
          true,
        );
      }
    },
  };
}

async function login(page: Page, targetPath = "/create") {
  await page.goto(targetPath);
  const loginLink = page.getByRole("link", { name: "使用 Sage 账号登录" });
  await expect(loginLink).toBeVisible();
  await loginLink.click();
}

async function mockMetadataFlags(
  page: Page,
  overrides: Partial<typeof ALL_FLAGS_ON> = {},
) {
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
          video_mime_types: ["video/mp4", "video/quicktime", "video/webm"],
        },
        feature_flags: { ...ALL_FLAGS_ON, ...overrides },
        links: {
          billing_manage_url: null,
          help_url: null,
          terms_url: null,
          privacy_url: null,
        },
      }),
    });
  });
}

async function assertRedlines(page: Page, label: string) {
  await page.addScriptTag({ content: axe.source });
  const res = await page.evaluate(async () => {
    const axeRun = await (window as unknown as { axe: typeof axe }).axe.run(document, {
      runOnly: ["wcag2a", "wcag2aa", "wcag21a", "wcag21aa", "wcag22aa"],
    });
    return {
      overflow: Math.max(0, document.documentElement.scrollWidth - window.innerWidth),
      violations: axeRun.violations.map((v) => `${v.id}(${v.nodes.length})`),
      nativeControls: document.querySelectorAll(
        'select, input[type="checkbox"], input[type="radio"]',
      ).length,
    };
  });
  expect(res.overflow, `${label} overflow`).toBe(0);
  expect(res.nativeControls, `${label} native controls`).toBe(0);
  expect(res.violations, `${label} axe violations`).toEqual([]);
}

function buildReplicationDetail(overrides: Record<string, unknown> = {}) {
  return {
    job_id: JOB_ID,
    status: "decomposed",
    reference_upload_id: "44444444-4444-4444-8444-444444444401",
    reference_sha256: "a".repeat(64),
    reference_duration_seconds: 12.0,
    reference_purged: false,
    product_id: PRODUCT_ID,
    snapshot_id: null,
    primary_mechanism: "proof-demonstration",
    selected_component: "proof_device",
    target_duration_seconds: 15,
    aspect_ratio: "9:16",
    language: "zh-CN",
    sell_price_card_version: "sell-provisional-v2",
    provisional: true,
    has_rights_declaration: true,
    rights_declaration: {
      accepted: true,
      policy_version: "vr-rights-v1",
      scope: "analysis_only",
      reference_upload_id: "44444444-4444-4444-8444-444444444401",
      reference_sha256: "a".repeat(64),
      declared_at: "2026-12-30T00:00:00Z",
    },
    decomposition_summary: {
      primary_mechanism: "proof-demonstration",
      cut_count: 3,
      cut_degraded: false,
      transcript_availability: "unavailable",
      timeline_segments: [
        { start_seconds: 0, end_seconds: 3, dimension: "hook", availability: "observed" },
        { start_seconds: 3, end_seconds: 8, dimension: "audio_cadence", availability: "unknown" },
      ],
      unknowns: ["bgm_tempo"],
    },
    pattern_hypothesis: {
      primary_mechanism: "proof-demonstration",
      invariant_elements: ["开场直击痛点"],
      replaceable_elements: ["商品画面"],
      prohibited_elements: ["原视频音频"],
    },
    fact_mapping_summary: {
      bound_count: 1,
      excluded_count: 0,
      unsupported_count: 1,
      unsupported_claims: ["无依据的夸大宣称"],
    },
    contract_digest: null,
    contract_frozen_at: null,
    originality_report: null,
    script_generation_id: null,
    script_version_id: null,
    storyboard_version_id: null,
    video_project_id: null,
    decompose_credits: 60,
    adapt_credits: 120,
    error_code: null,
    created_at: "2026-12-30T00:00:00Z",
    updated_at: "2026-12-30T00:05:00Z",
    ...overrides,
  };
}

function buildBatchDetail(overrides: Record<string, unknown> = {}) {
  return {
    id: BATCH_ID,
    product_id: PRODUCT_ID,
    title: "春季多开头测试批次",
    status: "running",
    pause_reason: null,
    variant_count: 4,
    estimated_credits: 1680,
    credits_settled_total: 420,
    shared_artifact_count: 2,
    price_card_version: "sell-provisional-v2",
    provisional: true,
    latest_event_sequence: 1,
    variants: [
      { project_id: "v1", label: "开头A-卖点1", status: "completed", aspect_ratio: "9:16", credits_settled: 420, credits_reserved: 0, delivery_envelope_ready: true },
      { project_id: "v2", label: "开头A-卖点2", status: "running", aspect_ratio: "16:9", credits_settled: 0, credits_reserved: 420, delivery_envelope_ready: false },
      { project_id: "v3", label: "开头B-卖点1", status: "failed", aspect_ratio: "1:1", credits_settled: 0, credits_reserved: 0, delivery_envelope_ready: false },
      { project_id: "v4", label: "开头B-卖点2", status: "draft", aspect_ratio: "9:16", credits_settled: 0, credits_reserved: 0, delivery_envelope_ready: false },
    ],
    created_at: "2026-12-30T00:00:00Z",
    updated_at: "2026-12-30T00:05:00Z",
    ...overrides,
  };
}

test.describe("F4 growth capabilities E2E", () => {
  test("viral replication full flow with rights gate, unknowns, unsupported claims, confirm dialogs, and purged state", async ({
    page,
  }) => {
    const consoleErrors: string[] = [];
    page.on("console", (msg) => {
      if (msg.type() === "error") consoleErrors.push(msg.text());
    });
    const idemAuditor = installIdempotencyKeyAuditor(page);

    await mockMetadataFlags(page);

    let currentJob = buildReplicationDetail();
    let storyboardStatus = "unreviewed";
    let decomposeIdempotencyKey: string | null = null;

    await page.route("**/api/v1/uploads", async (route) => {
      await route.fulfill({
        status: 201,
        contentType: "application/json",
        body: JSON.stringify({
          upload_id: "44444444-4444-4444-8444-444444444401",
          upload_url: "/api/v1/uploads/44444444-4444-4444-8444-444444444401/content",
          method: "PUT",
          required_headers: {},
          max_size_bytes: 200 * 1024 * 1024,
          expires_at: "2026-12-31T23:59:59Z",
        }),
      });
    });
    await page.route("**/api/v1/uploads/*/content", async (route) => {
      await route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify({ upload_id: "44444444-4444-4444-8444-444444444401", received_bytes: 16 }),
      });
    });
    await page.route("**/api/v1/uploads/*/complete", async (route) => {
      await route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify({
          upload_id: "44444444-4444-4444-8444-444444444401",
          verified: true,
          mime_type: "video/mp4",
          size_bytes: 16,
          sha256: "a".repeat(64),
        }),
      });
    });
    await page.route("**/api/v1/uploads/*/file*", async (route) => {
      await route.fulfill({
        status: 403,
        contentType: "application/problem+json",
        body: JSON.stringify({ code: "UPLOAD_DOWNLOAD_RESTRICTED", status: 403, detail: "restricted" }),
      });
    });
    await page.route("**/api/v1/studio/products*", async (route) => {
      const url = route.request().url();
      if (url.includes(`/products/${PRODUCT_ID}`)) {
        await route.fulfill({
          status: 200,
          contentType: "application/json",
          body: JSON.stringify({
            id: PRODUCT_ID,
            title: "便携保温杯",
            facts: [{ id: FACT_ID, claim: "6 小时保温", status: "confirmed" }],
          }),
        });
        return;
      }
      await route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify({
          items: [
            {
              product_id: PRODUCT_ID,
              title: "便携保温杯",
              fact_counts: { confirmed: 1 },
              thumbnail_url: null,
              updated_at: "2026-12-30T00:00:00Z",
            },
          ],
          next_cursor: null,
          has_more: false,
        }),
      });
    });
    await page.route("**/api/v1/viral-replications", async (route) => {
      if (route.request().method() === "POST") {
        await route.fulfill({
          status: 201,
          contentType: "application/json",
          body: JSON.stringify(currentJob),
        });
        return;
      }
      await route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify({ items: [currentJob], next_cursor: null, has_more: false }),
      });
    });
    await page.route(`**/api/v1/viral-replications/${JOB_ID}`, async (route) => {
      await route.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify(currentJob) });
    });
    await page.route(`**/api/v1/viral-replications/${JOB_ID}/decompose`, async (route) => {
      decomposeIdempotencyKey = route.request().headers()["idempotency-key"] ?? null;
      await route.fulfill({
        status: 202,
        contentType: "application/json",
        body: JSON.stringify({ job_id: JOB_ID, status: "decomposed", stage: "decompose", credits_reserved: 60, sell_price_card_version: "sell-provisional-v2", provisional: true }),
      });
    });
    await page.route(`**/api/v1/viral-replications/${JOB_ID}/contract/freeze`, async (route) => {
      currentJob = buildReplicationDetail({ status: "contract_frozen", contract_digest: "b".repeat(64) });
      await route.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify(currentJob) });
    });
    await page.route(`**/api/v1/viral-replications/${JOB_ID}/adapt`, async (route) => {
      currentJob = buildReplicationDetail({
        status: "adapted",
        originality_report: { passed: true },
        storyboard_version_id: STORYBOARD_ID,
      });
      await route.fulfill({
        status: 202,
        contentType: "application/json",
        body: JSON.stringify({ job_id: JOB_ID, status: "adapted", stage: "adapt", credits_reserved: 120, sell_price_card_version: "sell-provisional-v2", provisional: true }),
      });
    });
    await page.route(`**/api/v1/storyboards/${STORYBOARD_ID}`, async (route) => {
      await route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify({
          id: STORYBOARD_ID,
          shots: [
            {
              index: 1,
              start_seconds: 0,
              end_seconds: 3,
              visual: "开场展示商品",
              voiceover: "",
              caption: "",
              action: "",
              phase_key: "hook",
              supported_fact_ids: [],
              acceptance_shot: "",
            },
          ],
        }),
      });
    });
    await page.route(`**/api/v1/storyboards/${STORYBOARD_ID}/approval`, async (route) => {
      await route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify({ storyboard_id: STORYBOARD_ID, status: storyboardStatus }),
      });
    });
    await page.route(`**/api/v1/storyboards/${STORYBOARD_ID}/approval-events`, async (route) => {
      storyboardStatus = "approved";
      await route.fulfill({
        status: 201,
        contentType: "application/json",
        body: JSON.stringify({ id: "ev-1", storyboard_id: STORYBOARD_ID, decision: "approved" }),
      });
    });
    await page.route(`**/api/v1/viral-replications/${JOB_ID}/create-project`, async (route) => {
      await route.fulfill({
        status: 201,
        contentType: "application/json",
        body: JSON.stringify({
          job_id: JOB_ID,
          video_project_id: PROJECT_ID,
          storyboard_version_id: STORYBOARD_ID,
          status: "awaiting_approval",
          script_gate_required: true,
        }),
      });
    });
    await page.route(`**/api/v1/video-projects/${PROJECT_ID}/events/stream*`, async (route) => {
      await route.fulfill({ status: 200, headers: { "Content-Type": "text/event-stream" }, body: ": keep\n\n" });
    });

    await page.setViewportSize({ width: 1440, height: 900 });
    await login(page, "/create?mode=reference_video");
    await expect(page.getByTestId("create-reference-panel")).toBeVisible();
    // Batch toggle must be hidden on Reference video tab (Q4).
    await expect(page.locator("#create-batch-mode-toggle")).toHaveCount(0);

    // Upload a reference video and verify unchecked rights blocks submission.
    const fileInput = page.locator('input[type="file"]').first();
    await fileInput.setInputFiles({ name: "ref.mp4", mimeType: "video/mp4", buffer: Buffer.from("fake-mp4-content") });
    await expect(page.getByText("参考视频已就绪")).toBeVisible();
    await expect(page.getByTestId("vr-create-submit-btn")).toBeDisabled();
    await expect(page.getByText("请先勾选权利声明后提交")).toBeVisible();

    await page.getByRole("checkbox", { name: /参考视频权利声明/ }).click();
    await expect(page.getByTestId("vr-create-submit-btn")).toBeEnabled();
    await page.getByTestId("vr-create-submit-btn").click();

    await expect(page.getByTestId("replicate-detail-page")).toBeVisible();
    expect(decomposeIdempotencyKey).toBeTruthy();
    await expect(page.getByTestId("vr-transcript-availability")).toContainText("未知");
    await expect(page.getByTestId("vr-unsupported-claims-list")).toContainText("无法支持，不会出现在成片里");
    await expect(page.getByTestId("vr-preview-restricted-banner")).toBeVisible();

    await assertRedlines(page, "replication-detail-1440");
    await page.setViewportSize({ width: 1024, height: 768 });
    await assertRedlines(page, "replication-detail-1024");

    // Freeze contract -> Adapt -> Approve (confirm dialog) -> Create project.
    await page.getByRole("combobox", { name: "选择商品" }).click();
    await page.getByRole("option", { name: "便携保温杯" }).click();
    await page.getByRole("checkbox", { name: "6 小时保温" }).click();
    await page.getByTestId("vr-freeze-submit-btn").click();
    await expect(page.getByTestId("vr-contract-frozen-card")).toBeVisible();

    await page.getByTestId("vr-adapt-btn").click();
    await expect(page.getByTestId("vr-originality-report")).toContainText("通过防照搬检查");
    await expect(page.getByTestId("vr-storyboard-review-card")).toBeVisible();

    await page.getByTestId("vr-storyboard-approve-btn").click();
    await expect(page.getByRole("dialog", { name: "确认批准分镜草稿" })).toBeVisible();
    await page.getByRole("dialog").getByRole("button", { name: "批准分镜" }).click();
    await expect(page.getByTestId("vr-create-project-btn")).toBeEnabled();

    await page.getByTestId("vr-create-project-btn").click();
    await expect(page.getByTestId("project-workspace-page")).toBeVisible();

    idemAuditor.assertAllObservedWithKeys([
      "POST /api/v1/viral-replications",
      "POST /api/v1/viral-replications/{id}/decompose",
      "POST /api/v1/viral-replications/{id}/contract/freeze",
      "POST /api/v1/viral-replications/{id}/adapt",
      "POST /api/v1/viral-replications/{id}/create-project",
      "POST /api/v1/storyboards/{id}/approval-events",
    ]);
    expect(consoleErrors.filter((e) => !e.includes("401") && !e.includes("403"))).toEqual([]);
  });

  test("batch variants flow: estimate, single SSE, 100-variant scroll, compare, paused resume, partial & cancel", async ({
    page,
  }) => {
    const idemAuditor = installIdempotencyKeyAuditor(page);
    await mockMetadataFlags(page);
    let batchSseCount = 0;
    let projectSseCount = 0;
    let currentBatch = buildBatchDetail({
      variants: Array.from({ length: 100 }, (_, i) => ({
        project_id: `v-${i + 1}`,
        label: `变体 ${i + 1}`,
        status: i % 3 === 0 ? "completed" : i % 3 === 1 ? "running" : "draft",
        aspect_ratio: i % 2 === 0 ? "9:16" : "16:9",
        credits_settled: i % 3 === 0 ? 400 : 0,
        credits_reserved: i % 3 === 1 ? 400 : 0,
        delivery_envelope_ready: i % 3 === 0,
      })),
      variant_count: 100,
    });

    await page.route("**/api/v1/studio/batches/estimate", async (route) => {
      expect(route.request().headers()["x-csrf-token"]).toBeTruthy();
      await route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify({
          variant_count: 2,
          estimated_credits: 840,
          gross_credits_without_sharing: 1000,
          shared_savings_credits: 160,
          price_card_version: "sell-provisional-v2",
          provisional: true,
          available_credits: 200,
          sufficient_balance: false,
        }),
      });
    });
    await page.route("**/api/v1/studio/batches", async (route) => {
      if (route.request().method() === "POST") {
        expect(route.request().headers()["idempotency-key"]).toBeTruthy();
        await route.fulfill({ status: 201, contentType: "application/json", body: JSON.stringify(currentBatch) });
        return;
      }
      await route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify({ items: [currentBatch], next_cursor: null, has_more: false }),
      });
    });
    await page.route(`**/api/v1/studio/batches/${BATCH_ID}`, async (route) => {
      await route.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify(currentBatch) });
    });
    await page.route(`**/api/v1/studio/batches/${BATCH_ID}/events/stream*`, async (route) => {
      batchSseCount += 1;
      await route.fulfill({
        status: 200,
        headers: { "Content-Type": "text/event-stream" },
        body: `retry: 60000\nid: 1\nevent: batch.progress\ndata: ${JSON.stringify({ sequence: 1, event_type: "batch.progress" })}\n\n`,
      });
    });
    await page.route(`**/api/v1/studio/batches/${BATCH_ID}/resume`, async (route) => {
      currentBatch = buildBatchDetail({ status: "running" });
      await route.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify(currentBatch) });
    });
    await page.route(`**/api/v1/studio/batches/${BATCH_ID}/cancel`, async (route) => {
      currentBatch = buildBatchDetail({ status: "cancelled" });
      await route.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify(currentBatch) });
    });
    await page.route("**/api/v1/video-projects/*/events/stream*", async (route) => {
      projectSseCount += 1;
      await route.fulfill({ status: 200, headers: { "Content-Type": "text/event-stream" }, body: ": keep\n\n" });
    });
    await page.route("**/api/v1/studio/products*", async (route) => {
      if (route.request().url().includes(`/products/${PRODUCT_ID}`)) {
        await route.fulfill({
          status: 200,
          contentType: "application/json",
          body: JSON.stringify({
            id: PRODUCT_ID,
            title: "便携保温杯",
            facts: [{ id: FACT_ID, claim: "6 小时保温", status: "confirmed" }],
          }),
        });
        return;
      }
      await route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify({
          items: [
            {
              product_id: PRODUCT_ID,
              title: "便携保温杯",
              fact_counts: { confirmed: 1 },
              thumbnail_url: null,
              updated_at: "2026-12-30T00:00:00Z",
            },
          ],
          next_cursor: null,
          has_more: false,
        }),
      });
    });

    await page.setViewportSize({ width: 1440, height: 900 });
    await login(page, "/create?mode=batch");
    await expect(page.getByTestId("create-batch-panel")).toBeVisible();
    await page.getByRole("combobox", { name: "选择商品" }).click();
    await page.getByRole("option", { name: "便携保温杯" }).click();
    await page.getByLabel("开头文案（每行一条）").fill("开头一\n开头二");
    await page.getByRole("checkbox", { name: "6 小时保温" }).click();
    await page.getByTestId("batch-estimate-btn").click();

    await expect(page.getByTestId("batch-estimate-summary")).toContainText("约 420 点/个（均摊参考）");
    await expect(page.getByTestId("batch-insufficient-balance-warning")).toContainText("余额不够跑完整批");

    await page.getByTestId("batch-submit-btn").click();
    await expect(page.getByTestId("batch-detail-page")).toBeVisible();
    await expect(page.getByTestId("batch-stream-badge")).toHaveText(/实时进度（单连接）|正在重新同步/);
    await expect.poll(() => batchSseCount).toBe(1);
    expect(projectSseCount).toBe(0);

    // Verify 100 variants windowed DOM count stays bounded initially.
    const initialCards = await page.locator('[data-testid^="batch-variant-card-"]').count();
    expect(initialCards).toBe(24);
    await page.getByTestId("batch-show-more-variants-btn").click();
    const expandedCards = await page.locator('[data-testid^="batch-variant-card-"]').count();
    expect(expandedCards).toBe(48);

    // Compare 2 variants.
    await page.getByRole("checkbox", { name: "变体 1", exact: true }).click();
    await page.getByRole("checkbox", { name: "变体 2", exact: true }).click();
    await page.getByTestId("batch-compare-btn").click();
    await expect(page.getByTestId("batch-compare-panel")).toBeVisible();
    await page.getByTestId("batch-compare-close-btn").click();

    await assertRedlines(page, "batch-detail-1440");

    // Cancel batch confirmation.
    await page.getByTestId("batch-cancel-btn").click();
    await expect(page.getByRole("dialog", { name: "确认取消整个批次" })).toBeVisible();
    await page.getByRole("dialog").getByRole("button", { name: "取消整批" }).click();
    await expect(page.getByTestId("batch-status-badge")).toContainText("已取消");
    idemAuditor.assertAllObservedWithKeys(["POST /api/v1/studio/batches"]);
  });

  test("multi-aspect drawer, quota card, and feature flags disabled return 404", async ({
    page,
  }) => {
    const idemAuditor = installIdempotencyKeyAuditor(page);
    await mockMetadataFlags(page);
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
    await page.route(`**/api/v1/studio/video-projects/${PROJECT_ID}/derive-aspect-ratios`, async (route) => {
      expect(route.request().headers()["idempotency-key"]).toBeTruthy();
      await route.fulfill({
        status: 201,
        contentType: "application/json",
        body: JSON.stringify({
          source_project_id: PROJECT_ID,
          derived: [
            { project_id: CHILD_PROJECT_ID, parent_project_id: PROJECT_ID, aspect_ratio: "16:9", mode: "crop_reframe", status: "completed", estimated_credits: 20, width: 1280, height: 720 },
          ],
          total_estimated_credits: 20,
          price_card_version: "sell-provisional-v2",
          provisional: true,
        }),
      });
    });
    await page.route(`**/api/v1/studio/video-projects/${CHILD_PROJECT_ID}`, async (route) => {
      await route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify({
          id: CHILD_PROJECT_ID,
          title: "派生 16:9",
          status: "completed",
          target_duration_seconds: 15,
          aspect_ratio: "16:9",
          gates: [],
          credits_reserved: 0,
          credits_settled: 20,
          credits_released: 0,
          provisional: true,
          latest_event_sequence: 1,
          final_video_url: `/api/v1/video-projects/${CHILD_PROJECT_ID}/artifact`,
          delivery_envelope_ready: true,
          created_at: "2026-12-30T00:00:00Z",
          updated_at: "2026-12-30T00:00:00Z",
        }),
      });
    });
    await page.route(`**/api/v1/video-projects/${PROJECT_ID}/events/stream*`, async (route) => {
      await route.fulfill({ status: 200, headers: { "Content-Type": "text/event-stream" }, body: ": keep\n\n" });
    });

    await page.setViewportSize({ width: 1440, height: 900 });
    await login(page, "/billing");
    await expect(page.getByTestId("billing-quotas-card")).toBeVisible();
    await expect(page.getByTestId("billing-quotas-card")).toContainText("3,200 / 5,000");
    await assertRedlines(page, "billing-quotas-1440");

    // Multi-aspect drawer flow from workspace.
    await page.goto(`/projects/${PROJECT_ID}`);
    await expect(page.getByTestId("btn-open-multi-aspect")).toBeVisible();
    await page.getByTestId("btn-open-multi-aspect").click();
    await expect(page.getByTestId("multi-aspect-drawer")).toBeVisible();
    await page.getByTestId("aspect-derive-submit-btn").click();
    await expect(page.getByRole("dialog", { name: "确认开始智能裁切派生" })).toBeVisible();
    await page.getByRole("dialog").getByRole("button", { name: "确认派生" }).click();
    await expect(page.getByTestId("aspect-last-estimated")).toContainText("20");
    await expect(page.getByTestId(`aspect-child-${CHILD_PROJECT_ID}`)).toBeVisible();

    // Feature flags off -> 404 and zero entries.
    await mockMetadataFlags(page, {
      reference_video_intent: false,
      viral_replication: false,
      batch_variants: false,
      multi_aspect_ratio: false,
    });
    await page.goto("/create");
    await expect(page.getByTestId("create-page")).toBeVisible();
    await expect(page.getByRole("tab", { name: "参考视频" })).toHaveCount(0);
    await expect(page.locator("#create-batch-mode-toggle")).toHaveCount(0);
    await page.goto("/replications");
    await expect(page.getByRole("heading", { name: /404/ })).toBeVisible();
    await page.goto("/batches");
    await expect(page.getByRole("heading", { name: /404/ })).toBeVisible();
    await page.goto("/billing");
    await expect(page.getByTestId("billing-quotas-card")).toHaveCount(0);
    idemAuditor.assertAllObservedWithKeys([
      "POST /api/v1/studio/video-projects/{id}/derive-aspect-ratios",
    ]);
  });

  test("covers replication error codes, purged banner, batch paused/resume/partial, and quota alert", async ({
    page,
  }) => {
    const idemAuditor = installIdempotencyKeyAuditor(page);
    await mockMetadataFlags(page);

    let decomposeCode = "REFERENCE_RIGHTS_REQUIRED";
    let currentBatch = buildBatchDetail({
      status: "paused_insufficient_credits",
      pause_reason: "INSUFFICIENT_CREDITS",
    });

    await page.route(`**/api/v1/viral-replications/${JOB_ID}`, async (route) => {
      await route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify(
          buildReplicationDetail({
            status: "draft",
            has_rights_declaration: true,
            reference_purged: false,
            error_code: null,
          }),
        ),
      });
    });
    await page.route(`**/api/v1/viral-replications/${JOB_ID}/decompose`, async (route) => {
      await route.fulfill({
        status: 422,
        contentType: "application/problem+json",
        body: JSON.stringify({ code: decomposeCode, status: 422, detail: decomposeCode }),
      });
    });
    await page.route("**/api/v1/uploads/*/file*", async (route) => {
      await route.fulfill({ status: 403, contentType: "application/problem+json", body: JSON.stringify({ code: "UPLOAD_DOWNLOAD_RESTRICTED" }) });
    });

    await login(page, `/replications/${JOB_ID}`);
    await expect(page.getByTestId("vr-decompose-btn")).toBeVisible();

    for (const [code, text] of [
      ["REFERENCE_RIGHTS_REQUIRED", "请先勾选并确认参考视频权利声明"],
      ["REFERENCE_RIGHTS_BLOCKED", "未能通过权利校验"],
      ["REFERENCE_VIDEO_TOO_LONG", "时长超过系统上限"],
      ["REFERENCE_PROBE_FAILED", "无法读取参考视频信息"],
    ] as const) {
      decomposeCode = code;
      await page.getByTestId("vr-decompose-btn").click();
      await expect(page.getByTestId("vr-action-error")).toContainText(text);
    }

    // Purged reference video hides decompose action and renders purged banner.
    await page.route(`**/api/v1/viral-replications/${JOB_ID}`, async (route) => {
      await route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify(
          buildReplicationDetail({ status: "draft", reference_purged: true }),
        ),
      });
    });
    await page.reload();
    await expect(page.getByTestId("vr-purged-banner")).toBeVisible();
    await expect(page.getByTestId("vr-decompose-btn")).toHaveCount(0);

    // Paused batch -> quota exceeded alert on resume -> resume succeeds -> partial_completed.
    await page.route(`**/api/v1/studio/batches/${BATCH_ID}`, async (route) => {
      await route.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify(currentBatch) });
    });
    await page.route(`**/api/v1/studio/batches/${BATCH_ID}/events/stream*`, async (route) => {
      await route.fulfill({ status: 200, headers: { "Content-Type": "text/event-stream" }, body: ": keep\n\n" });
    });
    let resumeAttempts = 0;
    await page.route(`**/api/v1/studio/batches/${BATCH_ID}/resume`, async (route) => {
      resumeAttempts += 1;
      if (resumeAttempts === 1) {
        await route.fulfill({
          status: 429,
          contentType: "application/problem+json",
          body: JSON.stringify({ code: "QUOTA_BATCH_CREDITS_EXCEEDED", status: 429, detail: "limit" }),
        });
        return;
      }
      currentBatch = buildBatchDetail({ status: "partial_completed" });
      await route.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify(currentBatch) });
    });

    await page.goto(`/batches/${BATCH_ID}`);
    await expect(page.getByTestId("batch-paused-banner")).toBeVisible();
    await page.getByTestId("batch-resume-btn").click();
    await expect(page.getByTestId("quota-exceeded-alert")).toContainText("本批预计点数超过单批次上限");

    await page.getByTestId("batch-resume-btn").click();
    await expect(page.getByTestId("batch-partial-banner")).toBeVisible();
    idemAuditor.assertAllObservedWithKeys(["POST /api/v1/viral-replications/{id}/decompose"]);
  });
});
