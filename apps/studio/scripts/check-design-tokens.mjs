#!/usr/bin/env node
/**
 * Design token guard for non-token CSS files and index.html in apps/studio.
 * Also verifies src/styles/tokens.css matches docs/product/studio/design/tokens.json.
 */
import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";

import { scanDistCssForSpacingShadowing } from "./check-bundle-budget.mjs";
import { verifyTokensCssContent } from "./generate-tokens.mjs";

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const studioRoot = path.resolve(__dirname, "..");
const repoRoot = path.resolve(studioRoot, "../..");
const tokensJsonPath = path.join(repoRoot, "docs/product/studio/design/tokens.json");
const tokensCssPath = path.join(studioRoot, "src/styles/tokens.css");

const NAMED_COLORS = new Set([
  "aliceblue", "antiquewhite", "aqua", "aquamarine", "azure", "beige", "bisque", "black",
  "blanchedalmond", "blue", "blueviolet", "brown", "burlywood", "cadetblue", "chartreuse",
  "chocolate", "coral", "cornflowerblue", "cornsilk", "crimson", "cyan", "darkblue", "darkcyan",
  "darkgoldenrod", "darkgray", "darkgreen", "darkgrey", "darkkhaki", "darkmagenta", "darkolivegreen",
  "darkorange", "darkorchid", "darkred", "darksalmon", "darkseagreen", "darkslateblue",
  "darkslategray", "darkslategrey", "darkturquoise", "darkviolet", "deeppink", "deepskyblue",
  "dimgray", "dimgrey", "dodgerblue", "firebrick", "floralwhite", "forestgreen", "fuchsia",
  "gainsboro", "ghostwhite", "gold", "goldenrod", "gray", "green", "greenyellow", "grey",
  "honeydew", "hotpink", "indianred", "indigo", "ivory", "khaki", "lavender", "lavenderblush",
  "lawngreen", "lemonchiffon", "lightblue", "lightcoral", "lightcyan", "lightgoldenrodyellow",
  "lightgray", "lightgreen", "lightgrey", "lightpink", "lightsalmon", "lightseagreen",
  "lightskyblue", "lightslategray", "lightslategrey", "lightsteelblue", "lightyellow", "lime",
  "limegreen", "linen", "magenta", "maroon", "mediumaquamarine", "mediumblue", "mediumorchid",
  "mediumpurple", "mediumseagreen", "mediumslateblue", "mediumspringgreen", "mediumturquoise",
  "mediumvioletred", "midnightblue", "mintcream", "mistyrose", "moccasin", "navajowhite",
  "navy", "oldlace", "olive", "olivedrab", "orange", "orangered", "orchid", "palegoldenrod",
  "palegreen", "paleturquoise", "palevioletred", "papayawhip", "peachpuff", "peru", "pink",
  "plum", "powderblue", "purple", "rebeccapurple", "red", "rosybrown", "royalblue", "saddlebrown",
  "salmon", "sandybrown", "seagreen", "seashell", "sienna", "silver", "skyblue", "slateblue",
  "slategray", "slategrey", "snow", "springgreen", "steelblue", "tan", "teal", "thistle",
  "tomato", "turquoise", "violet", "wheat", "white", "whitesmoke", "yellow", "yellowgreen",
]);

function walkCssFiles(dir, out = []) {
  for (const entry of fs.readdirSync(dir, { withFileTypes: true })) {
    const full = path.join(dir, entry.name);
    if (entry.isDirectory()) {
      walkCssFiles(full, out);
    } else if (entry.name.endsWith(".css")) {
      out.push(full);
    }
  }
  return out;
}

