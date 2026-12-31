import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import axe from "axe-core";
import { http, HttpResponse } from "msw";
import type { ReactNode } from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { I18nProvider } from "../../../i18n/I18nContext";
import { resetStudioMockState } from "../../../mocks/handlers";
import { server } from "../../../mocks/server";
import { filterEligibleTalentAssets, type TalentAssetItem } from "../api";
import { AiDisclosureControl } from "../components/AiDisclosureControl";
import { ShotTalentSection } from "../components/ShotTalentSection";
import { TARGET_REGION_OPTIONS } from "../constants";
import { mapB9Error } from "../errorMap";

function makeClient() {
  return new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
  });
}

function wrap(ui: ReactNode, locale: "zh-CN" | "en-US" = "zh-CN") {
  const client = makeClient();
  return render(
    <QueryClientProvider client={client}>
      <I18nProvider initialLocale={locale}>{ui}</I18nProvider>
    </QueryClientProvider>,
  );
}

const BASE_ASSET: TalentAssetItem = {
  id: "av-eligible",
  owner_scope: "platform",
  asset_code: "avatar-01",
  subject_type: "avatar_likeness",
  display_label: "Studio Presenter A",
  supported_locales: ["zh-CN", "en-US"],
  allowed_shot_kinds: ["avatar_talking_head", "product_holding_live"],
  allowed_regions: ["CN", "US"],
  rights_status: "authorized",
  review_status: "approved",
  rights_expires_at: "2099-12-31T00:00:00Z",
  ai_disclosure_required: true,
  consent_policy_version: "avatar-rights-v1",
};

const ALL_B9_ERROR_CODES = [
  "AVATAR_DUBBING_NOT_ENABLED",
  "TALENT_LICENSE_NOT_FOUND",
  "TALENT_LICENSE_NOT_AUTHORIZED",
  "TALENT_LICENSE_EXPIRED",
  "TALENT_LICENSE_REGION_REQUIRED",
  "TALENT_LICENSE_REGION_INVALID",
  "TALENT_LICENSE_REGION_RESTRICTED",
  "TALENT_LICENSE_SUBJECT_MISMATCH",
  "TALENT_LICENSE_SCOPE_MISMATCH",
  "LOCALE_NOT_SUPPORTED",
  "TARGET_REGION_NOT_ENABLED",
  "AI_DISCLOSURE_BADGE_REQUIRED_FOR_REGION",
  "AI_DISCLOSURE_ACK_REQUIRED",
  "FACT_TRANSLATION_UNCONFIRMED",
  "TRANSLATION_MARKET_PROHIBITED",
  "DERIVE_LOCALE_SAME_AS_SOURCE",
  "TENANT_TALENT_UPLOAD_DISABLED",
  "FACT_NOT_CONFIRMED",
  "FACT_TRANSLATION_NOT_FOUND",
  "FACT_TRANSLATION_EMPTY",
  "SCRIPT_VALIDATION_FAILED",
  "AVATAR_PROVIDER_ERROR",
  "TRANSLATION_PROVIDER_ERROR",
  "RATE_LIMITED",
  "IDEMPOTENCY_CONFLICT",
  "INSUFFICIENT_CREDITS",
  "QUOTA_DAILY_CREDITS_EXCEEDED",
  "QUOTA_MONTHLY_CREDITS_EXCEEDED",
  "QUOTA_SINGLE_RUN_CREDITS_EXCEEDED",
  "QUOTA_BATCH_CREDITS_EXCEEDED",
  "QUOTA_BATCH_VARIANTS_EXCEEDED",
  "QUOTA_CONCURRENT_SHOTS_EXCEEDED",
  "CONCURRENT_PROJECT_LIMIT_REACHED",
];

