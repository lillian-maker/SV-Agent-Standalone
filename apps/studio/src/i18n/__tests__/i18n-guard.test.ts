import { Linter } from "eslint";
import tseslint from "typescript-eslint";
import { describe, expect, it } from "vitest";

import studioI18nPlugin from "../../../scripts/eslint-plugin-studio-i18n.mjs";
import { loadLocaleMessages, zhMessages } from "../messages";

function collectKeys(obj: Record<string, unknown>, prefix = ""): string[] {
  return Object.entries(obj).flatMap(([key, value]) => {
    const full = prefix ? `${prefix}.${key}` : key;
    if (value && typeof value === "object" && !Array.isArray(value)) {
      return collectKeys(value as Record<string, unknown>, full);
    }
    return [full];
  });
}

function lintSnippet(code: string) {
  const linter = new Linter();
  return linter.verify(code, [
    {
      files: ["**/*.tsx"],
      languageOptions: {
        parser: tseslint.parser,
        parserOptions: { ecmaFeatures: { jsx: true }, sourceType: "module" },
      },
      plugins: { "studio-i18n": studioI18nPlugin },
      rules: { "studio-i18n/no-literal-jsx-text": "error" },
    },
  ], "Sample.tsx");
}

describe("i18n parity and hardcoded visible text guard", () => {
  it("keeps zh-CN and en-US keys strictly aligned", async () => {
    const enMessages = await loadLocaleMessages("en-US");
    const zhKeys = collectKeys(zhMessages).sort();
    const enKeys = collectKeys(enMessages).sort();
    expect(enKeys).toEqual(zhKeys);
    expect(zhKeys).toContain("common.localeLoadError");
  });

  it("rejects hardcoded Chinese/English JSX text and visible attributes", () => {
    expect(lintSnippet("export function A() { return <p>硬编码中文</p>; }").length).toBeGreaterThan(0);
    expect(lintSnippet("export function A() { return <button>Submit</button>; }").length).toBeGreaterThan(0);
    expect(lintSnippet("export function A() { return <input placeholder=\"Search\" />; }").length).toBeGreaterThan(0);
    expect(lintSnippet("export function A() { return <div aria-label=\"Close dialog\" />; }").length).toBeGreaterThan(0);
    expect(lintSnippet("export function A() { return <p>{\"Literal expression\"}</p>; }").length).toBeGreaterThan(0);
  });

  it("allows text rendered through t()", () => {
    const ok = lintSnippet(
      "export function A({ t }: { t: (k: string) => string }) { return <button aria-label={t('common.retry')}>{t('common.retry')}</button>; }",
    );
    expect(ok).toEqual([]);
  });
});
