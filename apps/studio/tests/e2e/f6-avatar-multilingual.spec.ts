import axe from "axe-core";
import { expect, test, type Page } from "./fixtures";
import { installIdempotencyKeyAuditor, type IdempotentPostRule } from "./helpers/idempotency";

const PROJECT_ID = "22222222-2222-4222-8222-222222222201";
const CHILD_PROJECT_ID = "88888888-8888-4888-8888-888888888801";
const PRODUCT_ID = "33333333-3333-4333-8333-333333333301";
const SHOT_ID = "55555555-5555-4555-8555-555555555501";
const AVATAR_ID = "66666666-6666-4666-8666-666666666601";
const VOICE_ID = "66666666-6666-4666-8666-666666666602";
const FACT_ID = "99999999-9999-4999-8999-999999999901";
const TRANS_ID = "77777777-7777-4777-8777-777777777701";

const F6_IDEMPOTENT_RULES: IdempotentPostRule[] = [
  {
    label: "POST /api/v1/products/{id}/fact-translations/generate",
    pattern: /^\/api\/v1\/products\/[^/]+\/fact-translations\/generate$/,
  },
  {
    label: "POST /api/v1/products/{id}/fact-translations/{tid}/confirm",
    pattern: /^\/api\/v1\/products\/[^/]+\/fact-translations\/[^/]+\/confirm$/,
  },
  {
    label: "POST /api/v1/studio/video-projects/{id}/derive-locales",
    pattern: /^\/api\/v1\/studio\/video-projects\/[^/]+\/derive-locales$/,
    skipWhenDryRun: true,
  },
  {
    label: "POST /api/v1/video-projects/{id}/shots/{sid}/generate",
    pattern: /^\/api\/v1\/video-projects\/[^/]+\/shots\/[^/]+\/generate$/,
  },
  {
    label: "POST /api/v1/video-projects/{id}/shots/{sid}/regenerate",
    pattern: /^\/api\/v1\/video-projects\/[^/]+\/shots\/[^/]+\/regenerate$/,
  },
  {
    label: "POST /api/v1/video-projects/{id}/shots/generate-all",
    pattern: /^\/api\/v1\/video-projects\/[^/]+\/shots\/generate-all$/,
  },
  {
    label: "POST /api/v1/video-projects/{id}/assemble",
    pattern: /^\/api\/v1\/video-projects\/[^/]+\/assemble$/,
  },
];

async function login(page: Page, targetPath: string) {
  await page.goto(targetPath);
  const loginLink = page.getByRole("link", { name: "使用 Sage 账号登录" });
  await expect(loginLink).toBeVisible();
  await loginLink.click();
}

async function assertRedlines(page: Page, label: string) {
  const hasAxe = await page.evaluate(() => Boolean((window as unknown as { axe?: typeof axe }).axe));
  if (!hasAxe) {
    await page.addScriptTag({ content: axe.source });
  }
  const result = await page.evaluate(async () => {
    const axeRes = await (window as unknown as { axe: typeof axe }).axe.run(document, {
      runOnly: ["wcag2a", "wcag2aa", "wcag21a", "wcag21aa", "wcag22aa"],
    });
    return {
      overflow: Math.max(0, document.documentElement.scrollWidth - window.innerWidth),
      violations: axeRes.violations.map((v) => `${v.id}(${v.nodes.length})`),
      nativeCheckbox: document.querySelectorAll('input[type="checkbox"], input[type="radio"]').length,
      nativeSelect: document.querySelectorAll("select").length,
    };
  });
  expect(result.overflow, `${label} overflow`).toBe(0);
  expect(result.violations, `${label} axe violations`).toEqual([]);
  expect(result.nativeCheckbox, `${label} native checkbox`).toBe(0);
  expect(result.nativeSelect, `${label} native select`).toBe(0);
}

