import { describe, expect, it } from "vitest";

import {
  classifyWorkspaceFailure,
  formatCredits,
  sanitizeSellerText,
} from "../../shared/statusMap";
import { enWorkspace, zhWorkspace } from "../workspaceMessages";

const FORBIDDEN_COPY = [
  /\.{3}|…/,
  /tokenhub|pixverse|kling|runway|minimax|openai|bytedance|volcengine|aliyun|seedance/i,
  /tencent[\s_-]*(?:mps|vod)?/i,
  /tts-l1-v3/i,
  /成本价|毛利上限/,
  /敬请期待|Coming Soon/i,
  /爆款复刻|批量任务|Reference Remake|Batch Runs/i,
];

describe("workspaceMessages and statusMap guards", () => {
  it("keeps zh-CN and en-US keys strictly aligned", () => {
    expect(Object.keys(enWorkspace).sort()).toEqual(Object.keys(zhWorkspace).sort());
  });

  it("contains zero ellipses, vendor names, model params, cost prices, or reserved B7-B9 labels", () => {
    for (const bundle of [zhWorkspace, enWorkspace]) {
      for (const [key, value] of Object.entries(bundle)) {
        for (const pattern of FORBIDDEN_COPY) {
          expect(value, `key=${key} matched ${pattern}: ${value}`).not.toMatch(pattern);
        }
      }
    }
  });

  it("formats credits with locale-aware thousand separators", () => {
    expect(formatCredits("zh-CN", 2480)).toBe("2,480");
    expect(formatCredits("en-US", 1234567)).toBe("1,234,567");
    expect(formatCredits("zh-CN", 0)).toBe("0");
    expect(formatCredits("zh-CN", null)).toBe("0");
  });

  it("sanitizes stack traces and vendor raw strings while classifying all failure categories", () => {
    expect(
      sanitizeSellerText("Traceback (most recent call last):\n  File \"a.py\", line 12\nRuntimeError: TokenHub 500"),
    ).toBeNull();
    expect(sanitizeSellerText("PixVerse timeout with cfg=7.5")).toBeNull();
    expect(sanitizeSellerText("当前生成请求较多，已触发频次保护，请稍后重试。")).toBe(
      "当前生成请求较多，已触发频次保护，请稍后重试。",
    );

    const codes = [
      "SHOT_GENERATION_FAILED",
      "VIDEO_PROVIDER_RATE_LIMITED",
      "INSUFFICIENT_CREDITS",
      "FACT_NOT_CONFIRMED",
      "SHOT_RECONCILE_REQUIRED",
      "SHOT_SUBMIT_ACTIVE",
      "SHOTS_INCOMPLETE",
      "INVALID_VIDEO_PROJECT_TRANSITION",
      "BUDGET_CAP_EXCEEDED",
      "STORYBOARD_STALE",
      "RUN_FINISHED",
      "MEDIA_ASSET_RIGHTS_BLOCKED",
      "DELIVERY_ENVELOPE_NOT_READY",
      "ACCESS_GUARD_MISCONFIGURED",
      "SOME_NEW_ERROR",
    ];
    for (const code of codes) {
      const view = classifyWorkspaceFailure(
        code,
        "at runTask (worker.ts:42:9) TokenHub failed",
        zhWorkspace,
      );
      expect(view.headline.length).toBeGreaterThan(0);
      expect(view.creditImpact.length).toBeGreaterThan(0);
      expect(view.nextAction.length).toBeGreaterThan(0);
      expect(view.headline).not.toMatch(/TokenHub|worker\.ts/i);
    }
  });
});
