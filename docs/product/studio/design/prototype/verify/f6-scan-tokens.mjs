#!/usr/bin/env node
/**
 * Static token & redline scanner for SV Studio F6 offline prototype.
 * Does not touch F0 or F4 prototype files.
 */
import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const protoDir = path.resolve(__dirname, "..");
const designDir = path.resolve(protoDir, "..");

const tokens = JSON.parse(fs.readFileSync(path.join(designDir, "tokens.json"), "utf8"));
const allowedColors = new Set(Object.values(tokens.colors).map((c) => c.value.toUpperCase()));
const allowedShadowRgba = new Set([
  "rgba(15, 23, 42, 0.025)",
  "rgba(15, 23, 42, 0.08)",
  "rgba(15, 23, 42, 0.32)"
]);
const allowedFontSizes = new Set(
  Object.values(tokens.typography).map((t) => t.fontSize.toLowerCase())
);
const allowedRadii = new Set([
  "0",
  "0px",
  ...Object.values(tokens.radius).map((r) => r.value.toLowerCase())
]);

const files = [
  "f6-avatar-multilingual.html",
  "f6-avatar-multilingual.css",
  "f6-avatar-multilingual-data.js",
  "f6-avatar-multilingual.js"
];
const violations = [];

for (const fn of files) {
  const full = path.join(protoDir, fn);
  const content = fs.readFileSync(full, "utf8");
  const lines = content.split(/\r?\n/);

  lines.forEach((line, idx) => {
    const loc = `${fn}:${idx + 1}`;
    const trimmed = line.trim();
    const isComment = trimmed.startsWith("/*") || trimmed.startsWith("*") || trimmed.startsWith("//");

    const hexMatches = line.match(/#[0-9a-fA-F]{3,8}\b/g) || [];
    for (const h of hexMatches) {
      if (!allowedColors.has(h.toUpperCase())) {
        violations.push(`[color] ${loc}: non-token hex color ${h}`);
      }
    }

    const fnColorMatches = line.match(/\b(?:rgba?|hsla?)\([^)]+\)/gi) || [];
    for (const c of fnColorMatches) {
      const norm = c.replace(/\s*,\s*/g, ", ").toLowerCase();
      if (!allowedShadowRgba.has(norm)) {
        violations.push(`[color] ${loc}: non-token functional color ${c}`);
      }
    }

    const fsMatches = line.matchAll(/font-size\s*:\s*([^;}"']+)/gi);
    for (const m of fsMatches) {
      const val = m[1].trim().toLowerCase();
      if (!allowedFontSizes.has(val) && !val.startsWith("var(")) {
        violations.push(`[font-size] ${loc}: non-token font-size '${val}'`);
      }
    }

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

    if (/<select\b/i.test(line)) {
      violations.push(`[native-control] ${loc}: forbidden <select> element`);
    }
    if (/type\s*=\s*["'](?:checkbox|radio)["']/i.test(line)) {
      violations.push(`[native-control] ${loc}: forbidden native checkbox/radio`);
    }

    if (
      (fn === "f6-avatar-multilingual.css" || fn === "f6-avatar-multilingual.html") &&
      /(?:https?:)?\/\//i.test(line) &&
      !isComment
    ) {
      violations.push(`[external-url] ${loc}: external URL reference in ${fn}`);
    }
    if (/@import\b/i.test(line) && !isComment) {
      violations.push(`[external-url] ${loc}: @import rule forbidden in offline prototype`);
    }

    const forbidden = [
      ["vendor", /\b(heygen|synthesia|creatify|arcads|elevenlabs|deepl|tokenhub|tencent_mps|tencent_vod)\b/i],
      ["price-card", /\bprice_card_version\b|\bsell-provisional-v/i],
      ["rights-draft", /待法务审定|pending_owner_approval|草稿·/],
      ["voc", /(健康分|Review ID|斜纹柱|1v1 对比|一对一对比)/i],
      ["coming-soon", /(敬请期待|即将推出|Coming Soon)/i],
      ["ellipsis", /(\.\.\.|…)/]
    ];
    for (const [kind, rx] of forbidden) {
      if (isComment) continue;
      if (rx.test(line)) {
        violations.push(`[forbidden-${kind}] ${loc}: matched ${rx}`);
      }
    }
  });
}

const reportLines = [
  "SV Studio F6 Prototype Token & Redline Scan",
  `Allowed colors (${allowedColors.size}): ${[...allowedColors].sort().join(", ")}`,
  `Allowed shadow/backdrop rgba (${allowedShadowRgba.size}): ${[...allowedShadowRgba].join(" | ")}`,
  `Allowed font sizes (${allowedFontSizes.size}): ${[...allowedFontSizes].sort().join(", ")}`,
  `Allowed border radii (${allowedRadii.size}): ${[...allowedRadii].sort().join(", ")}`,
  `Scanned files: ${files.join(", ")}`,
  `Violations: ${violations.length}`
];
if (violations.length) {
  reportLines.push(...violations.map((v) => `  - ${v}`));
}

const outPath = path.join(__dirname, "f6-token-scan-report.txt");
fs.writeFileSync(outPath, reportLines.join("\n") + "\n", "utf8");
console.log(reportLines.join("\n"));
if (violations.length > 0) {
  process.exit(1);
}
