#!/usr/bin/env node
/**
 * Generate and verify apps/studio/src/styles/tokens.css from the single source of truth:
 * docs/product/studio/design/tokens.json
 *
 * Usage:
 *   node scripts/generate-tokens.mjs --write
 *   node scripts/generate-tokens.mjs --check
 */
import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const studioRoot = path.resolve(__dirname, "..");
const repoRoot = path.resolve(studioRoot, "../..");
const tokensJsonPath = path.join(repoRoot, "docs/product/studio/design/tokens.json");
const tokensCssPath = path.join(studioRoot, "src/styles/tokens.css");

const G16_PROVENANCE_COMMENT =
  "/* 出处：F0 G-16 补充（协调人 2026-12-30 批准，非 DESIGN.md 原文） */";

// Approved F0 G-16 additions (not in source/DESIGN.md yaml).
const NAMED_SPACING_SCALE = new Set(["xs", "sm", "md", "lg", "xl", "2xl"]);

const G16_Z_INDEX = {
  sticky: "20",
  drawer: "40",
  modal: "60",
  popover: "80",
  toast: "100",
};

const G16_DURATIONS = {
  fast: "140ms",
  base: "220ms",
  skeleton: "1400ms",
};

const G16_BACKDROP = {
  color: "var(--color-on-surface)",
  opacity: "0.32",
};

// Source: source/DESIGN.md §7 (popover max-height: 256px).
const DESIGN_SECTION7_DIMENSIONS = {
  "select-max-h": "256px",
};

function normalizeColorName(rawKey) {
  return rawKey.startsWith("light.") ? rawKey.slice("light.".length) : rawKey;
}

function parsePaddingParts(paddingValue) {
  if (!paddingValue) return [];
  return String(paddingValue).trim().split(/\s+/);
}