describe("F6 talent eligibility filter, error map, ShotTalentSection, and AiDisclosureControl", () => {
  beforeEach(() => {
    resetStudioMockState({ signedIn: true });
  });

  afterEach(() => {
    server.resetHandlers();
  });

  it("excludes unapproved, expired, region/shot_kind/locale mismatched assets", () => {
    const candidates: TalentAssetItem[] = [
      BASE_ASSET,
      { ...BASE_ASSET, id: "av-pending", review_status: "pending" },
      { ...BASE_ASSET, id: "av-rejected", review_status: "rejected" },
      { ...BASE_ASSET, id: "av-expired", rights_expires_at: "2020-01-01T00:00:00Z" },
      { ...BASE_ASSET, id: "av-revoked", rights_status: "revoked" },
      { ...BASE_ASSET, id: "av-region", allowed_regions: ["JP"] },
      { ...BASE_ASSET, id: "av-kind", allowed_shot_kinds: ["standard_gen"] },
      { ...BASE_ASSET, id: "av-locale", supported_locales: ["zh-CN"] },
    ];
    const eligible = filterEligibleTalentAssets(candidates, {
      subjectType: "avatar_likeness",
      locale: "en-US",
      region: "US",
      shotKind: "avatar_talking_head",
      now: new Date("2026-12-31T00:00:00Z"),
    });
    expect(eligible.map((item) => item.id)).toEqual(["av-eligible"]);
  });

  it("maps every B9 and generic error code in zh-CN and en-US without leaking raw detail", () => {
    for (const code of ALL_B9_ERROR_CODES) {
      const zh = mapB9Error(code, "zh-CN");
      const en = mapB9Error(code, "en-US");
      expect(zh.headline.length, `${code} zh headline`).toBeGreaterThan(0);
      expect(zh.action.length, `${code} zh action`).toBeGreaterThan(0);
      expect(en.headline.length, `${code} en headline`).toBeGreaterThan(0);
      expect(en.action.length, `${code} en action`).toBeGreaterThan(0);
      expect(zh.headline).not.toBe("操作未能完成");
      expect(en.headline).not.toBe("Operation could not be completed");
    }
    expect(TARGET_REGION_OPTIONS).toEqual(["CN", "US"]);
    expect(mapB9Error("TARGET_REGION_NOT_ENABLED", "zh-CN")).toMatchObject({
      headline: "该地区暂未开放数字人与多语言投放。",
      action: "请选择中国或美国",
    });
    expect(mapB9Error("TARGET_REGION_NOT_ENABLED", "en-US")).toMatchObject({
      headline: "This region is not yet open for avatar and multilingual delivery.",
      action: "Please choose China or United States",
    });
  });

  it("renders ShotTalentSection empty reasons, shot_specs provisional estimate, and zero upload/legal draft copy", async () => {
    server.use(
      http.get("/api/v1/studio/talent-assets", () =>
        HttpResponse.json({
          items: [
            { ...BASE_ASSET, id: "av-jp-only", allowed_regions: ["JP"] },
          ],
          supported_locales: ["zh-CN", "en-US"],
          tenant_upload_enabled: false,
        }),
      ),
      http.post("/api/v1/credits/estimate", async ({ request }) => {
        const body = (await request.json()) as {
          scope?: string;
          shot_specs?: Array<{ shot_kind: string }>;
        };
        expect(body.scope).toBe("shots");
        expect(body.shot_specs?.[0]?.shot_kind).toBe("avatar_talking_head");
        return HttpResponse.json({
          estimated_credits: 304,
          breakdown: [
            { item_key: "avatar_talking_head_shots", label: "1 个数字人口播镜头", credits: 200 },
            { item_key: "lip_sync", label: "1 个口型同步", credits: 100 },
            { item_key: "assembly_voiceover", label: "合成与配音字幕", credits: 4 },
          ],
          price_card_version: "sell-provisional-v3",
          provisional: true,
          available_credits: 2480,
          sufficient_balance: true,
        });
      }),
    );

    const { container } = wrap(
      <ShotTalentSection
        value={{
          shot_kind: "avatar_talking_head",
          locale: "en-US",
          target_region: "US",
          lip_sync_enabled: true,
        }}
        durationSeconds={5}
        onChange={vi.fn()}
      />,
    );

    expect(await screen.findByTestId("talent-avatars-empty")).toHaveTextContent("该地区与语言暂无可用形象");
    expect(await screen.findByTestId("talent-voices-empty")).toHaveTextContent("该地区与语言暂无可用音色");
    expect(await screen.findByTestId("shot-talent-estimate")).toHaveTextContent("304");
    expect(screen.getByTestId("shot-talent-estimate")).toHaveTextContent("暂定");
    expect(container.textContent).not.toContain("sell-provisional-v3");
    expect(container.textContent).not.toContain("待法务审定");
    expect(container.querySelectorAll('input[type="file"]').length).toBe(0);

    const results = await axe.run(container);
    expect(results.violations).toEqual([]);
  });

  it("enforces CN mandatory disclosure and non-CN single-checkbox opt-out dialog", async () => {
    const user = userEvent.setup();
    const cnView = wrap(
      <AiDisclosureControl
        targetRegion="CN"
        visibleBadge={true}
        badgeText="AI 生成"
      />,
    );
    expect(screen.getByTestId("ai-disclosure-status-badge")).toHaveTextContent("AI 生成");
    const cnBox = screen.getByRole("checkbox");
    expect(cnBox).toHaveAttribute("aria-checked", "true");
    expect(cnBox).toBeDisabled();
    expect(screen.getByTestId("ai-disclosure-implicit-note")).toHaveTextContent("隐式");
    expect(screen.getAllByRole("checkbox")).toHaveLength(1);
    expect((await axe.run(cnView.container)).violations).toEqual([]);
    cnView.unmount();

    const received: Array<Record<string, unknown>> = [];
    server.use(
      http.put("/api/v1/studio/video-projects/proj-1/ai-disclosure", async ({ request }) => {
        const body = (await request.json()) as Record<string, unknown>;
        received.push(body);
        return HttpResponse.json({
          required: true,
          implicit_metadata_applied: true,
          visible_badge_applied: false,
          badge_text: null,
          target_region: "US",
          policy_version: "avatar-rights-v1",
          user_opted_out_visible_badge: true,
        });
      }),
    );

    const onChange = vi.fn();
    wrap(
      <AiDisclosureControl
        projectId="proj-1"
        targetRegion="US"
        visibleBadge={true}
        badgeText="AI-generated"
        showNextAssemblyNotice
        onChange={onChange}
      />,
    );
    const usBox = screen.getByRole("checkbox");
    await user.click(usBox);
    expect(await screen.findByRole("dialog")).toBeVisible();
    await user.click(screen.getByRole("button", { name: "保留角标" }));
    expect(received).toHaveLength(0);

    await user.click(usBox);
    await user.click(await screen.findByRole("button", { name: "我确认自行承担披露责任并关闭" }));
    await waitFor(() => {
      expect(received).toEqual([
        { visible_badge: false, acknowledge_disclosure_responsibility: true },
      ]);
    });
    expect(onChange).toHaveBeenCalledTimes(1);
  });

  it("displays TARGET_REGION_NOT_ENABLED error copy on AiDisclosureControl without leaking detail", async () => {
    const user = userEvent.setup();
    server.use(
      http.put("/api/v1/studio/video-projects/proj-region/ai-disclosure", () =>
        HttpResponse.json(
          {
            type: "/problems/target-region-not-enabled",
            title: "Target region not enabled",
            status: 422,
            detail: "Raw English region error must not appear",
            code: "TARGET_REGION_NOT_ENABLED",
            request_id: "req-region-1",
          },
          { status: 422, headers: { "Content-Type": "application/problem+json" } },
        ),
      ),
    );
    wrap(
      <AiDisclosureControl
        projectId="proj-region"
        targetRegion="US"
        visibleBadge={true}
        badgeText="AI-generated"
      />,
    );
    await user.click(screen.getByRole("checkbox"));
    await user.click(await screen.findByRole("button", { name: "我确认自行承担披露责任并关闭" }));
    const err = await screen.findByTestId("ai-disclosure-error");
    expect(err).toHaveTextContent("该地区暂未开放数字人与多语言投放。");
    expect(err).toHaveTextContent("请选择中国或美国");
    expect(err.textContent).not.toContain("Raw English region error must not appear");
  });
});
