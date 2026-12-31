import { Linter } from "eslint";
import tseslint from "typescript-eslint";
import { describe, expect, it } from "vitest";

import studioDesignPlugin from "../../../scripts/eslint-plugin-studio-design.mjs";

function lintDesignSnippet(code: string) {
  const linter = new Linter();
  return linter.verify(
    code,
    [
      {
        files: ["**/*.tsx"],
        languageOptions: {
          parser: tseslint.parser,
          parserOptions: { ecmaFeatures: { jsx: true }, sourceType: "module" },
        },
        plugins: { "studio-design": studioDesignPlugin },
        rules: {
          "studio-design/no-color-literals": "error",
          "studio-design/no-tailwind-arbitrary-values": "error",
          "studio-design/no-inline-visual-style": "error",
          "studio-design/no-native-form-controls": "error",
        },
      },
    ],
    "Sample.tsx",
  );
}

describe("studio design system ESLint guards", () => {
  it("blocks hex, rgb, hsl, named colors, Tailwind default palettes, and G-15 contrast violation", () => {
    expect(lintDesignSnippet('export const a = "#396397";').length).toBeGreaterThan(0);
    expect(lintDesignSnippet('export const a = "rgb(15, 23, 42)";').length).toBeGreaterThan(0);
    expect(lintDesignSnippet('export const a = "hsl(213, 45%, 41%)";').length).toBeGreaterThan(0);
    expect(lintDesignSnippet('export function A() { return <svg fill="red" />; }').length).toBeGreaterThan(0);
    expect(lintDesignSnippet('export function A() { return <div className="bg-green-500" />; }').length).toBeGreaterThan(0);
    expect(
      lintDesignSnippet('export function A() { return <span className="bg-surface-soft text-on-surface-muted" />; }').length,
    ).toBeGreaterThan(0);
  });

  it("blocks Tailwind arbitrary dimension and value classes", () => {
    expect(lintDesignSnippet('export function A() { return <div className="w-[13px]" />; }').length).toBeGreaterThan(0);
    expect(lintDesignSnippet('export function A() { return <span className="text-[15px]" />; }').length).toBeGreaterThan(0);
    expect(lintDesignSnippet('export function A() { return <div className="rounded-[7px]" />; }').length).toBeGreaterThan(0);
  });

  it("blocks inline style visual properties and literal values", () => {
    expect(lintDesignSnippet('export function A() { return <div style={{ width: 120 }} />; }').length).toBeGreaterThan(0);
    expect(lintDesignSnippet('export function A() { return <div style={{ padding: "8px" }} />; }').length).toBeGreaterThan(0);
    expect(lintDesignSnippet('export function A() { return <div style={{ opacity: 0.5 }} />; }').length).toBeGreaterThan(0);
  });

  it("blocks native select, checkbox, and radio controls", () => {
    expect(lintDesignSnippet("export function A() { return <select><option>x</option></select>; }").length).toBeGreaterThan(0);
    expect(lintDesignSnippet('export function A() { return <input type="checkbox" />; }').length).toBeGreaterThan(0);
    expect(lintDesignSnippet('export function A() { return <input type="radio" />; }').length).toBeGreaterThan(0);
  });

  it("allows token-based Tailwind classes, hash anchors, and non-banned input types", () => {
    const clean = lintDesignSnippet(
      'export function A() { return <div className="bg-surface text-on-surface border border-border rounded-xl p-xl shadow-card"><a href="#main-content">x</a><input type="search" /></div>; }',
    );
    expect(clean).toEqual([]);
  });
});