async function installF6Routes(page: Page, options?: { avatarDubbing?: boolean; aiRegion?: string }) {
  const avatarDubbing = options?.avatarDubbing ?? true;
  const aiRegion = options?.aiRegion ?? "CN";
  let transStatus: "proposed" | "confirmed" = "proposed";
  let aiVisible = true;

  await page.route("**/api/v1/studio/metadata", async (route) => {
    await route.fulfill({
      status: 200,
      contentType: "application/json",
      body: JSON.stringify({
        durations_seconds: [15, 30],
        aspect_ratios: ["9:16", "16:9", "1:1"],
        quality_tiers: [{ key: "standard", label: "标准" }],
        transitions: [{ key: "none", label: "无转场" }],
        voices: [{ id: VOICE_ID, label: "Clear Studio Voice", language: "en-US" }],
        upload_limits: {
          image_max_bytes: 20 * 1024 * 1024,
          video_max_bytes: 200 * 1024 * 1024,
          image_mime_types: ["image/png", "image/jpeg", "image/webp"],
          video_mime_types: ["video/mp4"],
        },
        feature_flags: {
          reference_video_intent: false,
          viral_replication: false,
          batch_variants: false,
          multi_aspect_ratio: false,
          avatar_dubbing: avatarDubbing,
          ticket_auth: false,
        },
        links: { billing_manage_url: null, help_url: null, terms_url: null, privacy_url: null },
      }),
    });
  });

  await page.route(`**/api/v1/video-projects/${PROJECT_ID}/events/stream*`, async (route) => {
    await route.fulfill({
      status: 200,
      headers: { "Content-Type": "text/event-stream; charset=utf-8" },
      body: ": heartbeat\n\n",
    });
  });

  const minimalMp4 = Buffer.from(
    "AAAAHGZ0eXBpc29tAAACAGlzb21pc28ybXA0MQAAAHRtb292AAAAbG12aGQAAAAAAAAAAAAAAAAAAAPoAAA6mAABAAABAAAAAAAAAAAAAAAAAQAAAAAAAAAAAAAAAAAAAAEAAAAAAAAAAAAAAAAAAEAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAC",
    "base64",
  );
  await page.route("**/api/v1/video-projects/*/artifact*", async (route) => {
    await route.fulfill({ status: 200, contentType: "video/mp4", body: minimalMp4 });
  });

  await page.route(`**/api/v1/studio/video-projects/${PROJECT_ID}`, async (route) => {
    await route.fulfill({
      status: 200,
      contentType: "application/json",
      body: JSON.stringify({
        id: PROJECT_ID,
        title: "Demo Avatar Project",
        status: "completed",
        target_duration_seconds: 15,
        aspect_ratio: "9:16",
        product_id: PRODUCT_ID,
        product_title: "Demo Product",
        is_legacy_single_clip: false,
        gates: [
          { gate_key: "script", status: "approved", updated_at: "2026-12-31T00:00:00Z" },
          { gate_key: "keyframes", status: "approved", updated_at: "2026-12-31T00:00:00Z" },
          { gate_key: "clips", status: "approved", updated_at: "2026-12-31T00:00:00Z" },
          { gate_key: "final", status: "approved", updated_at: "2026-12-31T00:00:00Z" },
        ],
        credits_reserved: 0,
        credits_settled: 300,
        credits_released: 0,
        provisional: true,
        latest_event_sequence: 0,
        final_video_url: `/api/v1/video-projects/${PROJECT_ID}/artifact`,
        delivery_envelope_ready: true,
        language: "zh-CN",
        source_locale: null,
        context_pointers: {
          tenant_id: "t-1",
          scope_id: null,
          matter_id: null,
          case_id: null,
          metric_version: null,
        },
        error_code: null,
        ai_disclosure: {
          required: true,
          implicit_metadata_applied: true,
          visible_badge_applied: aiVisible,
          badge_text: aiRegion === "CN" ? "AI 生成" : "AI-generated",
          target_region: aiRegion,
          policy_version: "avatar-rights-v1",
          user_opted_out_visible_badge: !aiVisible,
        },
        created_at: "2026-12-31T00:00:00Z",
        updated_at: "2026-12-31T00:00:00Z",
      }),
    });
  });

  await page.route(`**/api/v1/studio/video-projects/${PROJECT_ID}/ai-disclosure`, async (route) => {
    const body = route.request().postDataJSON() as {
      visible_badge: boolean;
      acknowledge_disclosure_responsibility: boolean;
    };
    if (aiRegion === "CN" && !body.visible_badge) {
      await route.fulfill({
        status: 422,
        contentType: "application/problem+json",
        body: JSON.stringify({
          type: "/problems/ai-disclosure-required",
          title: "Required",
          status: 422,
          detail: "Required in CN",
          code: "AI_DISCLOSURE_BADGE_REQUIRED_FOR_REGION",
          request_id: "req-cn",
        }),
      });
      return;
    }
    aiVisible = body.visible_badge;
    await route.fulfill({
      status: 200,
      contentType: "application/json",
      body: JSON.stringify({
        required: true,
        implicit_metadata_applied: true,
        visible_badge_applied: aiVisible,
        badge_text: aiVisible ? (aiRegion === "CN" ? "AI 生成" : "AI-generated") : null,
        target_region: aiRegion,
        policy_version: "avatar-rights-v1",
        user_opted_out_visible_badge: !aiVisible,
      }),
    });
  });

  await page.route(`**/api/v1/video-projects/${PROJECT_ID}/shots`, async (route) => {
    if (route.request().method() === "GET") {
      await route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify({
          project_id: PROJECT_ID,
          total_duration_seconds: 5,
          is_legacy_single_clip: false,
          items: [
            {
              id: SHOT_ID,
              position: 1,
              visual_prompt: "Presenter holds bottle",
              voiceover_text: "Gentle care for sensitive skin",
              caption_text: "Gentle care",
              duration_seconds: 5,
              transition_type: "none",
              bound_fact_ids: [FACT_ID],
              bound_facts: [{ fact_id: FACT_ID, claim: "Gentle care", status: "confirmed" }],
              status: "pending",
              current_version: 1,
              keyframe_url: null,
              clip_url: null,
              credits_used: 0,
              invalidated_downstream: false,
              shot_kind: "avatar_talking_head",
              avatar_asset_id: AVATAR_ID,
              avatar_owner_scope: "platform",
              voice_asset_id: VOICE_ID,
              voice_owner_scope: "platform",
              locale: "en-US",
              target_region: "US",
              lip_sync_enabled: true,
              updated_at: "2026-12-31T00:00:00Z",
            },
          ],
        }),
      });
      return;
    }
    await route.continue();
  });

  await page.route("**/api/v1/studio/talent-assets*", async (route) => {
    await route.fulfill({
      status: 200,
      contentType: "application/json",
      body: JSON.stringify({
        items: [
          {
            id: AVATAR_ID,
            owner_scope: "platform",
            asset_code: "av-01",
            subject_type: "avatar_likeness",
            display_label: "Studio Presenter A",
            supported_locales: ["zh-CN", "en-US"],
            allowed_shot_kinds: ["avatar_talking_head", "product_holding_live"],
            allowed_regions: ["CN", "US", "GLOBAL"],
            rights_status: "authorized",
            review_status: "approved",
            rights_expires_at: "2099-12-31T00:00:00Z",
            ai_disclosure_required: true,
            consent_policy_version: "avatar-rights-v1",
          },
          {
            id: VOICE_ID,
            owner_scope: "platform",
            asset_code: "vc-01",
            subject_type: "voice",
            display_label: "Clear Studio Voice",
            supported_locales: ["zh-CN", "en-US"],
            allowed_shot_kinds: ["standard_gen", "avatar_talking_head", "product_holding_live"],
            allowed_regions: ["CN", "US", "GLOBAL"],
            rights_status: "authorized",
            review_status: "approved",
            rights_expires_at: "2099-12-31T00:00:00Z",
            ai_disclosure_required: true,
            consent_policy_version: "avatar-rights-v1",
          },
          {
            id: "expired-av",
            owner_scope: "platform",
            asset_code: "av-exp",
            subject_type: "avatar_likeness",
            display_label: "Expired Presenter",
            supported_locales: ["zh-CN", "en-US"],
            allowed_shot_kinds: ["avatar_talking_head"],
            allowed_regions: ["CN", "US"],
            rights_status: "authorized",
            review_status: "approved",
            rights_expires_at: "2020-01-01T00:00:00Z",
            ai_disclosure_required: true,
            consent_policy_version: "avatar-rights-v1",
          },
        ],
        supported_locales: ["zh-CN", "en-US"],
        tenant_upload_enabled: false,
      }),
    });
  });

  await page.route(
    new RegExp(`/api/v1/products/${PRODUCT_ID}/fact-translations(/|$|\\?)`),
    async (route) => {
    const req = route.request();
    const url = req.url();
    if (req.method() === "GET") {
      await route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify({
          items: [
            {
              id: TRANS_ID,
              fact_id: FACT_ID,
              snapshot_id: "snap-1",
              locale: "en-US",
              version: transStatus === "confirmed" ? 2 : 1,
              source_claim_sha256: "a".repeat(64),
              translated_claim: "Gentle comfort for sensitive skin",
              status: transStatus,
              origin: transStatus === "confirmed" ? "human_edited" : "machine_draft",
              confirmed_by: transStatus === "confirmed" ? "u-1" : null,
              confirmed_at: transStatus === "confirmed" ? "2026-12-31T00:00:00Z" : null,
              created_at: "2026-12-31T00:00:00Z",
            },
          ],
          price_card_version: "sell-provisional-v3",
          provisional: true,
        }),
      });
      return;
    }
    if (url.endsWith("/generate")) {
      await route.fulfill({
        status: 201,
        contentType: "application/json",
        body: JSON.stringify({
          items: [],
          price_card_version: "sell-provisional-v3",
          provisional: true,
          credits_charged: 15,
        }),
      });
      return;
    }
    if (url.endsWith("/confirm")) {
      transStatus = "confirmed";
      await route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify({
          id: TRANS_ID,
          fact_id: FACT_ID,
          snapshot_id: "snap-1",
          locale: "en-US",
          version: 2,
          source_claim_sha256: "a".repeat(64),
          translated_claim: "Gentle comfort for sensitive skin",
          status: "confirmed",
          origin: "human_edited",
          confirmed_by: "u-1",
          confirmed_at: "2026-12-31T00:00:00Z",
          created_at: "2026-12-31T00:00:00Z",
        }),
      });
      return;
    }
    await route.continue();
  });

  await page.route("**/api/v1/video-projects/*/shots/*/generate", async (route) => {
    await route.fulfill({
      status: 202,
      contentType: "application/json",
      body: JSON.stringify({
        project_id: PROJECT_ID,
        shot_id: SHOT_ID,
        version: 1,
        status: "queued",
        credits_reserved: 300,
        provisional: true,
      }),
    });
  });

  await page.route("**/api/v1/video-projects/*/shots/generate-all", async (route) => {
    await route.fulfill({
      status: 202,
      contentType: "application/json",
      body: JSON.stringify({
        project_id: PROJECT_ID,
        dispatched: [],
        queued_shot_ids: [],
        total_credits_reserved: 300,
        provisional: true,
      }),
    });
  });
}

