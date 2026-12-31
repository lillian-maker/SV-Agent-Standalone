import { describe, expect, it } from "vitest";

import { enAccount as enAccountLocale } from "../../../i18n/locales/en-US/account";
import { enAssets as enAssetsLocale } from "../../../i18n/locales/en-US/assets";
import { enBilling as enBillingLocale } from "../../../i18n/locales/en-US/billing";
import { zhAccount as zhAccountLocale } from "../../../i18n/locales/zh-CN/account";
import { zhAssets as zhAssetsLocale } from "../../../i18n/locales/zh-CN/assets";
import { zhBilling as zhBillingLocale } from "../../../i18n/locales/zh-CN/billing";
import { enAccountMessages, zhAccountMessages } from "../../account/messages";
import { enAssetsMessages, zhAssetsMessages } from "../../assets/messages";
import { enBillingMessages, zhBillingMessages } from "../../billing/messages";
import { enSystemMessages, zhSystemMessages } from "../messages";

const FORBIDDEN_COPY_RE = /TokenHub|PixVerse|Kling|seedance|tts-l1-v3|0\.025|usr_|act_|sv_tasks|outbox|Celery|敬请期待|Coming Soon|租户|\bTenant\b|\.{3}|…/i;
const CJK_RE = /[\u4e00-\u9fff]/;

const PAIRS: Array<[string, Record<string, string>, Record<string, string>]> = [
  ["i18n/assets", zhAssetsLocale, enAssetsLocale],
  ["i18n/billing", zhBillingLocale, enBillingLocale],
  ["i18n/account", zhAccountLocale, enAccountLocale],
  ["features/assets", zhAssetsMessages, enAssetsMessages],
  ["features/billing", zhBillingMessages, enBillingMessages],
  ["features/account", zhAccountMessages, enAccountMessages],
  ["features/system", zhSystemMessages, enSystemMessages],
];

describe("F3 i18n parity and copy hygiene", () => {
  it("keeps zh-CN and en-US keys strictly aligned across all F3 resources", () => {
    for (const [name, zh, en] of PAIRS) {
      expect(Object.keys(en).sort(), `${name} key mismatch`).toEqual(Object.keys(zh).sort());
    }
  });

  it("contains zero forbidden terms, ellipses, or CJK text inside en-US strings", () => {
    for (const [name, zh, en] of PAIRS) {
      for (const [key, value] of Object.entries(zh)) {
        expect(value, `${name}.zh.${key}`).not.toMatch(FORBIDDEN_COPY_RE);
      }
      for (const [key, value] of Object.entries(en)) {
        expect(value, `${name}.en.${key}`).not.toMatch(FORBIDDEN_COPY_RE);
        if (key === "languageZh") continue;
        expect(value, `${name}.en.${key} contains CJK`).not.toMatch(CJK_RE);
      }
    }
  });
});
