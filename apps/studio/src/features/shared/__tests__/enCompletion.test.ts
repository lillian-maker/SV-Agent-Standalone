import { describe, expect, it } from "vitest";

import {
  localizeEstimateBreakdownLabel,
  localizeKnownUnknowns,
  localizeProducerRole,
  localizeQualityTierLabel,
  localizeReviewCheck,
  localizeTransitionLabel,
  localizeVoiceLabel,
} from "../backendI18n";
import {
  formatCreditsUnit,
  formatLocalizedNumber,
  localeColon,
  pluralEn,
} from "../pluralize";
import { classifyWorkspaceFailure } from "../../projects/shared/statusMap";
import { enWorkspace, zhWorkspace } from "../../projects/workspace/workspaceMessages";

const CJK_RE = /[\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff\u3000-\u303f\uff01-\uff60]/;

describe("pluralize helpers", () => {
  it("handles singular vs plural for English counts", () => {
    expect(pluralEn(0, "shot")).toBe("shots");
    expect(pluralEn(1, "shot")).toBe("shot");
    expect(pluralEn(2, "shot")).toBe("shots");
    expect(pluralEn(1000, "shot")).toBe("shots");
    expect(pluralEn(1, "selling point")).toBe("selling point");
    expect(pluralEn(3, "selling point")).toBe("selling points");
    expect(pluralEn(1, "note", "notes")).toBe("note");
    expect(pluralEn(2, "note", "notes")).toBe("notes");
  });

  it("formats credits unit and punctuation per locale", () => {
    expect(formatCreditsUnit("en-US", 0)).toBe("credits");
    expect(formatCreditsUnit("en-US", 1)).toBe("credit");
    expect(formatCreditsUnit("en-US", 2480)).toBe("credits");
    expect(formatCreditsUnit("zh-CN", 1)).toBe("点");
    expect(formatCreditsUnit("zh-CN", 2480)).toBe("点");
    expect(formatLocalizedNumber("en-US", 2480)).toBe("2,480");
    expect(localeColon("en-US")).toBe(": ");
    expect(localeColon("zh-CN")).toBe("：");
  });
});