export function buildTokensCss(tokens) {
  const lines = [];
  lines.push("/*");
  lines.push(" * GENERATED FILE — DO NOT EDIT MANUALLY.");
  lines.push(" * Source: docs/product/studio/design/tokens.json");
  lines.push(" * Regenerate: npm --prefix apps/studio run tokens:generate");
  lines.push(" */");
  lines.push("");
  lines.push("@theme {");
  lines.push("  /* Disable Tailwind default palettes/radii/shadows so only approved tokens exist (G-14: zero green). */");
  lines.push("  --color-*: initial;");
  lines.push("  --radius-*: initial;");
  lines.push("  --shadow-*: initial;");
  lines.push("");

  // Colors
  lines.push("  /* Colors — source/DESIGN.md §2 */");
  for (const [key, entry] of Object.entries(tokens.colors)) {
    const cssName = normalizeColorName(key);
    lines.push(`  --color-${cssName}: ${entry.value};`);
  }
  lines.push("");

  // Font family (no web fonts imported; fallback stack verbatim from tokens.json)
  lines.push("  /* Font family — source/DESIGN.md §3 (no network fonts) */");
  lines.push(`  --font-sans: ${tokens.font_family.sans.value};`);
  lines.push("");

  // Typography scale
  lines.push("  /* Typography scale — source/DESIGN.md §3 */");
  for (const [key, entry] of Object.entries(tokens.typography)) {
    lines.push(`  --text-${key}: ${entry.fontSize};`);
    lines.push(`  --text-${key}--line-height: ${entry.lineHeight};`);
    lines.push(`  --text-${key}--letter-spacing: ${entry.letterSpacing};`);
    lines.push(`  --text-${key}--font-weight: ${entry.fontWeight};`);
  }
  lines.push("");

  // Radius
  lines.push("  /* Radius — source/DESIGN.md §4 */");
  for (const [key, entry] of Object.entries(tokens.radius)) {
    lines.push(`  --radius-${key}: ${entry.value};`);
  }
  lines.push("");

  // Spacing
  lines.push("  /* Spacing — source/DESIGN.md §5 */");
  lines.push(`  --spacing: ${tokens.spacing.unit.value};`);
  lines.push("  /*");
  lines.push("   * Named spacing keys (xs..2xl) and component/layout dimensions are scoped to Tailwind v4");
  lines.push("   * semantic namespaces (--width/--height/--size/--padding/--margin/--gap/--space/--inset)");
  lines.push("   * instead of --spacing-* inside @theme so max-w/min-w keep --container-* widths and");
  lines.push("   * zero max-w/min-w/w/h/size rules reference var(--spacing-*). Direct var(--spacing-*) refs live in :root.");
  lines.push("   */");
  for (const [key, entry] of Object.entries(tokens.spacing)) {
    if (!NAMED_SPACING_SCALE.has(key)) continue;
    lines.push(`  --padding-${key}: ${entry.value};`);
    lines.push(`  --margin-${key}: ${entry.value};`);
    lines.push(`  --gap-${key}: ${entry.value};`);
    lines.push(`  --space-${key}: ${entry.value};`);
    lines.push(`  --inset-${key}: ${entry.value};`);
  }

  // Layout & component dimensions — source/DESIGN.md §4 & §5
  lines.push("");
  lines.push("  /* Layout & component dimensions — source/DESIGN.md §4 & §5 */");
  const sp = tokens.spacing;
  const comps = tokens.components;
  const wellPad = parsePaddingParts(comps["surface-well"].padding);
  const tooltipPad = parsePaddingParts(comps["tooltip-glass"].padding);
  lines.push(`  --width-rail-width: ${sp["rail-width"].value};`);
  lines.push(`  --width-checkbox-size: ${comps["checkbox-custom"].width};`);
  lines.push(`  --width-select-height: ${comps["select-trigger"].height};`);
  lines.push(`  --width-touch-target: ${sp["touch-target"].value};`);
  lines.push(`  --height-topbar-height-narrow: ${sp["topbar-height-narrow"].value};`);
  lines.push(`  --height-filter-bar-height: ${sp["filter-bar-height"].value};`);
  lines.push(`  --height-top-card-height: ${sp["top-card-height"].value};`);
  lines.push(`  --height-bar-height: ${sp["bar-height"].value};`);
  lines.push(`  --height-touch-target: ${sp["touch-target"].value};`);
  lines.push(`  --height-btn-height: ${comps["button-primary"].height};`);
  lines.push(`  --height-segment-height: ${comps["segment-active"].height};`);
  lines.push(`  --height-select-height: ${comps["select-trigger"].height};`);
  lines.push(`  --height-checkbox-size: ${comps["checkbox-custom"].width};`);
  lines.push(`  --height-badge-height: ${comps["badge-neutral"].height};`);
  lines.push("  /* Select popover max-height — source/DESIGN.md §7 */");
  lines.push(`  --height-select-max-h: ${DESIGN_SECTION7_DIMENSIONS["select-max-h"]};`);
  lines.push(`  --size-checkbox-size: ${comps["checkbox-custom"].width};`);
  lines.push(`  --size-touch-target: ${sp["touch-target"].value};`);
  lines.push(`  --padding-page-padding: ${sp["page-padding"].value};`);
  lines.push(`  --padding-card-padding: ${sp["card-padding"].value};`);
  lines.push(`  --padding-segment-pad: ${comps["segment-track"].padding};`);
  lines.push(`  --padding-select-popover-pad: ${comps["select-popover"].padding};`);
  lines.push(`  --padding-well-py: ${wellPad[0]};`);
  lines.push(`  --padding-well-px: ${wellPad[1]};`);
  lines.push(`  --padding-tooltip-py: ${tooltipPad[0]};`);
  lines.push(`  --padding-tooltip-px: ${tooltipPad[1]};`);
  lines.push(`  --gap-card-gap: ${sp["card-gap"].value};`);
  lines.push("");

  // Shadows
  lines.push("  /* Shadows — source/DESIGN.md §4 */");
  for (const [key, entry] of Object.entries(tokens.shadows)) {
    lines.push(`  --shadow-${key}: ${entry.value};`);
  }
  lines.push("");

  // Motion easing
  lines.push("  /* Motion easing — source/DESIGN.md §7 */");
  lines.push(`  --ease-spring: ${tokens.motion["ease-spring"].value};`);
  lines.push("}");
  lines.push("");

  // G-16 supplement in :root so reduced-motion overrides propagate cleanly everywhere.
  lines.push(":root {");
  lines.push("  /* Named spacing tokens for direct CSS var(--spacing-*) lookups (not exposed to @theme width lookup). */");
  for (const [key, entry] of Object.entries(tokens.spacing)) {
    if (!NAMED_SPACING_SCALE.has(key)) continue;
    lines.push(`  --spacing-${key}: ${entry.value};`);
  }
  lines.push(`  --spacing-select-max-h: ${DESIGN_SECTION7_DIMENSIONS["select-max-h"]};`);
  lines.push(`  ${G16_PROVENANCE_COMMENT}`);
  for (const [key, val] of Object.entries(G16_Z_INDEX)) {
    lines.push(`  --z-${key}: ${val};`);
  }
  for (const [key, val] of Object.entries(G16_DURATIONS)) {
    lines.push(`  --duration-${key}: ${val};`);
  }
  lines.push(`  --backdrop-color: ${G16_BACKDROP.color};`);
  lines.push(`  --backdrop-opacity: ${G16_BACKDROP.opacity};`);
  lines.push("}");
  lines.push("");

  lines.push("@media (prefers-reduced-motion: reduce) {");
  lines.push("  :root {");
  lines.push(`    ${G16_PROVENANCE_COMMENT}`);
  for (const key of Object.keys(G16_DURATIONS)) {
    lines.push(`    --duration-${key}: 0ms;`);
  }
  lines.push("  }");
  lines.push("}");
  lines.push("");

  return lines.join("\n");
}

