import fs from "node:fs";
import path from "node:path";
import { describe, expect, it } from "vitest";

import { buildTokensCss, verifyTokensCssContent } from "../../../scripts/generate-tokens.mjs";
import { cn } from "../../lib/utils";

const studioRoot = path.resolve(import.meta.dirname, "../../..");
const repoRoot = path.resolve(studioRoot, "../..");
const tokensJsonPath = path.join(repoRoot, "docs/product/studio/design/tokens.json");
const tokensCssPath = path.join(studioRoot, "src/styles/tokens.css");

function hexToRgb(hex: string): [number, number, number] {
  const clean = hex.replace("#", "");
  const r = parseInt(clean.slice(0, 2), 16);
  const g = parseInt(clean.slice(2, 4), 16);
  const b = parseInt(clean.slice(4, 6), 16);
  return [r, g, b];
}

function rgbHueDegrees(r: number, g: number, b: number): number | null {
  const rn = r / 255;
  const gn = g / 255;
  const bn = b / 255;
  const max = Math.max(rn, gn, bn);
  const min = Math.min(rn, gn, bn);
  const delta = max - min;
  if (delta < 0.04) return null; // Neutral gray/white/black
  let h: number;
  if (max === rn) h = ((gn - bn) / delta) % 6;
  else if (max === gn) h = (bn - rn) / delta + 2;
  else h = (rn - gn) / delta + 4;
  return ((h * 60) + 360) % 360;
}

describe("design tokens single source of truth", () => {
  it("keeps src/styles/tokens.css strictly generated from docs/product/studio/design/tokens.json", () => {
    const tokens = JSON.parse(fs.readFileSync(tokensJsonPath, "utf-8")) as Record<string, unknown>;
    const css = fs.readFileSync(tokensCssPath, "utf-8");

    expect(css).toBe(buildTokensCss(tokens));
    expect(verifyTokensCssContent(css, tokens)).toEqual([]);
  });

  it("includes G-16 provenance comment and zeroes all durations under prefers-reduced-motion", () => {
    const css = fs.readFileSync(tokensCssPath, "utf-8");
    expect(css).toContain("F0 G-16 补充（协调人 2026-12-30 批准，非 DESIGN.md 原文）");
    expect(css).toContain("--z-sticky: 20;");
    expect(css).toContain("--z-drawer: 40;");
    expect(css).toContain("--z-modal: 60;");
    expect(css).toContain("--z-popover: 80;");
    expect(css).toContain("--z-toast: 100;");
    expect(css).toContain("--duration-fast: 140ms;");
    expect(css).toContain("--duration-base: 220ms;");
    expect(css).toContain("--duration-skeleton: 1400ms;");

    const reducedIdx = css.indexOf("@media (prefers-reduced-motion: reduce)");
    expect(reducedIdx).toBeGreaterThan(-1);
    const reducedBlock = css.slice(reducedIdx);
    expect(reducedBlock).toContain("--duration-fast: 0ms;");
    expect(reducedBlock).toContain("--duration-base: 0ms;");
    expect(reducedBlock).toContain("--duration-skeleton: 0ms;");
  });

  it("keeps named spacing tokens scoped so Tailwind v4 max-w/min-w/w use container scale", () => {
    const css = fs.readFileSync(tokensCssPath, "utf-8");
    const themeStart = css.indexOf("@theme {");
    const rootStart = css.indexOf(":root {");
    expect(themeStart).toBeGreaterThan(-1);
    expect(rootStart).toBeGreaterThan(themeStart);
    const themeBlock = css.slice(themeStart, rootStart);
    const rootBlock = css.slice(rootStart);

    expect(themeBlock).not.toMatch(/--spacing-[a-z0-9-]+:/);
    expect(themeBlock).toContain("--width-rail-width: 68px;");
    expect(themeBlock).toContain("--height-btn-height: 36px;");
    expect(themeBlock).toContain("--padding-md: 14px;");
    expect(themeBlock).toContain("--gap-md: 14px;");
    expect(themeBlock).toContain("--gap-card-gap: 16px;");
    expect(themeBlock).toContain("--margin-md: 14px;");
    expect(themeBlock).toContain("--inset-sm: 8px;");
    expect(themeBlock).toContain("--space-md: 14px;");
    expect(rootBlock).toContain("--spacing-xl: 20px;");
    expect(rootBlock).toContain("--spacing-select-max-h: 256px;");
  });

  it("contains zero green colors (G-14) and zero external web font URLs", () => {
    const css = fs.readFileSync(tokensCssPath, "utf-8");
    expect(css).not.toMatch(/https?:\/\//i);
    expect(css).not.toMatch(/@import/i);
    expect(css).toContain("--color-*: initial;");

    const hexMatches = [...css.matchAll(/#[0-9a-fA-F]{6}\b/g)].map((m) => m[0]);
    expect(hexMatches.length).toBeGreaterThan(0);
    for (const hex of hexMatches) {
      const [r, g, b] = hexToRgb(hex);
      const hue = rgbHueDegrees(r, g, b);
      if (hue !== null) {
        // Strictly reject green hue band [80°, 170°].
        expect(hue >= 80 && hue <= 170, `Unexpected green color ${hex} (hue=${hue})`).toBe(false);
      }
    }
  });

  it("preserves every custom typography class in cn() alongside text color classes", () => {
    const tokens = JSON.parse(fs.readFileSync(tokensJsonPath, "utf-8")) as {
      typography: Record<string, unknown>;
    };
    const keys = Object.keys(tokens.typography);
    expect(keys.length).toBeGreaterThan(0);
    for (const key of keys) {
      expect(cn(`text-${key} text-primary`)).toBe(`text-${key} text-primary`);
      expect(cn(`text-primary text-${key}`)).toBe(`text-primary text-${key}`);
    }
    expect(cn("text-micro text-page-title")).toBe("text-page-title");
    expect(cn("text-primary text-risk")).toBe("text-risk");
  });
});
