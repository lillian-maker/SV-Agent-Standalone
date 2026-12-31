import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import axe from "axe-core";
import { http, HttpResponse } from "msw";
import type { ReactNode } from "react";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { I18nProvider } from "../../../i18n/I18nContext";
import { resetStudioMockState } from "../../../mocks/handlers";
import { server } from "../../../mocks/server";
import { FactTranslationsTab } from "../components/FactTranslationsTab";
import { LocaleDerivationPage } from "../LocaleDerivationPage";

function wrapRoute(ui: ReactNode, initialEntry = "/projects/proj-1/locales", locale: "zh-CN" | "en-US" = "zh-CN") {
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
  });
  return render(
    <QueryClientProvider client={client}>
      <I18nProvider initialLocale={locale}>
        <MemoryRouter initialEntries={[initialEntry]}>
          <Routes>
            <Route path="/projects/:projectId/locales" element={ui} />
            <Route path="/products/:productId" element={<div data-testid="products-target">Products</div>} />
          </Routes>
        </MemoryRouter>
      </I18nProvider>
    </QueryClientProvider>,
  );
}

describe("F6 FactTranslationsTab and LocaleDerivationPage", () => {
  beforeEach(() => {
    resetStudioMockState({ signedIn: true });
  });

  afterEach(() => {
    server.resetHandlers();
  });

  it("renders status-specific actions, handles prohibited error, and sends Idempotency-Key", async () => {
    const user = userEvent.setup();
    const seenConfirmKeys: string[] = [];

    server.use(
      http.get("/api/v1/products/prod-1/fact-translations", () =>
        HttpResponse.json({
          items: [
            {
              id: "tr-proposed",
              fact_id: "f-1",
              snapshot_id: "s-1",
              locale: "en-US",
              version: 1,
              source_claim_sha256: "a".repeat(64),
              translated_claim: "Gentle comfort",
              status: "proposed",
              origin: "machine_draft",
              confirmed_by: null,
              confirmed_at: null,
              created_at: "2026-12-31T00:00:00Z",
            },
            {
              id: "tr-confirmed",
              fact_id: "f-2",
              snapshot_id: "s-1",
              locale: "en-US",
              version: 2,
              source_claim_sha256: "b".repeat(64),
              translated_claim: "Breathable fabric",
              status: "confirmed",
              origin: "human_edited",
              confirmed_by: "u-1",
              confirmed_at: "2026-12-31T00:00:00Z",
              created_at: "2026-12-31T00:00:00Z",
            },
            {
              id: "tr-rejected",
              fact_id: "f-3",
              snapshot_id: "s-1",
              locale: "en-US",
              version: 2,
              source_claim_sha256: "c".repeat(64),
              translated_claim: "Old claim",
              status: "rejected",
              origin: "machine_draft",
              confirmed_by: null,
              confirmed_at: null,
              created_at: "2026-12-31T00:00:00Z",
            },
            {
              id: "tr-locked",
              fact_id: "f-4",
              snapshot_id: "s-1",
              locale: "en-US",
              version: 3,
              source_claim_sha256: "d".repeat(64),
              translated_claim: "Locked claim",
              status: "locked",
              origin: "human_entered",
              confirmed_by: "u-1",
              confirmed_at: "2026-12-31T00:00:00Z",
              created_at: "2026-12-31T00:00:00Z",
            },
          ],
          price_card_version: "sell-provisional-v3",
          provisional: true,
        }),
      ),
      http.post("/api/v1/products/prod-1/fact-translations/generate", () =>
        HttpResponse.json(
          {
            type: "/problems/translation-market-prohibited",
            title: "Prohibited",
            status: 422,
            detail: "English detail must not appear",
            code: "TRANSLATION_MARKET_PROHIBITED",
            request_id: "req-1",
          },
          { status: 422, headers: { "Content-Type": "application/problem+json" } },
        ),
      ),
      http.post("/api/v1/products/prod-1/fact-translations/:tid/confirm", ({ request }) => {
        const key = request.headers.get("Idempotency-Key");
        if (key) seenConfirmKeys.push(key);
        return HttpResponse.json({
          id: "tr-proposed",
          fact_id: "f-1",
          snapshot_id: "s-1",
          locale: "en-US",
          version: 2,
          source_claim_sha256: "a".repeat(64),
          translated_claim: "Edited gentle comfort",
          status: "confirmed",
          origin: "human_edited",
          confirmed_by: "u-1",
          confirmed_at: "2026-12-31T00:00:00Z",
          created_at: "2026-12-31T00:00:00Z",
        });
      }),
    );

    const { container } = wrapRoute(
      <FactTranslationsTab
        productId="prod-1"
        sourceClaimsById={{
          "f-1": "温和呵护敏感肌",
          "f-2": "透气面料",
          "f-3": "旧卖点",
          "f-4": "锁定卖点",
        }}
      />,
      "/projects/proj-1/locales",
    );

    expect(await screen.findByTestId("translations-pending-banner")).toHaveTextContent("1");
    // proposed: edit, confirm, reject
    expect(screen.getByTestId("btn-edit-tr-proposed")).toBeVisible();
    expect(screen.getByTestId("btn-confirm-tr-proposed")).toBeVisible();
    expect(screen.getByTestId("btn-reject-tr-proposed")).toBeVisible();
    // confirmed: edit, lock, reject (no confirm)
    expect(screen.getByTestId("btn-edit-tr-confirmed")).toBeVisible();
    expect(screen.getByTestId("btn-lock-tr-confirmed")).toBeVisible();
    expect(screen.getByTestId("btn-reject-tr-confirmed")).toBeVisible();
    expect(screen.queryByTestId("btn-confirm-tr-confirmed")).toBeNull();
    // rejected: edit, confirm (no reject/lock)
    expect(screen.getByTestId("btn-edit-tr-rejected")).toBeVisible();
    expect(screen.getByTestId("btn-confirm-tr-rejected")).toBeVisible();
    expect(screen.queryByTestId("btn-reject-tr-rejected")).toBeNull();
    // locked: read-only reason, zero buttons
    expect(screen.getByTestId("translation-row-tr-locked")).toHaveTextContent("已锁定，不可修改");
    expect(screen.queryByTestId("btn-edit-tr-locked")).toBeNull();

    // Generate prohibited term error (must not leak English detail)
    await user.click(screen.getByTestId("btn-generate-translations"));
    const banner = await screen.findByTestId("translations-error-banner");
    expect(banner).toHaveTextContent("未保存");
    expect(banner).toHaveTextContent("未扣点");
    expect(banner.textContent).not.toContain("English detail must not appear");

    // Edit and confirm with Idempotency-Key
    await user.click(screen.getByTestId("btn-edit-tr-proposed"));
    const ta = screen.getByRole("textbox");
    await user.clear(ta);
    await user.type(ta, "Edited gentle comfort");
    await user.click(screen.getByTestId("btn-save-confirm-tr-proposed"));
    await waitFor(() => expect(seenConfirmKeys.length).toBe(1));

    // Reject a confirmed translation with Idempotency-Key
    await user.click(screen.getByTestId("btn-reject-tr-confirmed"));
    await waitFor(() => expect(seenConfirmKeys.length).toBe(2));

    expect((await axe.run(container)).violations).toEqual([]);
  });

  it("renders 404 when avatar_dubbing flag is disabled", async () => {
    server.use(
      http.get("/api/v1/studio/metadata", () =>
        HttpResponse.json({
          durations_seconds: [15, 30],
          aspect_ratios: ["9:16"],
          quality_tiers: [{ key: "standard", label: "Standard" }],
          transitions: [{ key: "none", label: "None" }],
          voices: [],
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
            avatar_dubbing: false,
            ticket_auth: false,
          },
          links: { billing_manage_url: null, help_url: null, terms_url: null, privacy_url: null },
        }),
      ),
    );
    wrapRoute(<LocaleDerivationPage />);
    expect(await screen.findByRole("heading", { level: 1 })).toHaveTextContent("404");
    expect(screen.queryByTestId("locale-derivation-page")).toBeNull();
  });

  it("runs dry_run without Idempotency-Key, guides unconfirmed translations, and shows failed child reason", async () => {
    const user = userEvent.setup();
    const deriveHeaders: Array<{ dryRun: boolean; hasKey: boolean }> = [];
    const warnSpy = vi.spyOn(console, "warn").mockImplementation(() => {});

    server.use(
      http.get("/api/v1/studio/metadata", () =>
        HttpResponse.json({
          durations_seconds: [15, 30],
          aspect_ratios: ["9:16"],
          quality_tiers: [{ key: "standard", label: "Standard" }],
          transitions: [{ key: "none", label: "None" }],
          voices: [{ id: "vc-1", label: "Clear Voice", language: "en-US" }],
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
      ),
      http.get("/api/v1/studio/video-projects/proj-1", () =>
        HttpResponse.json({
          id: "proj-1",
          title: "Source Demo",
          status: "completed",
          target_duration_seconds: 15,
          aspect_ratio: "9:16",
          product_id: "prod-1",
          gates: [],
          credits_reserved: 0,
          credits_settled: 0,
          credits_released: 0,
          provisional: true,
          latest_event_sequence: 0,
          final_video_url: null,
          delivery_envelope_ready: false,
          is_legacy_single_clip: false,
          error_code: null,
          context_pointers: {
            tenant_id: "t-1",
            scope_id: null,
            matter_id: null,
            case_id: null,
            metric_version: null,
          },
          created_at: "2026-12-31T00:00:00Z",
          updated_at: "2026-12-31T00:00:00Z",
        }),
      ),
      http.get("/api/v1/studio/talent-assets", () =>
        HttpResponse.json({
          items: [
            {
              id: "vc-1",
              owner_scope: "platform",
              asset_code: "voice-en-1",
              subject_type: "voice",
              display_label: "Clear Voice",
              supported_locales: ["en-US"],
              allowed_shot_kinds: ["standard_gen", "avatar_talking_head"],
              allowed_regions: ["US", "CN"],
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
      ),
      http.get("/api/v1/studio/video-projects", () =>
        HttpResponse.json({
          items: [
            {
              id: "child-ok",
              title: "Source Demo [en-US]",
              status: "completed",
              target_duration_seconds: 15,
              aspect_ratio: "9:16",
              derivation_kind: "multilingual_dub",
              parent_project_id: "proj-1",
              created_at: "2026-12-31T00:00:00Z",
              updated_at: "2026-12-31T00:00:00Z",
            },
            {
              id: "child-fail",
              title: "Source Demo [en-US] Failed",
              status: "failed",
              derivation_kind: "multilingual_dub",
              parent_project_id: "proj-1",
              error_code: "TALENT_LICENSE_EXPIRED",
              target_duration_seconds: 15,
              aspect_ratio: "9:16",
              created_at: "2026-12-31T00:00:00Z",
              updated_at: "2026-12-31T00:00:00Z",
            },
            {
              id: "child-unknown",
              title: "Source Demo Unknown",
              status: "weird_future_state",
              derivation_kind: "multilingual_dub",
              parent_project_id: "proj-1",
              target_duration_seconds: 15,
              aspect_ratio: "9:16",
              created_at: "2026-12-31T00:00:00Z",
              updated_at: "2026-12-31T00:00:00Z",
            },
          ],
          next_cursor: null,
          has_more: false,
        }),
      ),
      http.post("/api/v1/studio/video-projects/proj-1/derive-locales", async ({ request }) => {
        const body = (await request.json()) as { dry_run?: boolean };
        deriveHeaders.push({
          dryRun: body.dry_run === true,
          hasKey: Boolean(request.headers.get("Idempotency-Key")),
        });
        return HttpResponse.json(
          {
            type: "/problems/fact-translation-unconfirmed",
            title: "Unconfirmed",
            status: 422,
            detail: "Unconfirmed english detail",
            code: "FACT_TRANSLATION_UNCONFIRMED",
            request_id: "req-2",
          },
          { status: 422, headers: { "Content-Type": "application/problem+json" } },
        );
      }),
    );

    const { container } = wrapRoute(<LocaleDerivationPage />);
    expect(await screen.findByTestId("partial-failure-summary")).toHaveTextContent("已完成 1 个，失败 1 个");
    expect(screen.getByTestId("derived-child-error-child-fail")).toHaveTextContent("授权已过期");
    expect(screen.getByTestId("derived-child-child-unknown")).toHaveTextContent("处理中");
    expect(within(screen.getByTestId("derived-child-child-unknown")).queryByRole("progressbar")).toBeNull();
    expect(warnSpy).toHaveBeenCalled();
    warnSpy.mockRestore();

    // Select voice and click Estimate (dry_run)
    const voiceCombo = await screen.findByRole("combobox", { name: "授权音色（必选）" });
    await user.click(voiceCombo);
    await user.click(await screen.findByRole("option", { name: /Clear Voice/ }));
    await user.click(screen.getByTestId("btn-estimate-derive"));

    const err = await screen.findByTestId("derive-form-error");
    expect(err).toHaveTextContent("尚未经过人工确认");
    expect(err.textContent).not.toContain("Unconfirmed english detail");
    expect(screen.getByTestId("link-go-confirm-translations")).toHaveAttribute(
      "href",
      "/products/prod-1?tab=translations&fromProjectId=proj-1",
    );
    expect(deriveHeaders).toEqual([{ dryRun: true, hasKey: false }]);

    expect((await axe.run(container)).violations).toEqual([]);
  });

  it("renders completed child VideoPlayer using child.aspect_ratio instead of hardcoded 9:16", async () => {
    const user = userEvent.setup();
    server.use(
      http.get("/api/v1/studio/metadata", () =>
        HttpResponse.json({
          durations_seconds: [15, 30],
          aspect_ratios: ["9:16", "16:9", "1:1"],
          quality_tiers: [{ key: "standard", label: "Standard" }],
          transitions: [{ key: "none", label: "None" }],
          voices: [{ id: "vc-1", label: "Clear Voice", language: "en-US" }],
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
      ),
      http.get("/api/v1/studio/video-projects/proj-1", () =>
        HttpResponse.json({
          id: "proj-1",
          title: "Source Demo",
          status: "completed",
          target_duration_seconds: 15,
          aspect_ratio: "16:9",
          product_id: "prod-1",
          gates: [],
          credits_reserved: 0,
          credits_settled: 0,
          credits_released: 0,
          provisional: true,
          latest_event_sequence: 0,
          final_video_url: null,
          delivery_envelope_ready: false,
          is_legacy_single_clip: false,
          error_code: null,
          context_pointers: {
            tenant_id: "t-1",
            scope_id: null,
            matter_id: null,
            case_id: null,
            metric_version: null,
          },
          created_at: "2026-12-31T00:00:00Z",
          updated_at: "2026-12-31T00:00:00Z",
        }),
      ),
      http.get("/api/v1/studio/talent-assets", () =>
        HttpResponse.json({
          items: [],
          supported_locales: ["zh-CN", "en-US"],
          tenant_upload_enabled: false,
        }),
      ),
      http.get("/api/v1/studio/video-projects", () =>
        HttpResponse.json({
          items: [
            {
              id: "child-wide",
              title: "Source Demo Wide [en-US]",
              status: "completed",
              target_duration_seconds: 15,
              aspect_ratio: "16:9",
              derivation_kind: "multilingual_dub",
              parent_project_id: "proj-1",
              created_at: "2026-12-31T00:00:00Z",
              updated_at: "2026-12-31T00:00:00Z",
            },
          ],
          next_cursor: null,
          has_more: false,
        }),
      ),
      http.get("/api/v1/video-projects/child-wide/artifact", () =>
        new HttpResponse(new Uint8Array([0]), {
          status: 206,
          headers: { "Content-Type": "video/mp4" },
        }),
      ),
      http.post("/api/v1/auth/resource-ticket", () =>
        HttpResponse.json({ ticket: "tok-preview", expires_in_seconds: 60 }),
      ),
    );

    wrapRoute(<LocaleDerivationPage />);
    const previewBtn = await screen.findByTestId("btn-preview-child-child-wide");
    await user.click(previewBtn);

    const card = screen.getByTestId("derived-child-child-wide");
    await waitFor(() => {
      expect(card.querySelector(".studio-video-stage-landscape")).not.toBeNull();
    });
    expect(card.querySelector(".studio-video-stage-vertical")).toBeNull();
  });

  it("uses project language=en-US as sourceLocale and restricts target locale options to zh-CN only", async () => {
    const user = userEvent.setup();
    server.use(
      http.get("/api/v1/studio/metadata", () =>
        HttpResponse.json({
          durations_seconds: [15, 30],
          aspect_ratios: ["9:16"],
          quality_tiers: [{ key: "standard", label: "Standard" }],
          transitions: [{ key: "none", label: "None" }],
          voices: [],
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
      ),
      http.get("/api/v1/studio/video-projects/proj-1", () =>
        HttpResponse.json({
          id: "proj-1",
          title: "English Source Video",
          status: "completed",
          target_duration_seconds: 15,
          aspect_ratio: "9:16",
          product_id: "prod-1",
          language: "en-US",
          source_locale: null,
          gates: [],
          credits_reserved: 0,
          credits_settled: 0,
          credits_released: 0,
          provisional: true,
          latest_event_sequence: 0,
          final_video_url: null,
          delivery_envelope_ready: false,
          is_legacy_single_clip: false,
          error_code: null,
          context_pointers: {
            tenant_id: "t-1",
            scope_id: null,
            matter_id: null,
            case_id: null,
            metric_version: null,
          },
          created_at: "2026-12-31T00:00:00Z",
          updated_at: "2026-12-31T00:00:00Z",
        }),
      ),
      http.get("/api/v1/studio/talent-assets", () =>
        HttpResponse.json({
          items: [],
          supported_locales: ["zh-CN", "en-US"],
          tenant_upload_enabled: false,
        }),
      ),
      http.get("/api/v1/studio/video-projects", () =>
        HttpResponse.json({ items: [], next_cursor: null, has_more: false }),
      ),
    );

    wrapRoute(<LocaleDerivationPage />);
    expect(await screen.findByText(/源语言: en-US/)).toBeVisible();
    const targetCombo = screen.getByRole("combobox", { name: "目标语言" });
    await user.click(targetCombo);
    const options = await screen.findAllByRole("option");
    expect(options.map((el) => el.textContent?.trim())).toEqual(["zh-CN"]);
  });

  it("shows TRANSLATION_MARKET_PROHIBITED when edited confirmation hits prohibited terms", async () => {
    const user = userEvent.setup();
    server.use(
      http.get("/api/v1/products/prod-1/fact-translations", () =>
        HttpResponse.json({
          items: [
            {
              id: "tr-edit-1",
              fact_id: "f-1",
              snapshot_id: "s-1",
              locale: "en-US",
              version: 1,
              source_claim_sha256: "a".repeat(64),
              translated_claim: "Draft claim",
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
      ),
      http.post("/api/v1/products/prod-1/fact-translations/tr-edit-1/confirm", () =>
        HttpResponse.json(
          {
            type: "/problems/translation-market-prohibited",
            title: "Prohibited",
            status: 422,
            detail: "Prohibited english detail",
            code: "TRANSLATION_MARKET_PROHIBITED",
            request_id: "req-edit-proh",
          },
          { status: 422, headers: { "Content-Type": "application/problem+json" } },
        ),
      ),
    );

    wrapRoute(
      <FactTranslationsTab
        productId="prod-1"
        sourceClaimsById={{ "f-1": "温和护理" }}
      />,
      "/projects/proj-1/locales",
    );
    await user.click(await screen.findByTestId("btn-edit-tr-edit-1"));
    const ta = screen.getByRole("textbox");
    await user.clear(ta);
    await user.type(ta, "Banned term claim");
    await user.click(screen.getByTestId("btn-save-confirm-tr-edit-1"));

    const banner = await screen.findByTestId("translations-error-banner");
    expect(banner).toHaveTextContent("未保存");
    expect(banner).toHaveTextContent("未扣点");
    expect(banner.textContent).not.toContain("Prohibited english detail");
  });

  it("displays TARGET_REGION_NOT_ENABLED copy on LocaleDerivationPage form error", async () => {
    const user = userEvent.setup();
    server.use(
      http.get("/api/v1/studio/metadata", () =>
        HttpResponse.json({
          durations_seconds: [15, 30],
          aspect_ratios: ["9:16"],
          quality_tiers: [{ key: "standard", label: "Standard" }],
          transitions: [{ key: "none", label: "None" }],
          voices: [{ id: "vc-1", label: "Clear Voice", language: "en-US" }],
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
      ),
      http.get("/api/v1/studio/video-projects/proj-1", () =>
        HttpResponse.json({
          id: "proj-1",
          title: "Source Demo",
          status: "completed",
          target_duration_seconds: 15,
          aspect_ratio: "9:16",
          product_id: "prod-1",
          language: "zh-CN",
          gates: [],
          credits_reserved: 0,
          credits_settled: 0,
          credits_released: 0,
          provisional: true,
          latest_event_sequence: 0,
          final_video_url: null,
          delivery_envelope_ready: false,
          is_legacy_single_clip: false,
          error_code: null,
          context_pointers: {
            tenant_id: "t-1",
            scope_id: null,
            matter_id: null,
            case_id: null,
            metric_version: null,
          },
          created_at: "2026-12-31T00:00:00Z",
          updated_at: "2026-12-31T00:00:00Z",
        }),
      ),
      http.get("/api/v1/studio/talent-assets", () =>
        HttpResponse.json({
          items: [
            {
              id: "vc-1",
              owner_scope: "platform",
              asset_code: "voice-en-1",
              subject_type: "voice",
              display_label: "Clear Voice",
              supported_locales: ["en-US"],
              allowed_shot_kinds: ["standard_gen", "avatar_talking_head"],
              allowed_regions: ["US", "CN"],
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
      ),
      http.get("/api/v1/studio/video-projects", () =>
        HttpResponse.json({ items: [], next_cursor: null, has_more: false }),
      ),
      http.post("/api/v1/studio/video-projects/proj-1/derive-locales", () =>
        HttpResponse.json(
          {
            type: "/problems/target-region-not-enabled",
            title: "Target region not enabled",
            status: 422,
            detail: "Region disabled",
            code: "TARGET_REGION_NOT_ENABLED",
            request_id: "req-reg-err",
          },
          { status: 422, headers: { "Content-Type": "application/problem+json" } },
        ),
      ),
    );

    wrapRoute(<LocaleDerivationPage />);
    const voiceCombo = await screen.findByRole("combobox", { name: "授权音色（必选）" });
    await user.click(voiceCombo);
    await user.click(await screen.findByRole("option", { name: /Clear Voice/ }));
    await user.click(screen.getByTestId("btn-estimate-derive"));
    const err = await screen.findByTestId("derive-form-error");
    expect(err).toHaveTextContent("该地区暂未开放数字人与多语言投放。");
    expect(err).toHaveTextContent("请选择中国或美国");
  });
});
