import { expect, test } from "./fixtures";

const CJK_RE = /[\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff]/;
const JOB_ID = "55555555-5555-4555-8555-555555555501";
const BATCH_ID = "66666666-6666-4666-8666-666666666601";

test.describe("F4 English mode completion", () => {
  test("new F4 routes render clean English copy with zero CJK leaks and zero overflow", async ({
    page,
  }) => {
    await page.route("**/api/v1/studio/metadata", async (route) => {
      await route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify({
          durations_seconds: [15, 30],
          aspect_ratios: ["9:16", "16:9", "1:1"],
          quality_tiers: [{ key: "standard", label: "Standard" }],
          transitions: [{ key: "none", label: "None" }],
          voices: [{ id: "v1", label: "Default", language: "en" }],
          upload_limits: {
            image_max_bytes: 20 * 1024 * 1024,
            video_max_bytes: 200 * 1024 * 1024,
            image_mime_types: ["image/png"],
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

    await page.route("**/api/v1/viral-replications", async (route) => {
      await route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify({
          items: [
            {
              job_id: JOB_ID,
              status: "decomposed",
              reference_upload_id: "u1",
              product_id: null,
              primary_mechanism: "proof-demonstration",
              target_duration_seconds: 15,
              aspect_ratio: "9:16",
              language: "en",
              sell_price_card_version: "sell-provisional-v2",
              provisional: true,
              storyboard_version_id: null,
              video_project_id: null,
              error_code: null,
              created_at: "2026-12-30T00:00:00Z",
              updated_at: "2026-12-30T00:00:00Z",
            },
          ],
          next_cursor: null,
          has_more: false,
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
          reference_upload_id: "u1",
          reference_sha256: "a".repeat(64),
          reference_duration_seconds: 12,
          reference_purged: false,
          product_id: null,
          target_duration_seconds: 15,
          aspect_ratio: "9:16",
          language: "en",
          sell_price_card_version: "sell-provisional-v2",
          provisional: true,
          has_rights_declaration: true,
          decompose_credits: 60,
          adapt_credits: 120,
          decomposition_summary: {
            primary_mechanism: "proof-demonstration",
            cut_count: 2,
            transcript_availability: "unavailable",
            timeline_segments: [{ start_seconds: 0, end_seconds: 3, dimension: "hook", availability: "observed" }],
            unknowns: ["lighting_ratio", "bgm_tempo"],
          },
          pattern_hypothesis: {
            invariant_elements: ["Lead with outcome"],
            replaceable_elements: ["Product visuals"],
            prohibited_elements: ["Original audio"],
          },
          fact_mapping_summary: {
            bound_count: 1,
            excluded_count: 0,
            unsupported_count: 1,
            unsupported_claims: ["Unverified claim"],
          },
          created_at: "2026-12-30T00:00:00Z",
          updated_at: "2026-12-30T00:00:00Z",
        }),
      });
    });

    await page.route("**/api/v1/studio/batches", async (route) => {
      await route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify({
          items: [
            {
              id: BATCH_ID,
              product_id: "p1",
              title: "Spring Batch EN",
              status: "partial_completed",
              pause_reason: null,
              variant_count: 2,
              estimated_credits: 800,
              credits_settled_total: 400,
              shared_artifact_count: 1,
              price_card_version: "sell-provisional-v2",
              provisional: true,
              latest_event_sequence: 1,
              variants: [
                { project_id: "v1", label: "Hook A", status: "completed", aspect_ratio: "9:16", credits_settled: 400, credits_reserved: 0, delivery_envelope_ready: true },
                { project_id: "v2", label: "Hook B", status: "failed", aspect_ratio: "16:9", credits_settled: 0, credits_reserved: 0, delivery_envelope_ready: false },
              ],
              created_at: "2026-12-30T00:00:00Z",
              updated_at: "2026-12-30T00:00:00Z",
            },
          ],
          next_cursor: null,
          has_more: false,
        }),
      });
    });
    await page.route(`**/api/v1/studio/batches/${BATCH_ID}`, async (route) => {
      await route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify({
          id: BATCH_ID,
          product_id: "p1",
          title: "Spring Batch EN",
          status: "partial_completed",
          pause_reason: null,
          variant_count: 2,
          estimated_credits: 800,
          credits_settled_total: 400,
          shared_artifact_count: 1,
          price_card_version: "sell-provisional-v2",
          provisional: true,
          latest_event_sequence: 1,
          variants: [
            { project_id: "v1", label: "Hook A", status: "completed", aspect_ratio: "9:16", credits_settled: 400, credits_reserved: 0, delivery_envelope_ready: true },
            { project_id: "v2", label: "Hook B", status: "failed", aspect_ratio: "16:9", credits_settled: 0, credits_reserved: 0, delivery_envelope_ready: false },
          ],
          created_at: "2026-12-30T00:00:00Z",
          updated_at: "2026-12-30T00:00:00Z",
        }),
      });
    });
    await page.route("**/api/v1/uploads/*/file*", async (route) => {
      await route.fulfill({ status: 403, contentType: "application/problem+json", body: JSON.stringify({ code: "UPLOAD_DOWNLOAD_RESTRICTED" }) });
    });

    await page.setViewportSize({ width: 1440, height: 900 });
    await page.goto("/create");
    await page.getByRole("link", { name: "使用 Sage 账号登录" }).click();
    await expect(page.getByTestId("create-page")).toBeVisible();

    await page.locator('button[aria-label*="打开账户菜单"]').first().click();
    await page.getByRole("button", { name: "English" }).click();
    await expect(page.locator("html")).toHaveAttribute("lang", "en-US");
    await page.keyboard.press("Escape");

    for (const target of [
      { path: "/replications", testId: "replicate-list-page" },
      { path: `/replications/${JOB_ID}`, testId: "replicate-detail-page" },
      { path: "/batches", testId: "batch-list-page" },
      { path: `/batches/${BATCH_ID}`, testId: "batch-detail-page" },
    ]) {
      await page.evaluate((p) => {
        window.history.pushState({}, "", p);
        window.dispatchEvent(new PopStateEvent("popstate"));
      }, target.path);
      await expect(page.getByTestId(target.testId)).toBeVisible();
      const mainText = await page.locator("#main-content").innerText();
      expect(CJK_RE.test(mainText), `CJK leak on ${target.path}`).toBe(false);
      if (target.path === `/replications/${JOB_ID}`) {
        // Multi-item list separator check.
        expect(mainText).toContain("lighting_ratio, bgm_tempo");
      }
      const overflow = await page.evaluate(
        () => document.documentElement.scrollWidth - window.innerWidth,
      );
      expect(overflow, `overflow on ${target.path}`).toBeLessThanOrEqual(0);
    }
  });
});