function stripCssComments(source) {
  return source.replace(/\/\*[\s\S]*?\*\//g, (m) => m.replace(/[^\n]/g, " "));
}

function scanNonTokenCss(filePath, content) {
  const violations = [];
  const clean = stripCssComments(content);
  const lines = clean.split(/\r?\n/);

  lines.forEach((line, idx) => {
    const loc = `${path.relative(studioRoot, filePath)}:${idx + 1}`;
    if (/#[0-9a-fA-F]{3,8}\b/.test(line)) {
      violations.push(`[color-hex] ${loc}: ${line.trim()}`);
    }
    if (/\b(?:rgba?|hsla?|oklch|oklab|lch|lab|color-mix)\s*\(/i.test(line)) {
      violations.push(`[color-fn] ${loc}: ${line.trim()}`);
    }
    const colorPropMatch = line.match(
      /\b(?:color|background|background-color|border-color|outline-color|fill|stroke|caret-color|text-decoration-color)\s*:\s*([^;]+)/i,
    );
    if (colorPropMatch) {
      const value = colorPropMatch[1].trim().toLowerCase();
      for (const word of value.split(/[^a-z]+/)) {
        if (NAMED_COLORS.has(word)) {
          violations.push(`[color-named] ${loc}: named color "${word}" is forbidden outside tokens.css`);
        }
      }
    }
    const fontSizeMatch = line.match(/\bfont-size\s*:\s*([^;]+)/i);
    if (fontSizeMatch) {
      const val = fontSizeMatch[1].trim();
      if (!val.startsWith("var(") && !["inherit", "initial", "unset"].includes(val)) {
        violations.push(`[font-size] ${loc}: raw font-size "${val}" must use var(--...)`);
      }
    }
    const radiusMatch = line.match(/\bborder-radius\s*:\s*([^;]+)/i);
    if (radiusMatch) {
      const val = radiusMatch[1].trim();
      if (!val.startsWith("var(") && !["0", "0px", "inherit"].includes(val)) {
        violations.push(`[border-radius] ${loc}: raw border-radius "${val}" must use var(--...)`);
      }
    }
    const shadowMatch = line.match(/\bbox-shadow\s*:\s*([^;]+)/i);
    if (shadowMatch) {
      const val = shadowMatch[1].trim();
      if (!val.startsWith("var(") && !["none", "inherit"].includes(val)) {
        violations.push(`[box-shadow] ${loc}: raw box-shadow "${val}" must use var(--...)`);
      }
    }
    if (/\b(?:https?:)?\/\//i.test(line) || /@import\s+url\s*\(/i.test(line)) {
      violations.push(`[external-url] ${loc}: external URL or web font import is forbidden`);
    }
  });
  return violations;
}

function scanIndexHtml(filePath, content) {
  const violations = [];
  const lines = content.split(/\r?\n/);
  lines.forEach((line, idx) => {
    const loc = `${path.relative(studioRoot, filePath)}:${idx + 1}`;
    if (/<link\b[^>]*rel=["'](?:stylesheet|preconnect|preload)["'][^>]*href=["']https?:/i.test(line)) {
      violations.push(`[external-font] ${loc}: external stylesheet/font link forbidden`);
    }
    if (/<select\b/i.test(line) || /type=["'](?:checkbox|radio)["']/i.test(line)) {
      violations.push(`[native-control] ${loc}: forbidden native control in index.html`);
    }
  });
  return violations;
}

function main() {
  const tokens = JSON.parse(fs.readFileSync(tokensJsonPath, "utf-8"));
  if (!fs.existsSync(tokensCssPath)) {
    console.error("[design-tokens] FAIL: missing src/styles/tokens.css");
    process.exit(1);
  }
  const tokenErrors = verifyTokensCssContent(fs.readFileSync(tokensCssPath, "utf-8"), tokens);
  const violations = [...tokenErrors];

  const cssFiles = walkCssFiles(path.join(studioRoot, "src")).filter(
    (file) => path.resolve(file) !== path.resolve(tokensCssPath),
  );
  for (const file of cssFiles) {
    violations.push(...scanNonTokenCss(file, fs.readFileSync(file, "utf-8")));
  }

  const indexHtmlPath = path.join(studioRoot, "index.html");
  if (fs.existsSync(indexHtmlPath)) {
    violations.push(...scanIndexHtml(indexHtmlPath, fs.readFileSync(indexHtmlPath, "utf-8")));
  }

  const distAssetsDir = path.join(studioRoot, "dist/assets");
  if (fs.existsSync(distAssetsDir)) {
    for (const name of fs.readdirSync(distAssetsDir).filter((f) => f.endsWith(".css")).sort()) {
      const cssText = fs.readFileSync(path.join(distAssetsDir, name), "utf-8");
      violations.push(...scanDistCssForSpacingShadowing(cssText, `dist/assets/${name}`));
    }
  }

  if (violations.length > 0) {
    for (const v of violations) {
      console.error(`[design-tokens] FAIL: ${v}`);
    }
    process.exit(1);
  }

  console.log(`[design-tokens] PASS: tokens.css verified and ${cssFiles.length} non-token CSS file(s) clean`);
}

main();