describe("backendI18n mappers", () => {
  it("preserves backend text unchanged in zh-CN", () => {
    expect(
      localizeReviewCheck(
        {
          key: "duration_tolerance",
          label: "成片时长达标",
          detail: "实际时长 15 秒，符合目标规格",
          status: "pass",
        },
        "zh-CN",
      ),
    ).toEqual({
      label: "成片时长达标",
      detail: "实际时长 15 秒，符合目标规格",
    });

    expect(
      localizeProducerRole(
        { producer_role_label: "视觉视频与素材生产", stage_id: "STG-05" },
        "zh-CN",
        {
          defaultRole: zhWorkspace.deliveryProducerDefault,
          fallbackRole: zhWorkspace.deliveryProducerFallback,
        },
      ),
    ).toBe("视觉视频与素材生产");

    expect(
      localizeProducerRole(
        { producer_role_label: "", stage_id: "STG-05" },
        "zh-CN",
        {
          defaultRole: zhWorkspace.deliveryProducerDefault,
          fallbackRole: zhWorkspace.deliveryProducerFallback,
        },
      ),
    ).toBe(zhWorkspace.deliveryProducerFallback);

    expect(
      localizeProducerRole(
        { producer_role_label: null, stage_id: "STG-99" },
        "zh-CN",
        {
          defaultRole: zhWorkspace.deliveryProducerDefault,
          fallbackRole: zhWorkspace.deliveryProducerFallback,
        },
      ),
    ).toBe(zhWorkspace.deliveryProducerFallback);

    expect(
      localizeEstimateBreakdownLabel(
        { item_key: "shots", label: "5 个镜头生成" },
        "zh-CN",
      ),
    ).toBe("5 个镜头生成");

    expect(
      localizeKnownUnknowns(["合成演示素材，未经过真实拍摄核验"], "zh-CN"),
    ).toEqual(["合成演示素材，未经过真实拍摄核验"]);
  });

  it("localizes known review checks and falls back safely for unknown keys in en-US", () => {
    const durationWithTarget = localizeReviewCheck(
      {
        key: "duration_tolerance",
        label: "成片时长达标",
        detail: "实际时长 15 秒，符合目标规格",
        status: "pass",
      },
      "en-US",
      { targetDurationSeconds: 15 },
    );
    expect(durationWithTarget.label).toBe("Final duration within target");
    expect(durationWithTarget.detail).toBe("Matches the target duration (15s).");
    expect(CJK_RE.test(durationWithTarget.label + durationWithTarget.detail)).toBe(false);

    const unknown = localizeReviewCheck(
      {
        key: "CUSTOM_NEW_INTERNAL_CHECK",
        label: "未知内部检查",
        detail: "后端中文详情",
        status: "fail",
      },
      "en-US",
    );
    expect(unknown.label).toBe("Technical quality check");
    expect(unknown.detail).toBe("Requires attention before delivery.");
    expect(unknown.label).not.toContain("CUSTOM_NEW_INTERNAL_CHECK");
    expect(CJK_RE.test(unknown.label + unknown.detail)).toBe(false);
  });

  it("localizes producer role, estimate breakdown, transitions, quality tiers, voices, and known unknowns in en-US", () => {
    expect(
      localizeProducerRole(
        { producer_role_label: "视觉视频与素材生产", stage_id: "STG-05" },
        "en-US",
        {
          defaultRole: enWorkspace.deliveryProducerDefault,
          fallbackRole: enWorkspace.deliveryProducerFallback,
        },
      ),
    ).toBe("Video & Asset Production");
    expect(
      localizeProducerRole(
        { producer_role_label: "未知生产者", schema_ver: "video-delivery-envelope.v1" },
        "en-US",
        {
          defaultRole: enWorkspace.deliveryProducerDefault,
          fallbackRole: enWorkspace.deliveryProducerFallback,
        },
      ),
    ).toBe("Video & Asset Production");
    expect(
      localizeProducerRole(
        { producer_role_label: "未知生产者", stage_id: "STG-99", schema_ver: "other.v9" },
        "en-US",
        {
          defaultRole: enWorkspace.deliveryProducerDefault,
          fallbackRole: enWorkspace.deliveryProducerFallback,
        },
      ),
    ).toBe("Studio Production Pipeline");

    expect(
      localizeEstimateBreakdownLabel({ item_key: "shots", label: "5 个镜头生成" }, "en-US"),
    ).toBe("Shot generation");
    expect(
      localizeEstimateBreakdownLabel(
        { item_key: "assembly_voiceover", label: "合成与配音字幕" },
        "en-US",
      ),
    ).toBe("Assembly, voiceover & captions");
    const unknownBreakdown = localizeEstimateBreakdownLabel(
      { item_key: "NEW_ITEM_XYZ", label: "未知中文项" },
      "en-US",
    );
    expect(unknownBreakdown).not.toContain("NEW_ITEM_XYZ");
    expect(CJK_RE.test(unknownBreakdown)).toBe(false);

    expect(localizeTransitionLabel({ key: "dissolve", label: "柔和叠化" }, "en-US")).toBe(
      "Soft dissolve",
    );
    expect(localizeTransitionLabel({ key: "unknown_tr", label: "自定义" }, "en-US")).toBe(
      "Standard transition",
    );

    expect(localizeQualityTierLabel({ key: "high", label: "高清画质" }, "en-US")).toBe(
      "High quality",
    );
    expect(
      localizeVoiceLabel({ id: "voice-warm-zh-1", label: "温暖女声", language: "zh-CN" }, "en-US"),
    ).toBe("Warm female voice (zh-CN)");
    expect(
      localizeVoiceLabel({ id: "voice-new-en-1", label: "新声音", language: "en-US" }, "en-US"),
    ).toBe("Voice option (en-US)");

    expect(localizeKnownUnknowns(["说明一"], "en-US")).toEqual([
      "1 server verification note is currently available in Chinese only. Review confirmed selling points before publishing.",
    ]);
    expect(localizeKnownUnknowns(["说明一", "说明二"], "en-US")).toEqual([
      "2 server verification notes are currently available in Chinese only. Review confirmed selling points before publishing.",
    ]);
  });

  it("never leaks Chinese rawMessage or unknown error codes in en-US classifyWorkspaceFailure", () => {
    const rateLimitedEn = classifyWorkspaceFailure(
      "VIDEO_PROVIDER_RATE_LIMITED",
      "当前生成请求较多，已触发频次保护，请稍后重试。",
      enWorkspace,
      "en-US",
    );
    expect(rateLimitedEn.headline).toBe(enWorkspace.failRateLimitHeadline);
    expect(CJK_RE.test(rateLimitedEn.headline)).toBe(false);

    const unknownEn = classifyWorkspaceFailure(
      "BRAND_NEW_ERROR_CODE_42",
      "后端未翻译的中文错误说明",
      enWorkspace,
      "en-US",
    );
    expect(unknownEn.headline).toBe(enWorkspace.failUnknownHeadline);
    expect(unknownEn.headline).not.toContain("BRAND_NEW_ERROR_CODE_42");
    expect(CJK_RE.test(unknownEn.headline)).toBe(false);

    const zhPreserved = classifyWorkspaceFailure(
      "VIDEO_PROVIDER_RATE_LIMITED",
      "当前生成请求较多，已触发频次保护，请稍后重试。",
      zhWorkspace,
      "zh-CN",
    );
    expect(zhPreserved.headline).toBe("当前生成请求较多，已触发频次保护，请稍后重试。");
  });
});
