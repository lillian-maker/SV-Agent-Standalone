import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import { Linter } from "eslint";
import tseslint from "typescript-eslint";
import { describe, expect, it } from "vitest";

import {
  checkLazyChunkBudgets,
  scanDistCssForSpacingShadowing,
  scanDistForMapFiles,
  scanDistForMockArtifacts,
  scanEntrySourcemapSources,
  scanSourcemapForMockSources,
} from "../../../scripts/check-bundle-budget.mjs";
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
          "studio-design/no-ambiguous-size-scale": "error",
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
      'export function A() { return <div className="bg-surface text-on-surface border border-border rounded-xl p-xl shadow-card max-w-md sm:max-w-xs min-w-sm h-4 w-4 size-4 w-rail-width h-btn-height"><a href="#main-content">x</a><input type="search" /></div>; }',
    );
    expect(clean).toEqual([]);
  });

  it("blocks ambiguous xs..7xl size scale classes on w-/h-/size-/min-h-/max-h-", () => {
    expect(lintDesignSnippet('export function A() { return <div className="w-lg" />; }').length).toBeGreaterThan(0);
    expect(lintDesignSnippet('export function A() { return <div className="h-xl" />; }').length).toBeGreaterThan(0);
    expect(lintDesignSnippet('export function A() { return <div className="size-md" />; }').length).toBeGreaterThan(0);
    expect(lintDesignSnippet('export function A() { return <div className="min-h-sm" />; }').length).toBeGreaterThan(0);
    expect(lintDesignSnippet('export function A() { return <div className="max-h-2xl" />; }').length).toBeGreaterThan(0);
    expect(lintDesignSnippet('export function A() { return <div className="sm:w-xs" />; }').length).toBeGreaterThan(0);
    expect(lintDesignSnippet('export function A() { return <div className="h-7xl" />; }').length).toBeGreaterThan(0);
  });
});

describe("dist CSS Tailwind v4 width shadowing guard", () => {
  it("allows container scale widths, semantic width/height tokens, and numeric spacing multipliers", () => {
    const cleanCss =
      ".max-w-md{max-width:var(--container-md)}.sm\\:max-w-xs{max-width:var(--container-xs)}.w-rail-width{width:var(--width-rail-width)}.h-btn-height{height:var(--height-btn-height)}.h-4{height:calc(var(--spacing)*4)}.gap-md{gap:var(--gap-md)}.p-md{padding:var(--padding-md)}";
    expect(scanDistCssForSpacingShadowing(cleanCss, "index.css")).toEqual([]);
  });

  it("blocks any max-w, min-w, w, h, or size rule pointing to var(--spacing-*)", () => {
    expect(
      scanDistCssForSpacingShadowing(".max-w-md{max-width:var(--spacing-md)}", "index.css").length,
    ).toBeGreaterThan(0);
    expect(
      scanDistCssForSpacingShadowing(".sm\\:max-w-xs{max-width:var(--spacing-xs)}", "index.css").length,
    ).toBeGreaterThan(0);
    expect(
      scanDistCssForSpacingShadowing(".min-w-sm{min-width:var(--spacing-sm)}", "index.css").length,
    ).toBeGreaterThan(0);
    expect(
      scanDistCssForSpacingShadowing(".w-rail-width{width:var(--spacing-rail-width)}", "index.css").length,
    ).toBeGreaterThan(0);
    expect(
      scanDistCssForSpacingShadowing(".h-btn-height{height:var(--spacing-btn-height)}", "index.css").length,
    ).toBeGreaterThan(0);
    expect(
      scanDistCssForSpacingShadowing(".size-md{width:var(--spacing-md);height:var(--spacing-md)}", "index.css").length,
    ).toBeGreaterThan(0);
  });
});

