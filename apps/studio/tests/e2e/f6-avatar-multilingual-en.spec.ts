import { expect, test } from "./fixtures";

const PROJECT_ID = "22222222-2222-4222-8222-222222222201";
const PRODUCT_ID = "33333333-3333-4333-8333-333333333301";
const VOICE_ID = "66666666-6666-4666-8666-666666666602";
const CJK_RE = /[\u3400-\u4dbf\u4e00-\u9fff]/g;

test.describe("F6 English mode completion", () => {
  test("renders translations and locale derivation routes in en-US with zero CJK leaks or overflow", async ({
    page,
  }) => {
    const consoleErrors: string[] = [];
    await page.route("**/api/v1/studio/metadata", async (route) => {
      await route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify({
          durations_seconds: [15, 30],
          aspect_ratios: ["9:16"],
          quality_tiers: [{ key: "standard", label: "Standard" }],
          transitions: [{ key: "none", label: "None" }],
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
    await page.route(`**/api/v1/products/${PRODUCT_ID}/fact-translations*`, async (route) => {
      await route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify({
          items: [
            {
              id: "tr-en-1",
              fact_id: "f-en-1",
              snapshot_id: "snap-1",
              locale: "en-US",
              version: 1,
              source_claim_sha256: "a".repeat(64),
              translated_claim: "Gentle comfort for everyday use",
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
    await page.route("**/api/v1/studio/talent-assets*", async (route) => {
      await route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify({
          items: [
            {
              id: VOICE_ID,
              owner_scope: "platform",
              asset_code: "vc-1",
              subject_type: "voice",
              display_label: "Clear Studio Voice",
              supported_locales: ["en-US"],
              allowed_shot_kinds: ["standard_gen", "avatar_talking_head"],
              allowed_regions: ["US"],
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
    await page.route(`**/api/v1/studio/video-projects?parent_project_id=${PROJECT_ID}*`, async (route) => {
      await route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify({ items: [], next_cursor: null, has_more: false }),
      });
    });
    await page.route(`**/api/v1/studio/video-projects/${PROJECT_ID}`, async (route) => {
      await route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify({
          id: PROJECT_ID,
          title: "Portable Mug 15s Vertical",
          status: "completed",
          target_duration_seconds: 15,
          aspect_ratio: "9:16",
          product_id: PRODUCT_ID,
          product_title: "Demo Product",
          is_legacy_single_clip: false,
          gates: [],
          credits_reserved: 0,
          credits_settled: 300,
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

    await page.setViewportSize({ width: 1440, height: 900 });
    await page.goto(`/products/${PRODUCT_ID}?tab=translations`);
    await page.getByRole("link", { name: "使用 Sage 账号登录" }).click();
    await expect(page.getByTestId("fact-translations-tab")).toBeVisible();

    page.on("console", (msg) => {
      if (msg.type() === "error") consoleErrors.push(msg.text());
    });

    // Switch to English via account menu
    const trigger = page.locator('button[aria-label*="打开账户菜单"], button[aria-label*="Open account menu"]').first();
    await trigger.click();
    await page.getByRole("button", { name: "English" }).click();
    await expect(page.locator("html")).toHaveAttribute("lang", "en-US");
    await page.keyboard.press("Escape");

    // Check locale derivation page in English
    await page.evaluate((path) => {
      window.history.pushState({}, "", path);
      window.dispatchEvent(new PopStateEvent("popstate"));
    }, `/projects/${PROJECT_ID}/locales`);
    await expect(page.getByTestId("locale-derivation-page")).toBeVisible();

    const text = await page.getByTestId("locale-derivation-page").innerText();
    expect(text.match(CJK_RE) ?? []).toEqual([]);
    const overflow = await page.evaluate(
      () => Math.max(0, document.documentElement.scrollWidth - window.innerWidth),
    );
    expect(overflow).toBe(0);
    expect(consoleErrors).toEqual([]);
  });
});
