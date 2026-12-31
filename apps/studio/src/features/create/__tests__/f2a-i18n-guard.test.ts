import { describe, expect, it } from "vitest";

import { productsMessagesByLocale } from "../../products/messages";
import { projectListMessagesByLocale } from "../../projects/list/messages";
import { createMessagesByLocale } from "../messages";

const FORBIDDEN_PATTERN = /\.\.\.|…|openai|anthropic|gemini|seedance|kling|minimax|volcengine|bytedance|cost_cny|成本价|供应商/i;

function assertBundleClean(
  name: string,
  bundle: Record<"zh-CN" | "en-US", Record<string, string>>,
) {
  const zhKeys = Object.keys(bundle["zh-CN"]).sort();
  const enKeys = Object.keys(bundle["en-US"]).sort();
  expect(enKeys, `${name} zh/en keys mismatch`).toEqual(zhKeys);

  for (const locale of ["zh-CN", "en-US"] as const) {
    for (const [key, value] of Object.entries(bundle[locale])) {
      expect(value.trim().length, `${name}.${locale}.${key} is empty`).toBeGreaterThan(0);
      expect(FORBIDDEN_PATTERN.test(value), `${name}.${locale}.${key} contains forbidden term: ${value}`).toBe(false);
    }
  }
}

describe("F2a feature message bundles guard", () => {
  it("keeps zh-CN and en-US keys aligned with zero ellipses or forbidden vendor/cost terms", () => {
    assertBundleClean("create", createMessagesByLocale);
    assertBundleClean("projects/list", projectListMessagesByLocale);
    assertBundleClean("products", productsMessagesByLocale);
  });

  it("uses exact required fast mode explanation copy", () => {
    expect(createMessagesByLocale["zh-CN"].fastModeHint).toContain(
      "没有已确认卖点时仍会停在卖点核对",
    );
  });
});
