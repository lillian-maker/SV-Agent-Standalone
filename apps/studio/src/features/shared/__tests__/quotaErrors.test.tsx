import { render, screen } from "@testing-library/react";
import axe from "axe-core";
import { MemoryRouter } from "react-router-dom";
import { describe, expect, it } from "vitest";

import { I18nProvider } from "../../../i18n/I18nContext";
import { QuotaExceededAlert } from "../QuotaExceededAlert";
import {
  computeQuotaResetLabel,
  isQuotaErrorCode,
  mapToCanonicalQuotaCode,
  resolveQuotaErrorGuidance,
} from "../quotaErrors";

const ALL_CODES = [
  "QUOTA_DAILY_CREDITS_EXCEEDED",
  "QUOTA_MONTHLY_CREDITS_EXCEEDED",
  "QUOTA_SINGLE_RUN_CREDITS_EXCEEDED",
  "QUOTA_BATCH_CREDITS_EXCEEDED",
  "QUOTA_BATCH_VARIANTS_EXCEEDED",
  "QUOTA_CONCURRENT_SHOTS_EXCEEDED",
  "CONCURRENT_PROJECT_LIMIT_REACHED",
  "TENANT_MONTHLY_CREDIT_QUOTA_EXCEEDED",
  "SINGLE_RUN_CAP_EXCEEDED",
] as const;

describe("quotaErrors & QuotaExceededAlert", () => {
  it("maps all 7 new and 2 legacy codes to canonical codes", () => {
    for (const code of ALL_CODES) {
      expect(isQuotaErrorCode(code)).toBe(true);
    }
    expect(isQuotaErrorCode("OTHER_ERROR")).toBe(false);
    expect(mapToCanonicalQuotaCode("TENANT_MONTHLY_CREDIT_QUOTA_EXCEEDED")).toBe(
      "QUOTA_MONTHLY_CREDITS_EXCEEDED",
    );
    expect(mapToCanonicalQuotaCode("SINGLE_RUN_CAP_EXCEEDED")).toBe(
      "QUOTA_SINGLE_RUN_CREDITS_EXCEEDED",
    );
  });

  it("computes daily and monthly reset labels in quota_timezone", () => {
    const fixed = new Date("2026-12-31T14:00:00Z"); // 2026-12-31 22:00 Asia/Shanghai
    expect(computeQuotaResetLabel("daily", "Asia/Shanghai", fixed)).toBe(
      "2027-01-01 00:00 (Asia/Shanghai)",
    );
    expect(computeQuotaResetLabel("monthly", "Asia/Shanghai", fixed)).toBe(
      "2027-01-01 00:00 (Asia/Shanghai)",
    );
    expect(computeQuotaResetLabel("daily", "UTC", new Date("2026-05-10T10:00:00Z"))).toBe(
      "2026-05-11 00:00 (UTC)",
    );
  });

  it.each(ALL_CODES)("renders zh-CN and en-US guidance for %s", (code) => {
    const zh = resolveQuotaErrorGuidance({ code, retryAfterSeconds: 8 }, "zh-CN", "Asia/Shanghai");
    const en = resolveQuotaErrorGuidance({ code, retryAfterSeconds: 8 }, "en-US", "Asia/Shanghai");
    expect(zh).not.toBeNull();
    expect(en).not.toBeNull();
    expect(zh?.recoveryText.length).toBeGreaterThan(5);
    expect(zh?.actionText.length).toBeGreaterThan(5);
    expect(en?.recoveryText.length).toBeGreaterThan(5);
    expect(en?.actionText.length).toBeGreaterThan(5);
    expect(zh?.title).not.toContain("...");
    expect(en?.title).not.toContain("...");
  });

  it("renders accessible alert banner with zero axe violations", async () => {
    const { container } = render(
      <MemoryRouter>
        <I18nProvider>
          <QuotaExceededAlert
            code="QUOTA_DAILY_CREDITS_EXCEEDED"
            retryAfterSeconds={30}
            quotaTimezone="Asia/Shanghai"
          />
        </I18nProvider>
      </MemoryRouter>,
    );
    expect(screen.getByRole("alert")).toHaveAttribute(
      "data-quota-code",
      "QUOTA_DAILY_CREDITS_EXCEEDED",
    );
    expect(screen.getByRole("link", { name: "查看用量与配额上限" })).toHaveAttribute(
      "href",
      "/billing",
    );
    const axeResult = await axe.run(container);
    expect(axeResult.violations).toEqual([]);
  });
});
