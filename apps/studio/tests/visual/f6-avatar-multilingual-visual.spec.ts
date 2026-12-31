import { expect, test, type Page } from "@playwright/test";

const PROJECT_ID = "22222222-2222-4222-8222-222222222201";
const PRODUCT_ID = "33333333-3333-4333-8333-333333333301";
const CHILD_ID = "88888888-8888-4888-8888-888888888801";
const VOICE_ID = "66666666-6666-4666-8666-666666666602";
const AVATAR_ID = "66666666-6666-4666-8666-666666666601";

const VIEWPORTS = [
  { name: "1440x900", width: 1440, height: 900 },
  { name: "1024x768", width: 1024, height: 768 },
] as const;

async function installVisualMocks(page: Page) {
  await page.route("**/api/v1/studio/metadata", async (route) => {
    await route.fulfill({
      status: 200,
      contentType: "application/json",
      body: JSON.stringify({
        durations_seconds: [15, 30],
        aspect_ratios: ["9:16"],
        quality_tiers: [{ key: "standard", label: "标准" }],
        transitions: [{ key: "none", label: "无转场" }],
        voices: [{ id: VOICE_ID, label: "Clear Studio Voice", language: "en-US" }],
        upload_limits: {
          image_max_bytes: 1000,
          video_max_bytes: 1000,
          image_mime_types: ["image/png"],
          video_mime_types: ["video/mp4"],
        },
        feature_flags: {
          reference_video_intent: false,
          viral_replication: false,
          batch_variants: false,
          multi_aspect_ratio: false,
          avatar_dubbing: true,
          ticket_auth: false,
        },
        links: { billing_manage_url: null, help_url: null, terms_url: null, privacy_url: null },
      }),
    });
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
            allowed_shot_kinds: ["avatar_talking_head"],
            allowed_regions: ["CN", "US"],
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
            allowed_shot_kinds: ["standard_gen", "avatar_talking_head"],
            allowed_regions: ["CN", "US"],
            rights_status: "authorized",
            review_status: "approved",
            rights_expires_at: "2099-12-31T00:00:00Z",
            ai_disclosure_required: true,
            consent_policy_version: "avatar-rights-v1",
          },
        ],
        supported_locales: ["zh-CN", "en-US"],
        tenant_upload_enabled: false,
      }),
    });
  });

  await page.route(`**/api/v1/products/${PRODUCT_ID}/fact-translations*`, async (route) => {
    await route.fulfill({
      status: 200,
      contentType: "application/json",
      body: JSON.stringify({
        items: [
          {
            id: "tr-v-1",
            fact_id: "f-v-1",
            snapshot_id: "snap-1",
            locale: "en-US",
            version: 1,
            source_claim_sha256: "a".repeat(64),
            translated_claim: "Gentle care for sensitive skin",
            status: "proposed",
            origin: "machine_draft",
            confirmed_by: null,
            confirmed_at: null,
            created_at: "2026-12-31T00:00:00Z",
          },
        ],
        price_card_version: "sell-provisional-v3",
        provisional: true,
      }),
    });
  });

  await page.route(`**/api/v1/studio/video-projects?parent_project_id=${PROJECT_ID}*`, async (route) => {
    await route.fulfill({
      status: 200,
      contentType: "application/json",
      body: JSON.stringify({
        items: [
          {
            id: CHILD_ID,
            title: "Demo Avatar Project [en-US]",
            status: "completed",
            target_duration_seconds: 15,
            aspect_ratio: "9:16",
            derivation_kind: "multilingual_dub",
            parent_project_id: PROJECT_ID,
            created_at: "2026-12-31T00:00:00Z",
            updated_at: "2026-12-31T00:00:00Z",
          },
        ],
        next_cursor: null,
        has_more: false,
      }),
    });
  });
}

test.describe("F6 visual baselines", () => {
  test("captures translations and locale derivation views", async ({ page }) => {
    await installVisualMocks(page);
    await page.goto(`/products/${PRODUCT_ID}?tab=translations`);
    await page.getByRole("link", { name: "使用 Sage 账号登录" }).click();
    await expect(page.getByTestId("fact-translations-tab")).toBeVisible();

    for (const vp of VIEWPORTS) {
      await page.setViewportSize({ width: vp.width, height: vp.height });
      await expect(page).toHaveScreenshot(`f6-translations-${vp.name}.png`, {
        fullPage: true,
        animations: "disabled",
      });
    }

    await page.goto(`/projects/${PROJECT_ID}/locales`);
    await expect(page.getByTestId("locale-derivation-page")).toBeVisible();

    for (const vp of VIEWPORTS) {
      await page.setViewportSize({ width: vp.width, height: vp.height });
      await expect(page).toHaveScreenshot(`f6-locales-${vp.name}.png`, {
        fullPage: true,
        animations: "disabled",
      });
    }
  });
});