test.describe("F6 Avatar & Multilingual E2E", () => {
  test("happy path end-to-end with dual-viewport redlines and Idempotency-Key audit", async ({
    page,
  }) => {
    const consoleErrors: string[] = [];
    const auditor = installIdempotencyKeyAuditor(page, F6_IDEMPOTENT_RULES);

    await installF6Routes(page, { avatarDubbing: true, aiRegion: "CN" });
    await page.setViewportSize({ width: 1440, height: 900 });
    await login(page, `/projects/${PROJECT_ID}`);
    await expect(page.getByTestId("project-workspace-page")).toBeVisible();
    await expect(page.getByTestId("shot-kind-badge")).toBeVisible();

    page.on("console", (msg) => {
      if (msg.type() === "error") consoleErrors.push(msg.text());
    });
    page.on("pageerror", (err) => consoleErrors.push(err.message));

    await page.addScriptTag({ content: axe.source });

    // Open shot detail drawer and verify talent section + expired excluded + provisional estimate
    await page.getByTestId(`shot-edit-${SHOT_ID}`).click();
    await expect(page.getByTestId("shot-detail-drawer")).toBeVisible();
    await expect(page.getByTestId("shot-talent-section")).toBeVisible();
    await expect(page.getByTestId("shot-talent-estimate")).toContainText("304");
    await expect(page.getByTestId("shot-talent-estimate")).toContainText("暂定");
    await page.getByTestId("drawer-close-btn").click();

    // Verify AI disclosure CN mandatory checkbox
    const disclosure = page.getByTestId("ai-disclosure-control");
    await expect(disclosure).toBeVisible();
    await expect(disclosure.getByRole("checkbox")).toBeDisabled();
    await assertRedlines(page, "workspace-1440");

    // Generate single shot (idempotency-checked)
    await page.getByTestId(`shot-gen-${SHOT_ID}`).click();

    // Translations tab: generate -> edit/confirm
    await page.goto(`/products/${PRODUCT_ID}?tab=translations`);
    await expect(page.getByTestId("fact-translations-tab")).toBeVisible();
    await assertRedlines(page, "translations-1440");
    await page.getByTestId("btn-generate-translations").click();
    await expect(page.getByTestId("translations-charged-banner")).toBeVisible();
    await page.getByTestId(`btn-confirm-${TRANS_ID}`).click();
    await expect(page.getByTestId(`translation-row-${TRANS_ID}`)).toHaveAttribute(
      "data-status",
      "confirmed",
    );

    // Locale derivation: dry_run estimate -> derive -> preview/download child
    await page.goto(`/projects/${PROJECT_ID}/locales`);
    await expect(page.getByTestId("locale-derivation-page")).toBeVisible();
    await page.getByRole("combobox", { name: "授权音色（必选）" }).click();
    await page.getByRole("option", { name: /Clear Studio Voice/ }).click();
    await page.getByTestId("btn-estimate-derive").click();
    await expect(page.getByTestId("locale-derivation-page")).toContainText("55");
    await expect(page.getByTestId("locale-derivation-page")).toContainText("暂定");
    await expect(page.getByTestId("btn-submit-derive")).toBeEnabled();
    await page.getByTestId("btn-submit-derive").click();
    await expect(page.getByTestId(`derived-child-${CHILD_PROJECT_ID}`)).toBeVisible();
    await expect(page.getByTestId(`btn-preview-child-${CHILD_PROJECT_ID}`)).toBeVisible();
    await expect(page.getByTestId(`btn-download-child-${CHILD_PROJECT_ID}`)).toBeVisible();
    await assertRedlines(page, "locales-1440");

    await page.setViewportSize({ width: 1024, height: 768 });
    await assertRedlines(page, "locales-1024");

    auditor.assertAllObservedWithKeys([
      "POST /api/v1/video-projects/{id}/shots/{sid}/generate",
      "POST /api/v1/products/{id}/fact-translations/generate",
      "POST /api/v1/products/{id}/fact-translations/{tid}/confirm",
      "POST /api/v1/studio/video-projects/{id}/derive-locales",
    ]);
    expect(consoleErrors).toEqual([]);
  });

  test("audits generate-all, regenerate, and assemble Idempotency-Key headers and maps TALENT_LICENSE_EXPIRED in drawer", async ({
    page,
  }) => {
    const auditor = installIdempotencyKeyAuditor(page, F6_IDEMPOTENT_RULES);
    await installF6Routes(page, { avatarDubbing: true, aiRegion: "US" });

    // Override project to active non-terminal state so generate-all is available
    await page.route(`**/api/v1/studio/video-projects/${PROJECT_ID}`, async (route) => {
      await route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify({
          id: PROJECT_ID,
          title: "Active Avatar Project",
          status: "in_progress",
          target_duration_seconds: 15,
          aspect_ratio: "9:16",
          product_id: PRODUCT_ID,
          product_title: "Demo Product",
          is_legacy_single_clip: false,
          gates: [
            { gate_key: "script", status: "approved", updated_at: "2026-12-31T00:00:00Z" },
            { gate_key: "keyframes", status: "approved", updated_at: "2026-12-31T00:00:00Z" },
            { gate_key: "clips", status: "pending", updated_at: "2026-12-31T00:00:00Z" },
            { gate_key: "final", status: "pending", updated_at: "2026-12-31T00:00:00Z" },
          ],
          credits_reserved: 0,
          credits_settled: 0,
          credits_released: 0,
          provisional: true,
          latest_event_sequence: 0,
          final_video_url: null,
          delivery_envelope_ready: false,
          context_pointers: {
            tenant_id: "t-1",
            scope_id: null,
            matter_id: null,
            case_id: null,
            metric_version: null,
          },
          error_code: null,
          created_at: "2026-12-31T00:00:00Z",
          updated_at: "2026-12-31T00:00:00Z",
        }),
      });
    });

    await page.route(`**/api/v1/video-projects/${PROJECT_ID}/shots/${SHOT_ID}`, async (route) => {
      if (route.request().method() === "PATCH") {
        await route.fulfill({
          status: 422,
          contentType: "application/problem+json",
          body: JSON.stringify({
            type: "/problems/talent-license-expired",
            title: "License expired",
            status: 422,
            detail: "Raw English license expired detail must not leak",
            code: "TALENT_LICENSE_EXPIRED",
            request_id: "req-lic-exp",
          }),
        });
        return;
      }
      await route.continue();
    });

    await page.route(`**/api/v1/video-projects/${PROJECT_ID}/shots/${SHOT_ID}/regenerate`, async (route) => {
      await route.fulfill({
        status: 202,
        contentType: "application/json",
        body: JSON.stringify({
          project_id: PROJECT_ID,
          shot_id: SHOT_ID,
          version: 2,
          status: "queued",
          credits_reserved: 300,
          provisional: true,
        }),
      });
    });

    await page.route(`**/api/v1/video-projects/${PROJECT_ID}/assemble`, async (route) => {
      await route.fulfill({
        status: 202,
        contentType: "application/json",
        body: JSON.stringify({
          project_id: PROJECT_ID,
          status: "assembling",
          credits_reserved: 0,
          provisional: true,
        }),
      });
    });

    await login(page, `/projects/${PROJECT_ID}`);
    await expect(page.getByTestId("project-workspace-page")).toBeVisible();

    // 1. Trigger generate-all (idempotency checked)
    await expect(page.getByTestId("btn-generate-all")).toBeVisible();
    const genAllReq = page.waitForRequest(
      (req) => req.method() === "POST" && new URL(req.url()).pathname.endsWith("/shots/generate-all"),
    );
    await page.getByTestId("btn-generate-all").click();
    await genAllReq;

    // 2. Open drawer and verify TALENT_LICENSE_EXPIRED is mapped without leaking raw English detail
    await page.getByTestId(`shot-edit-${SHOT_ID}`).click();
    await expect(page.getByTestId("shot-detail-drawer")).toBeVisible();
    await page.getByTestId("drawer-save-btn").click();
    const saveError = page.getByTestId("drawer-save-error");
    await expect(saveError).toBeVisible();
    await expect(saveError).toContainText("授权已过期");
    await expect(saveError).not.toContainText("Raw English license expired detail must not leak");
    await page.getByTestId("drawer-close-btn").click();

    // 3. Reload with shot succeeded so assemble and regenerate buttons are enabled
    await page.route(`**/api/v1/video-projects/${PROJECT_ID}/shots`, async (route) => {
      if (route.request().method() === "GET") {
        await route.fulfill({
          status: 200,
          contentType: "application/json",
          body: JSON.stringify({
            project_id: PROJECT_ID,
            total_duration_seconds: 5,
            is_legacy_single_clip: false,
            items: [
              {
                id: SHOT_ID,
                position: 1,
                visual_prompt: "Presenter holds bottle",
                voiceover_text: "Gentle care for sensitive skin",
                caption_text: "Gentle care",
                duration_seconds: 5,
                transition_type: "none",
                bound_fact_ids: [FACT_ID],
                bound_facts: [{ fact_id: FACT_ID, claim: "Gentle care", status: "confirmed" }],
                status: "succeeded",
                current_version: 1,
                keyframe_url: null,
                clip_url: `/api/v1/video-projects/${PROJECT_ID}/artifact`,
                credits_used: 300,
                invalidated_downstream: false,
                shot_kind: "avatar_talking_head",
                avatar_asset_id: AVATAR_ID,
                avatar_owner_scope: "platform",
                voice_asset_id: VOICE_ID,
                voice_owner_scope: "platform",
                locale: "en-US",
                target_region: "US",
                lip_sync_enabled: true,
                updated_at: "2026-12-31T00:00:00Z",
              },
            ],
          }),
        });
        return;
      }
      await route.continue();
    });

    await page.goto(`/projects/${PROJECT_ID}`);
    await expect(page.getByTestId("project-workspace-page")).toBeVisible();

    await expect(page.getByTestId("btn-assemble-video")).toBeVisible();
    await page.getByTestId("btn-assemble-video").click();
    const confirmAssemble = page.getByRole("button", { name: "开始合成" });
    await expect(confirmAssemble).toBeVisible();
    const assembleReq = page.waitForRequest(
      (req) => req.method() === "POST" && new URL(req.url()).pathname.endsWith("/assemble"),
    );
    await confirmAssemble.click();
    await assembleReq;

    await expect(page.getByTestId(`shot-regen-${SHOT_ID}`)).toBeVisible();
    const regenReq = page.waitForRequest(
      (req) => req.method() === "POST" && new URL(req.url()).pathname.endsWith(`/shots/${SHOT_ID}/regenerate`),
    );
    await page.getByTestId(`shot-regen-${SHOT_ID}`).click();
    await regenReq;

    auditor.assertAllObservedWithKeys([
      "POST /api/v1/video-projects/{id}/shots/generate-all",
      "POST /api/v1/video-projects/{id}/shots/{sid}/regenerate",
      "POST /api/v1/video-projects/{id}/assemble",
    ]);
  });

  test("shows failed child error_code from summary list and TARGET_REGION_NOT_ENABLED on shot creation", async ({
    page,
  }) => {
    const FAILED_CHILD_ID = "88888888-8888-4888-8888-888888888899";
    await installF6Routes(page, { avatarDubbing: true, aiRegion: "US" });

    // Real StudioProjectSummary list item shape with error_code
    await page.route(`**/api/v1/studio/video-projects?parent_project_id=${PROJECT_ID}*`, async (route) => {
      await route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify({
          items: [
            {
              id: FAILED_CHILD_ID,
              title: "Demo Avatar Project [en-US] Failed",
              status: "failed",
              target_duration_seconds: 15,
              aspect_ratio: "9:16",
              shot_count: 1,
              credits_settled: 0,
              provisional: true,
              derivation_kind: "multilingual_dub",
              parent_project_id: PROJECT_ID,
              error_code: "TALENT_LICENSE_EXPIRED",
              created_at: "2026-12-31T00:00:00Z",
              updated_at: "2026-12-31T00:00:00Z",
            },
          ],
          next_cursor: null,
          has_more: false,
        }),
      });
    });

    await login(page, `/projects/${PROJECT_ID}/locales`);
    await expect(page.getByTestId("locale-derivation-page")).toBeVisible();
    const failedErr = page.getByTestId(`derived-child-error-${FAILED_CHILD_ID}`);
    await expect(failedErr).toBeVisible();
    await expect(failedErr).toContainText("授权已过期");
    await expect(failedErr.getByRole("button", { name: "更换音色" })).toBeVisible();

    // Verify TARGET_REGION_NOT_ENABLED on AddShotDialog (POST /shots)
    await page.route(`**/api/v1/studio/video-projects/${PROJECT_ID}`, async (route) => {
      await route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify({
          id: PROJECT_ID,
          title: "Active Avatar Project",
          status: "in_progress",
          target_duration_seconds: 15,
          aspect_ratio: "9:16",
          product_id: PRODUCT_ID,
          product_title: "Demo Product",
          language: "zh-CN",
          source_locale: null,
          is_legacy_single_clip: false,
          gates: [
            { gate_key: "script", status: "approved", updated_at: "2026-12-31T00:00:00Z" },
            { gate_key: "keyframes", status: "pending", updated_at: "2026-12-31T00:00:00Z" },
            { gate_key: "clips", status: "pending", updated_at: "2026-12-31T00:00:00Z" },
            { gate_key: "final", status: "pending", updated_at: "2026-12-31T00:00:00Z" },
          ],
          credits_reserved: 0,
          credits_settled: 0,
          credits_released: 0,
          provisional: true,
          latest_event_sequence: 0,
          final_video_url: null,
          delivery_envelope_ready: false,
          context_pointers: {
            tenant_id: "t-1",
            scope_id: null,
            matter_id: null,
            case_id: null,
            metric_version: null,
          },
          error_code: null,
          created_at: "2026-12-31T00:00:00Z",
          updated_at: "2026-12-31T00:00:00Z",
        }),
      });
    });
    await page.route(`**/api/v1/video-projects/${PROJECT_ID}/shots`, async (route) => {
      if (route.request().method() === "POST") {
        await route.fulfill({
          status: 422,
          contentType: "application/problem+json",
          body: JSON.stringify({
            type: "/problems/target-region-not-enabled",
            title: "Target region not enabled",
            status: 422,
            detail: "Raw English region error must not leak",
            code: "TARGET_REGION_NOT_ENABLED",
            request_id: "req-add-shot-reg",
          }),
        });
        return;
      }
      await route.continue();
    });

    await page.goto(`/projects/${PROJECT_ID}`);
    await expect(page.getByTestId("project-workspace-page")).toBeVisible();
    await page.getByTestId("btn-add-shot").click();
    await page.getByRole("button", { name: "添加镜头" }).click();
    await expect(page.getByRole("alert").first()).toContainText("该地区暂未开放数字人与多语言投放。");
  });

  test("hides all entries and returns 404 on /projects/:id/locales when avatar_dubbing is off", async ({
    page,
  }) => {
    await installF6Routes(page, { avatarDubbing: false });
    await login(page, `/projects/${PROJECT_ID}/locales`);
    await expect(page.getByRole("heading", { level: 1 })).toHaveText(/404/);
    await expect(page.getByTestId("locale-derivation-page")).toHaveCount(0);

    await page.goto(`/products/${PRODUCT_ID}?tab=translations`);
    await expect(page.getByTestId("product-detail-page")).toBeVisible();
    await expect(page.getByTestId("fact-translations-tab")).toHaveCount(0);
  });
});
