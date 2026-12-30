#!/usr/bin/env node
/**
 * Static audit script for SV Studio offline prototype (F0).
 * Verifies:
 *  1. Every color literal in styles.css, index.html, app.js exists in tokens.json (plus §4 card shadow rgba).
 *  2. Every font-size declaration exists in tokens.json typography scale.
 *  3. Every border-radius declaration exists in tokens.json radius scale (or 0 / var(--r-*)).
 *  4. Zero external CDN/font/script/image URLs.
 *  5. Zero native <select> or <input type="checkbox">.
 *  6. Zero forbidden vendor/model/cost/VOC terms in visible prototype files.
 */
import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const protoDir = path.resolve(__dirname, "..");
const designDir = path.resolve(protoDir, "..");

const tokens = JSON.parse(fs.readFileSync(path.join(designDir, "tokens.json"), "utf8"));
const allowedColors = new Set(
  Object.values(tokens.colors).map((c) => c.value.toUpperCase())
);
// §4 surface elevation shadow explicitly defines these two rgba values:
const allowedShadowRgba = new Set([
  "rgba(15, 23, 42, 0.025)",
  "rgba(15, 23, 42, 0.08)"
]);
const allowedFontSizes = new Set(
  Object.values(tokens.typography).map((t) => t.fontSize.toLowerCase())
);
const allowedRadii = new Set([
  "0",
  "0px",
  ...Object.values(tokens.radius).map((r) => r.value.toLowerCase())
]);

const files = ["index.html", "styles.css", "app.js", "mock-data.js"];
const violations = [];

for (const fn of files) {
  const full = path.join(protoDir, fn);
  const content = fs.readFileSync(full, "utf8");
  const lines = content.split(/\r?\n/);

  lines.forEach((line, idx) => {
    const loc = `${fn}:${idx + 1}`;
    // Skip comment-only lines for hex/url checks
    const trimmed = line.trim();
    const isComment = trimmed.startsWith("/*") || trimmed.startsWith("*") || trimmed.startsWith("//");

    // 1. Hex colors
    const hexMatches = line.match(/#[0-9a-fA-F]{3,8}\b/g) || [];
    for (const h of hexMatches) {
      if (!allowedColors.has(h.toUpperCase())) {
        violations.push(`[color] ${loc}: non-token hex color ${h}`);
      }
    }

    // 2. rgb()/rgba()/hsl()
    const fnColorMatches = line.match(/\b(?:rgba?|hsla?)\([^)]+\)/gi) || [];
    for (const c of fnColorMatches) {
      const norm = c.replace(/\s*,\s*/g, ", ").toLowerCase();
      if (!allowedShadowRgba.has(norm)) {
        violations.push(`[color] ${loc}: non-token functional color ${c}`);
      }
    }

    // 3. font-size declarations
    const fsMatches = line.matchAll(/font-size\s*:\s*([^;}"']+)/gi);
    for (const m of fsMatches) {
      const val = m[1].trim().toLowerCase();
      if (!allowedFontSizes.has(val) && !val.startsWith("var(")) {
        violations.push(`[font-size] ${loc}: non-token font-size '${val}'`);
      }
    }

    // 4. border-radius declarations
    const brMatches = line.matchAll(/border-radius\s*:\s*([^;}"']+)/gi);
    for (const m of brMatches) {
      const raw = m[1].trim().toLowerCase();
      if (raw.startsWith("var(")) continue;
      for (const part of raw.split(/\s+/)) {
        if (!allowedRadii.has(part)) {
          violations.push(`[border-radius] ${loc}: non-token border-radius '${part}'`);
        }
      }
    }

    // 5. Native select & checkbox
    if (/<select\b/i.test(line)) {
      violations.push(`[native-control] ${loc}: forbidden <select> element`);
    }
    if (/type\s*=\s*["']checkbox["']/i.test(line)) {
      violations.push(`[native-control] ${loc}: forbidden native checkbox`);
    }

    // 6. External asset URLs (allow mock data example.com strings only in mock-data.js / placeholder / value)
    if (
      (fn === "styles.css" || fn === "index.html") &&
      /(?:https?:)?\/\//i.test(line) &&
      !isComment
    ) {
      violations.push(`[external-url] ${loc}: external URL reference in ${fn}`);
    }
    if (/@import\b/i.test(line) && !isComment) {
      violations.push(`[external-url] ${loc}: @import rule forbidden in offline prototype`);
    }

    // 7. Forbidden terms (vendor names, internal models, VOC leftovers, ellipsis)
    const forbidden = [
      ["vendor", /\b(tokenhub|pixverse|kling|seedance|tts-l1-v3|tencent_mps|tencent_vod)\b/i],
      ["cost", /¥\s*0\.025/i],
      ["voc", /(健康分|Review ID|斜纹柱|1v1 对比|一对一对比)/i],
      ["coming-soon", /(敬请期待|Coming Soon)/i],
      ["ellipsis", /(\.\.\.|…)/]
    ];
    for (const [kind, rx] of forbidden) {
      if (isComment) continue;
      // Ignore email mask literal "l***@example.com" (asterisks, not ellipsis) and JS spread
      if (kind === "ellipsis" && /@example\.com/.test(line)) continue;
      if (rx.test(line)) {
        violations.push(`[forbidden-${kind}] ${loc}: matched ${rx}`);
      }
    }
  });
}

const reportLines = [
  "SV Studio F0 Prototype Token & Redline Scan",
  `Allowed colors (${allowedColors.size}): ${[...allowedColors].sort().join(", ")}`,
  `Allowed shadow rgba (${allowedShadowRgba.size}): ${[...allowedShadowRgba].join(" | ")}`,
  `Allowed font sizes (${allowedFontSizes.size}): ${[...allowedFontSizes].sort().join(", ")}`,
  `Allowed border radii (${allowedRadii.size}): ${[...allowedRadii].sort().join(", ")}`,
  `Scanned files: ${files.join(", ")}`,
  `Violations: ${violations.length}`
];
if (violations.length) {
  reportLines.push(...violations.map((v) => `  - ${v}`));
}

const outPath = path.join(__dirname, "token-scan-report.txt");
fs.writeFileSync(outPath, reportLines.join("\n") + "\n", "utf8");
console.log(reportLines.join("\n"));
if (violations.length > 0) {
  process.exit(1);
}