function collectAllowedValuesFromTokens(tokens) {
  const allowed = new Set(["initial", "var(--color-on-surface)"]);
  for (const entry of Object.values(tokens.colors)) allowed.add(entry.value);
  allowed.add(tokens.font_family.sans.value);
  for (const entry of Object.values(tokens.typography)) {
    allowed.add(entry.fontSize);
    allowed.add(entry.lineHeight);
    allowed.add(entry.letterSpacing);
    allowed.add(entry.fontWeight);
  }
  for (const entry of Object.values(tokens.radius)) allowed.add(entry.value);
  for (const entry of Object.values(tokens.spacing)) allowed.add(entry.value);
  for (const entry of Object.values(tokens.shadows)) allowed.add(entry.value);
  allowed.add(tokens.motion["ease-spring"].value);
  for (const entry of Object.values(tokens.components)) {
    for (const field of ["height", "width", "padding"]) {
      if (entry[field]) {
        allowed.add(entry[field]);
        for (const part of parsePaddingParts(entry[field])) {
          allowed.add(part);
        }
      }
    }
  }
  for (const val of Object.values(G16_Z_INDEX)) allowed.add(val);
  for (const val of Object.values(G16_DURATIONS)) allowed.add(val);
  allowed.add(G16_BACKDROP.opacity);
  allowed.add("0ms");
  for (const val of Object.values(DESIGN_SECTION7_DIMENSIONS)) allowed.add(val);
  return allowed;
}

export function verifyTokensCssContent(cssContent, tokens) {
  const errors = [];
  const expected = buildTokensCss(tokens);
  if (cssContent !== expected) {
    errors.push("src/styles/tokens.css is out of sync with scripts/generate-tokens.mjs output.");
  }

  const allowed = collectAllowedValuesFromTokens(tokens);
  const declRe = /^\s*(--[a-z0-9-*:]+)\s*:\s*([^;]+);/gim;
  for (const match of cssContent.matchAll(declRe)) {
    const prop = match[1].trim();
    const val = match[2].trim();
    if (!allowed.has(val)) {
      errors.push(`Token ${prop} uses untracked value "${val}" not found in tokens.json or approved G-16 supplement.`);
    }
  }

  if (!cssContent.includes(G16_PROVENANCE_COMMENT)) {
    errors.push("Missing required G-16 provenance comment in tokens.css.");
  }
  if (/https?:\/\//i.test(cssContent)) {
    errors.push("tokens.css must not contain external URLs or web font links.");
  }
  return errors;
}

function main() {
  const args = process.argv.slice(2);
  const mode = args.includes("--check") ? "check" : args.includes("--write") ? "write" : "check";
  const tokens = JSON.parse(fs.readFileSync(tokensJsonPath, "utf-8"));
  const generated = buildTokensCss(tokens);

  if (mode === "write") {
    fs.mkdirSync(path.dirname(tokensCssPath), { recursive: true });
    fs.writeFileSync(tokensCssPath, generated, "utf-8");
    console.log(`[tokens] wrote ${path.relative(repoRoot, tokensCssPath)}`);
    return;
  }

  if (!fs.existsSync(tokensCssPath)) {
    console.error(`[tokens] FAIL: missing ${path.relative(repoRoot, tokensCssPath)}`);
    process.exit(1);
  }
  const current = fs.readFileSync(tokensCssPath, "utf-8");
  const errors = verifyTokensCssContent(current, tokens);
  if (errors.length > 0) {
    for (const err of errors) {
      console.error(`[tokens] FAIL: ${err}`);
    }
    process.exit(1);
  }
  console.log("[tokens] PASS: tokens.css matches docs/product/studio/design/tokens.json (including approved G-16 supplement)");
}

const isEntrypoint = process.argv[1] && path.resolve(process.argv[1]) === fileURLToPath(import.meta.url);
if (isEntrypoint) {
  main();
}