describe("bundle budget lazy chunk and entry sourcemap guards", () => {
  it("enforces per-lazy-chunk gzip ceiling and prints offending chunk name", () => {
    expect(
      checkLazyChunkBudgets([{ file: "assets/OkPage-abc.js", raw: 80_000, gzip: 30_000 }], 40_000),
    ).toEqual([]);
    const violations = checkLazyChunkBudgets(
      [{ file: "assets/BigPage-xyz.js", raw: 120_000, gzip: 41_200 }],
      40_000,
    );
    expect(violations).toHaveLength(1);
    expect(violations[0]).toContain("assets/BigPage-xyz.js");
    expect(violations[0]).toContain("41.20 kB gzip");
  });

  it("blocks feature messages and en-US locale pack in entry JS sourcemap", () => {
    expect(
      scanEntrySourcemapSources(
        [
          "src/api/http.ts",
          "src/i18n/locales/zh-CN/common.ts",
          "src/features/auth/AuthContext.tsx",
        ],
        "assets/index.js",
      ),
    ).toEqual([]);

    expect(
      scanEntrySourcemapSources(["../../src/features/create/messages.ts"], "assets/index.js")[0],
    ).toContain("[entry-feature-messages]");
    expect(
      scanEntrySourcemapSources(
        ["../../src/features/projects/workspace/workspaceMessages.ts"],
        "assets/index.js",
      )[0],
    ).toContain("[entry-feature-messages]");
    expect(
      scanEntrySourcemapSources(["../../src/i18n/locales/en-US/common.ts"], "assets/index.js")[0],
    ).toContain("[entry-en-locale]");
  });

  it("forbids any .map file inside deployable dist/", () => {
    const tmp = fs.mkdtempSync(path.join(os.tmpdir(), "studio-map-guard-"));
    try {
      const assetsDir = path.join(tmp, "assets");
      fs.mkdirSync(assetsDir, { recursive: true });
      fs.writeFileSync(path.join(assetsDir, "index.js"), "console.log(1);");
      expect(scanDistForMapFiles(tmp)).toEqual([]);

      fs.writeFileSync(path.join(assetsDir, "index.js.map"), "{}");
      const violations = scanDistForMapFiles(tmp);
      expect(violations).toHaveLength(1);
      expect(violations[0]).toContain("[dist-sourcemap-forbidden]");
      expect(violations[0]).toContain("index.js.map");
    } finally {
      fs.rmSync(tmp, { recursive: true, force: true });
    }
  });

  it("blocks mock middleware and MSW artifacts in production dist and sourcemaps", () => {
    const tmp = fs.mkdtempSync(path.join(os.tmpdir(), "studio-mock-guard-"));
    try {
      const assetsDir = path.join(tmp, "_studio");
      fs.mkdirSync(assetsDir, { recursive: true });
      fs.writeFileSync(path.join(tmp, "index.html"), '<script type="module" src="/_studio/index.js"></script>');
      fs.writeFileSync(path.join(assetsDir, "index.js"), "console.log('clean production build');");
      expect(scanDistForMockArtifacts(tmp)).toEqual([]);

      fs.writeFileSync(path.join(assetsDir, "leak.js"), "const k = 'sv_studio_mock_session'; setupServer();");
      const violations = scanDistForMockArtifacts(tmp);
      expect(violations.length).toBeGreaterThanOrEqual(2);
      expect(violations.join("\n")).toContain("[dist-mock-forbidden]");
    } finally {
      fs.rmSync(tmp, { recursive: true, force: true });
    }

    expect(scanSourcemapForMockSources(["src/api/http.ts"], "_studio/index.js")).toEqual([]);
    expect(scanSourcemapForMockSources(["../../src/mocks/handlers.ts"], "_studio/chunk.js")[0]).toContain(
      "[mock-source-forbidden]",
    );
    expect(scanSourcemapForMockSources(["node_modules/msw/lib/core/index.mjs"], "_studio/chunk.js")[0]).toContain(
      "[mock-source-forbidden]",
    );
    expect(
      scanSourcemapForMockSources(["../../docs/product/studio/mocks/manifest.json"], "_studio/chunk.js")[0],
    ).toContain("[mock-source-forbidden]");
  });
});
