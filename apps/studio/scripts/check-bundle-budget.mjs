import { spawnSync } from "node:child_process";
import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import { fileURLToPath } from "node:url";
import zlib from "node:zlib";

const DEFAULT_MAX_ENTRY_JS_RAW_BYTES = 320_000;
const DEFAULT_MAX_ENTRY_JS_GZIP_BYTES = 100_000;
const DEFAULT_MAX_ENTRY_CSS_RAW_BYTES = 75_000;
const DEFAULT_MAX_ENTRY_CSS_GZIP_BYTES = 14_000;
const DEFAULT_MAX_LAZY_JS_GZIP_BYTES = 40_000;

function parseArgs(argv) {
  const opts = {
    distDir: path.resolve(import.meta.dirname, "..", "dist"),
    sourcemapDir: null,
    skipSourcemapBuild: false,
    maxEntryJsRaw: DEFAULT_MAX_ENTRY_JS_RAW_BYTES,
    maxEntryJsGzip: DEFAULT_MAX_ENTRY_JS_GZIP_BYTES,
    maxEntryCssRaw: DEFAULT_MAX_ENTRY_CSS_RAW_BYTES,
    maxEntryCssGzip: DEFAULT_MAX_ENTRY_CSS_GZIP_BYTES,
    maxLazyJsGzip: DEFAULT_MAX_LAZY_JS_GZIP_BYTES,
    json: false,
  };
  for (let i = 0; i < argv.length; i += 1) {
    const flag = argv[i];
    const next = argv[i + 1];
    if (flag === "--dist" && next) {
      opts.distDir = path.resolve(next);
      i += 1;
    } else if (flag === "--sourcemap-dir" && next) {
      opts.sourcemapDir = path.resolve(next);
      i += 1;
    } else if (flag === "--skip-sourcemap-build") {
      opts.skipSourcemapBuild = true;
    } else if (flag === "--max-js-raw" && next) {
      opts.maxEntryJsRaw = Number(next);
      i += 1;
    } else if (flag === "--max-js-gzip" && next) {
      opts.maxEntryJsGzip = Number(next);
      i += 1;
    } else if (flag === "--max-css-raw" && next) {
      opts.maxEntryCssRaw = Number(next);
      i += 1;
    } else if (flag === "--max-css-gzip" && next) {
      opts.maxEntryCssGzip = Number(next);
      i += 1;
    } else if (flag === "--max-lazy-js-gzip" && next) {
      opts.maxLazyJsGzip = Number(next);
      i += 1;
    } else if (flag === "--json") {
      opts.json = true;
    }
  }
  return opts;
}

function normalizeAssetRel(rawHref, basePrefix = "/") {
  const withoutQuery = rawHref.split("?")[0].split("#")[0];
  const normalizedBase = basePrefix.startsWith("/") ? basePrefix : `/${basePrefix}`;
  if (normalizedBase !== "/" && withoutQuery.startsWith(normalizedBase)) {
    return withoutQuery.slice(normalizedBase.length).replace(/^\/+/, "");
  }
  if (withoutQuery.startsWith("./")) {
    return withoutQuery.slice(2);
  }
  return withoutQuery.replace(/^\/+/, "");
}

function resolveAssetsDirName(entryJsList) {
  for (const rel of entryJsList) {
    const dir = path.posix.dirname(rel.replaceAll("\\", "/"));
    if (dir && dir !== ".") return dir;
  }
  return "_studio";
}

function measureFile(filePath) {
  const buf = fs.readFileSync(filePath);
  const gzipBuf = zlib.gzipSync(buf, { level: 9 });
  return { raw: buf.length, gzip: gzipBuf.length };
}

function formatKb(bytes) {
  return `${(bytes / 1000).toFixed(2)} kB`;
}

function collectEntryAssets(indexHtml) {
  const jsSet = new Set();
  const cssSet = new Set();

  const scriptRe = /<script\b[^>]*\bsrc=["']([^"']+\.js(?:\?[^"']*)?)["'][^>]*>/gi;
  for (const match of indexHtml.matchAll(scriptRe)) {
    jsSet.add(normalizeAssetRel(match[1]));
  }
  const preloadRe = /<link\b[^>]*\brel=["']modulepreload["'][^>]*\bhref=["']([^"']+\.js(?:\?[^"']*)?)["'][^>]*>/gi;
  for (const match of indexHtml.matchAll(preloadRe)) {
    jsSet.add(normalizeAssetRel(match[1]));
  }
  const cssRe = /<link\b[^>]*\brel=["']stylesheet["'][^>]*\bhref=["']([^"']+\.css(?:\?[^"']*)?)["'][^>]*>/gi;
  for (const match of indexHtml.matchAll(cssRe)) {
    cssSet.add(normalizeAssetRel(match[1]));
  }

  return {
    js: [...jsSet].sort(),
    css: [...cssSet].sort(),
  };
}

// Strict guard: ANY utility class matching max-w-*, min-w-*, w-*, h-*, or size-*
// (excluding our custom .studio-max-w-taskbar CSS helper) must NOT reference var(--spacing-*).
const SHADOWING_UTILITY_RE =
  /([^{}]*(?:^|[\s,:>~+.])(?:[a-z0-9-]+\\:)*(?:max-w|min-w|w|h|size)-[a-z0-9_-]+(?=$|[\s,:>~+.{]))\{([^{}]*)\}/gi;
const SPACING_TOKEN_VAR_RE = /var\(--(?:spacing|padding|margin|gap|space|inset)-[^)]+\)/i;

export function scanDistCssForSpacingShadowing(cssContent, fileName = "dist.css") {
  const violations = [];
  const seen = new Set();

  for (const match of cssContent.matchAll(SHADOWING_UTILITY_RE)) {
    const selector = match[1].trim();
    if (selector.includes("studio-max-w-taskbar")) continue;
    const body = match[2];
    if (SPACING_TOKEN_VAR_RE.test(body)) {
      const snippet = match[0].trim();
      if (!seen.has(snippet)) {
        seen.add(snippet);
        violations.push(
          `[tailwind-width-shadowing] ${fileName}: max-w/min-w/w/h/size rule references named spacing token: ${snippet}`,
        );
      }
    }
  }

  return violations;
}

const ENTRY_FEATURE_MESSAGES_RE = /src\/features\/.*(?:messages|Messages)[^/]*\.tsx?$/i;
const ENTRY_EN_LOCALE_RE = /src\/i18n\/locales\/en-US\//i;

export function checkLazyChunkBudgets(lazyJsChunks, maxLazyJsGzip = DEFAULT_MAX_LAZY_JS_GZIP_BYTES) {
  const violations = [];
  for (const chunk of lazyJsChunks) {
    if (chunk.gzip > maxLazyJsGzip) {
      violations.push(
        `[lazy-chunk-budget] ${chunk.file}: ${formatKb(chunk.raw)} raw / ${formatKb(chunk.gzip)} gzip exceeds lazy chunk budget ${formatKb(maxLazyJsGzip)} gzip by ${chunk.gzip - maxLazyJsGzip} B`,
      );
    }
  }
  return violations;
}

export function scanEntrySourcemapSources(sources, entryFile = "entry.js") {
  const violations = [];
  for (const rawSource of sources) {
    const normalized = String(rawSource).replaceAll("\\", "/");
    if (ENTRY_FEATURE_MESSAGES_RE.test(normalized)) {
      violations.push(
        `[entry-feature-messages] ${entryFile}: entry bundle must not statically include feature messages: ${normalized}`,
      );
    }
    if (ENTRY_EN_LOCALE_RE.test(normalized)) {
      violations.push(
        `[entry-en-locale] ${entryFile}: entry bundle must not statically include en-US locale pack: ${normalized}`,
      );
    }
  }
  return violations;
}

export function scanDistForMapFiles(distDir) {
  const violations = [];
  if (!fs.existsSync(distDir)) return violations;
  const walk = (dir) => {
    for (const entry of fs.readdirSync(dir, { withFileTypes: true })) {
      const full = path.join(dir, entry.name);
      if (entry.isDirectory()) {
        walk(full);
      } else if (entry.name.toLowerCase().endsWith(".map")) {
        violations.push(
          `[dist-sourcemap-forbidden] ${path.relative(distDir, full)}: sourcemap files must not exist in deployable dist/`,
        );
      }
    }
  };
  walk(distDir);
  return violations.sort();
}

const MOCK_ARTIFACT_PATTERNS = [
  { label: "msw-module", re: /\bmockServiceWorker\b|\bsetupServer\b|\bsetupWorker\b|\bfrom\s+["']msw["']|\/node_modules\/msw\// },
  { label: "mock-session-cookie", re: /\bsv_studio_mock_session\b/ },
  { label: "mock-api-middleware", re: /\bcreateMockApiMiddleware\b|\bmock-api-middleware\b/ },
];

const MOCK_SOURCE_PATTERNS = [
  /(?:^|\/)src\/mocks\//i,
  /(?:^|\/)docs\/product\/studio\/mocks\//i,
  /(?:^|\/)scripts\/mock-api-middleware/i,
  /(?:^|\/)node_modules\/msw\//i,
];

export function scanDistForMockArtifacts(distDir) {
  const violations = [];
  if (!fs.existsSync(distDir)) return violations;
  const walk = (dir) => {
    for (const entry of fs.readdirSync(dir, { withFileTypes: true })) {
      const full = path.join(dir, entry.name);
      if (entry.isDirectory()) {
        walk(full);
      } else if (/\.(?:mjs|js|html|css)$/i.test(entry.name)) {
        const content = fs.readFileSync(full, "utf-8");
        const rel = path.relative(distDir, full);
        for (const rule of MOCK_ARTIFACT_PATTERNS) {
          if (rule.re.test(content)) {
            violations.push(
              `[dist-mock-forbidden] ${rel}: matched ${rule.label}; production dist must not contain mock/MSW artifacts`,
            );
          }
        }
      }
    }
  };
  walk(distDir);
  return violations.sort();
}

export function scanSourcemapForMockSources(sources, fileName = "chunk.js") {
  const violations = [];
  for (const rawSource of sources) {
    const normalized = String(rawSource).replaceAll("\\", "/");
    for (const pattern of MOCK_SOURCE_PATTERNS) {
      if (pattern.test(normalized)) {
        violations.push(
          `[mock-source-forbidden] ${fileName}: production bundle must not include mock/MSW source: ${normalized}`,
        );
        break;
      }
    }
  }
  return violations;
}

function buildTempSourcemaps(studioRoot) {
  const tmpDir = fs.mkdtempSync(path.join(os.tmpdir(), "studio-smap-"));
  const res = spawnSync(
    process.platform === "win32" ? "npx.cmd" : "npx",
    ["vite", "build", "--outDir", tmpDir],
    {
      cwd: studioRoot,
      env: { ...process.env, VITE_USE_MOCKS: "false", STUDIO_BUILD_SOURCEMAP: "hidden" },
      encoding: "utf-8",
      stdio: "pipe",
    },
  );
  if (res.status !== 0) {
    fs.rmSync(tmpDir, { recursive: true, force: true });
    throw new Error(
      `[bundle-budget] failed to generate temporary sourcemaps for entry audit: ${res.stderr || res.stdout}`,
    );
  }
  return tmpDir;
}

function main() {
  const opts = parseArgs(process.argv.slice(2));
  const indexPath = path.join(opts.distDir, "index.html");
  if (!fs.existsSync(indexPath)) {
    console.error(`[bundle-budget] FAIL: missing ${indexPath}`);
    process.exit(1);
  }

  const indexHtml = fs.readFileSync(indexPath, "utf-8");
  const entry = collectEntryAssets(indexHtml);
  const assetsDirName = resolveAssetsDirName(entry.js);
  const assetsDir = path.join(opts.distDir, assetsDirName);
  const allAssets = fs.existsSync(assetsDir)
    ? fs.readdirSync(assetsDir).filter((name) => name.endsWith(".js") || name.endsWith(".css")).sort()
    : [];

  let entryJsRaw = 0;
  let entryJsGzip = 0;
  const entryJsDetails = [];
  for (const rel of entry.js) {
    const full = path.join(opts.distDir, rel);
    if (!fs.existsSync(full)) {
      console.error(`[bundle-budget] FAIL: entry JS missing on disk: ${rel}`);
      process.exit(1);
    }
    const size = measureFile(full);
    entryJsRaw += size.raw;
    entryJsGzip += size.gzip;
    entryJsDetails.push({ file: rel, ...size });
  }

  let entryCssRaw = 0;
  let entryCssGzip = 0;
  const entryCssDetails = [];
  for (const rel of entry.css) {
    const full = path.join(opts.distDir, rel);
    if (!fs.existsSync(full)) {
      console.error(`[bundle-budget] FAIL: entry CSS missing on disk: ${rel}`);
      process.exit(1);
    }
    const size = measureFile(full);
    entryCssRaw += size.raw;
    entryCssGzip += size.gzip;
    entryCssDetails.push({ file: rel, ...size });
  }

  const cssShadowingViolations = [];
  for (const name of allAssets.filter((asset) => asset.endsWith(".css"))) {
    const cssText = fs.readFileSync(path.join(assetsDir, name), "utf-8");
    cssShadowingViolations.push(...scanDistCssForSpacingShadowing(cssText, `${assetsDirName}/${name}`));
  }

  const lazyJsChunks = allAssets
    .filter((name) => name.endsWith(".js") && !entry.js.includes(`${assetsDirName}/${name}`))
    .map((name) => ({ file: `${assetsDirName}/${name}`, ...measureFile(path.join(assetsDir, name)) }));

  const distMapViolations = scanDistForMapFiles(opts.distDir);
  const distMockViolations = scanDistForMockArtifacts(opts.distDir);
  const lazyChunkViolations = checkLazyChunkBudgets(lazyJsChunks, opts.maxLazyJsGzip);
  const entrySourceViolations = [];
  const defaultDistDir = path.resolve(import.meta.dirname, "..", "dist");
  let tempSmapDir = null;
  let smapDir = opts.sourcemapDir;

  try {
    if (!smapDir && !opts.skipSourcemapBuild) {
      if (path.resolve(opts.distDir) === defaultDistDir) {
        tempSmapDir = buildTempSourcemaps(path.resolve(import.meta.dirname, ".."));
        smapDir = tempSmapDir;
      } else {
        smapDir = opts.distDir;
      }
    }

    if (smapDir) {
      const smapIndexPath = path.join(smapDir, "index.html");
      const smapEntries = fs.existsSync(smapIndexPath)
        ? collectEntryAssets(fs.readFileSync(smapIndexPath, "utf-8")).js
        : entry.js;
      for (const rel of smapEntries) {
        const mapPath = path.join(smapDir, `${rel}.map`);
        if (!fs.existsSync(mapPath)) {
          entrySourceViolations.push(
            `[entry-sourcemap-missing] ${rel}: missing ${rel}.map in ${smapDir}`,
          );
          continue;
        }
        const map = JSON.parse(fs.readFileSync(mapPath, "utf-8"));
        const sources = Array.isArray(map.sources) ? map.sources : [];
        entrySourceViolations.push(...scanEntrySourcemapSources(sources, rel));
        entrySourceViolations.push(...scanSourcemapForMockSources(sources, rel));
      }
      // Also verify zero mock/MSW sources appear in any lazy chunk sourcemap.
      const smapAssetsDir = path.join(smapDir, assetsDirName);
      if (fs.existsSync(smapAssetsDir)) {
        for (const name of fs.readdirSync(smapAssetsDir).filter((f) => f.endsWith(".js.map")).sort()) {
          const map = JSON.parse(fs.readFileSync(path.join(smapAssetsDir, name), "utf-8"));
          const sources = Array.isArray(map.sources) ? map.sources : [];
          entrySourceViolations.push(
            ...scanSourcemapForMockSources(sources, `${assetsDirName}/${name.slice(0, -4)}`),
          );
        }
      }
    }
  } finally {
    if (tempSmapDir) {
      fs.rmSync(tempSmapDir, { recursive: true, force: true });
    }
  }

  const violations = [
    ...distMapViolations,
    ...distMockViolations,
    ...cssShadowingViolations,
    ...lazyChunkViolations,
    ...entrySourceViolations,
  ];
  if (entryJsDetails.length === 0) {
    violations.push("No entry JS asset found in index.html");
  }
  if (entryJsRaw > opts.maxEntryJsRaw) {
    violations.push(
      `Entry JS raw ${entryJsRaw} B (${formatKb(entryJsRaw)}) exceeds budget ${opts.maxEntryJsRaw} B (${formatKb(opts.maxEntryJsRaw)}) by ${entryJsRaw - opts.maxEntryJsRaw} B`,
    );
  }
  if (entryJsGzip > opts.maxEntryJsGzip) {
    violations.push(
      `Entry JS gzip ${entryJsGzip} B (${formatKb(entryJsGzip)}) exceeds budget ${opts.maxEntryJsGzip} B (${formatKb(opts.maxEntryJsGzip)}) by ${entryJsGzip - opts.maxEntryJsGzip} B`,
    );
  }
  if (entryCssRaw > opts.maxEntryCssRaw) {
    violations.push(
      `Entry CSS raw ${entryCssRaw} B (${formatKb(entryCssRaw)}) exceeds budget ${opts.maxEntryCssRaw} B (${formatKb(opts.maxEntryCssRaw)}) by ${entryCssRaw - opts.maxEntryCssRaw} B`,
    );
  }
  if (entryCssGzip > opts.maxEntryCssGzip) {
    violations.push(
      `Entry CSS gzip ${entryCssGzip} B (${formatKb(entryCssGzip)}) exceeds budget ${opts.maxEntryCssGzip} B (${formatKb(opts.maxEntryCssGzip)}) by ${entryCssGzip - opts.maxEntryCssGzip} B`,
    );
  }

  const report = {
    ok: violations.length === 0,
    entryJs: { raw: entryJsRaw, gzip: entryJsGzip, budgetRaw: opts.maxEntryJsRaw, budgetGzip: opts.maxEntryJsGzip, files: entryJsDetails },
    entryCss: { raw: entryCssRaw, gzip: entryCssGzip, budgetRaw: opts.maxEntryCssRaw, budgetGzip: opts.maxEntryCssGzip, files: entryCssDetails },
    lazyJsChunkCount: lazyJsChunks.length,
    maxLazyJsGzip: opts.maxLazyJsGzip,
    lazyJsChunks,
    violations,
  };

  if (opts.json) {
    process.stdout.write(`${JSON.stringify(report, null, 2)}\n`);
  } else {
    console.log(
      `[bundle-budget] entry JS: ${formatKb(entryJsRaw)} raw / ${formatKb(entryJsGzip)} gzip ` +
        `(budget: ${formatKb(opts.maxEntryJsRaw)} raw / ${formatKb(opts.maxEntryJsGzip)} gzip, files=${entryJsDetails.length})`,
    );
    console.log(
      `[bundle-budget] entry CSS: ${formatKb(entryCssRaw)} raw / ${formatKb(entryCssGzip)} gzip ` +
        `(budget: ${formatKb(opts.maxEntryCssRaw)} raw / ${formatKb(opts.maxEntryCssGzip)} gzip, files=${entryCssDetails.length})`,
    );
    console.log(`[bundle-budget] lazy JS chunks: ${lazyJsChunks.length} (budget: <= ${formatKb(opts.maxLazyJsGzip)} gzip each)`);
    for (const chunk of lazyJsChunks) {
      console.log(`  - ${chunk.file}: ${formatKb(chunk.raw)} raw / ${formatKb(chunk.gzip)} gzip`);
    }
    if (violations.length > 0) {
      for (const msg of violations) {
        console.error(`[bundle-budget] FAIL: ${msg}`);
      }
    } else {
      console.log("[bundle-budget] PASS");
    }
  }

  process.exit(violations.length === 0 ? 0 : 1);
}

const isEntrypoint = process.argv[1] && path.resolve(process.argv[1]) === fileURLToPath(import.meta.url);
if (isEntrypoint) {
  main();
}
