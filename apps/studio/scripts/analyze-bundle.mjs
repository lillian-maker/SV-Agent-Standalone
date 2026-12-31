#!/usr/bin/env node
/**
 * Entry JS & lazy-chunk sourcemap analyzer for apps/studio.
 * Zero external dependencies (Node built-ins only).
 *
 * Usage:
 *   npx vite build --sourcemap --outDir /tmp/dist-smap
 *   node scripts/analyze-bundle.mjs --dist /tmp/dist-smap --top 15
 *   node scripts/analyze-bundle.mjs --dist /tmp/dist-smap --top 15 --json
 */
import fs from "node:fs";
import path from "node:path";
import zlib from "node:zlib";

const BASE64_CHARS = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/";
const BASE64_LOOKUP = new Uint8Array(128);
for (let i = 0; i < BASE64_CHARS.length; i += 1) {
  BASE64_LOOKUP[BASE64_CHARS.charCodeAt(i)] = i;
}

function parseArgs(argv) {
  const opts = {
    distDir: path.resolve(import.meta.dirname, "..", "dist"),
    top: 15,
    json: false,
  };
  for (let i = 0; i < argv.length; i += 1) {
    const flag = argv[i];
    const next = argv[i + 1];
    if (flag === "--dist" && next) {
      opts.distDir = path.resolve(next);
      i += 1;
    } else if (flag === "--top" && next) {
      opts.top = Number(next) || 15;
      i += 1;
    } else if (flag === "--json") {
      opts.json = true;
    }
  }
  return opts;
}

function decodeVLQ(segment) {
  const values = [];
  let index = 0;
  let shift = 0;
  let value = 0;
  while (index < segment.length) {
    let digit = BASE64_LOOKUP[segment.charCodeAt(index)];
    index += 1;
    const continuation = digit & 32;
    digit &= 31;
    value += digit << shift;
    if (continuation !== 0) {
      shift += 5;
    } else {
      const negative = (value & 1) === 1;
      value >>= 1;
      values.push(negative ? -value : value);
      value = 0;
      shift = 0;
    }
  }
  return values;
}

function normalizeAssetRel(rawHref) {
  const withoutQuery = rawHref.split("?")[0].split("#")[0];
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

function collectEntryAssets(indexHtml) {
  const jsSet = new Set();
  const cssSet = new Set();
  for (const match of indexHtml.matchAll(/<script\b[^>]*\bsrc=["']([^"']+\.js(?:\?[^"']*)?)["'][^>]*>/gi)) {
    jsSet.add(normalizeAssetRel(match[1]));
  }
  for (const match of indexHtml.matchAll(/<link\b[^>]*\brel=["']modulepreload["'][^>]*\bhref=["']([^"']+\.js(?:\?[^"']*)?)["'][^>]*>/gi)) {
    jsSet.add(normalizeAssetRel(match[1]));
  }
  for (const match of indexHtml.matchAll(/<link\b[^>]*\brel=["']stylesheet["'][^>]*\bhref=["']([^"']+\.css(?:\?[^"']*)?)["'][^>]*>/gi)) {
    cssSet.add(normalizeAssetRel(match[1]));
  }
  return { js: [...jsSet].sort(), css: [...cssSet].sort() };
}

function normalizeSourcePath(rawSource) {
  const cleaned = rawSource.replaceAll("\\", "/").replace(/^(?:\.\.\/)+/, "");
  const studioIdx = cleaned.indexOf("apps/studio/");
  if (studioIdx !== -1) {
    return cleaned.slice(studioIdx + "apps/studio/".length);
  }
  return cleaned;
}

function classifySource(src) {
  if (src.includes("node_modules/")) {
    return "第三方库";
  }
  if (src.startsWith("src/i18n/")) {
    return "i18n 语言包";
  }
  if (/^src\/features\/.*(?:messages|Messages|i18n)/.test(src)) {
    return "各功能的 messages";
  }
  if (src.startsWith("src/components/") || src.startsWith("src/lib/utils") || src.startsWith("src/lib/formatters")) {
    return "共用 UI 组件";
  }
  return "其他";
}

function formatKb(bytes) {
  return `${(bytes / 1000).toFixed(2)} kB`;
}

function attributeEntryFile(fullJsPath) {
  const jsBuf = fs.readFileSync(fullJsPath);
  const jsText = jsBuf.toString("utf8");
  const entryRaw = jsBuf.length;
  const entryGzip = zlib.gzipSync(jsBuf, { level: 9 }).length;
  const mapPath = `${fullJsPath}.map`;
  const mapDepsMatch = jsText.match(/m\.f\|\|\(m\.f=\[[^\]]*\]\)/);
  const mapDepsBytes = mapDepsMatch ? Buffer.byteLength(mapDepsMatch[0], "utf8") : 0;

  if (!fs.existsSync(mapPath)) {
    throw new Error(`Missing sourcemap: ${mapPath}. Run vite build with --sourcemap.`);
  }

  const map = JSON.parse(fs.readFileSync(mapPath, "utf8"));
  const lines = jsText.split("\n");
  const mappingLines = map.mappings.split(";");
  const snippets = new Map();
  let sourceIdx = 0;

  for (let lineIdx = 0; lineIdx < lines.length; lineIdx += 1) {
    const line = lines[lineIdx];
    const mapLine = mappingLines[lineIdx] || "";
    if (!mapLine) continue;

    const segments = mapLine.split(",");
    let genCol = 0;
    const events = [];
    for (const seg of segments) {
      if (!seg) continue;
      const fields = decodeVLQ(seg);
      genCol += fields[0];
      if (fields.length >= 4) {
        sourceIdx += fields[1];
        const rawSrc = map.sources[sourceIdx] ?? "<unknown>";
        events.push({ col: genCol, src: normalizeSourcePath(rawSrc) });
      } else {
        events.push({ col: genCol, src: "<unmapped>" });
      }
    }
    events.sort((a, b) => a.col - b.col);

    for (let i = 0; i < events.length; i += 1) {
      const start = Math.max(0, events[i].col);
      const end = i + 1 < events.length ? Math.min(line.length, events[i + 1].col) : line.length;
      if (end <= start) continue;
      const key = events[i].src;
      const part = line.slice(start, end);
      const list = snippets.get(key);
      if (list) list.push(part);
      else snippets.set(key, [part]);
    }
  }

  const modules = [];
  for (const [src, parts] of snippets.entries()) {
    const text = parts.join("");
    const buf = Buffer.from(text, "utf8");
    const raw = buf.length;
    const gzipStandalone = zlib.gzipSync(buf, { level: 9 }).length;
    modules.push({
      source: src,
      category: classifySource(src),
      raw,
      gzipStandalone,
    });
  }

  const attributedTotal = modules.reduce((sum, mod) => sum + mod.raw, 0) || 1;
  for (const mod of modules) {
    mod.gzipProportional = Math.round((entryGzip * mod.raw) / attributedTotal);
    mod.sharePct = Number(((mod.raw / entryRaw) * 100).toFixed(2));
  }
  modules.sort((a, b) => b.raw - a.raw);

  return { entryRaw, entryGzip, attributedTotal, mapDepsBytes, modules };
}

function summarizeByCategory(modules) {
  const map = new Map();
  for (const mod of modules) {
    const prev = map.get(mod.category) ?? { category: mod.category, count: 0, raw: 0, gzipProportional: 0 };
    prev.count += 1;
    prev.raw += mod.raw;
    prev.gzipProportional += mod.gzipProportional;
    map.set(mod.category, prev);
  }
  return [...map.values()].sort((a, b) => b.raw - a.raw);
}

function detectDuplicatePackages(modules) {
  const byPkg = new Map();
  for (const mod of modules) {
    const match = mod.source.match(/node_modules\/((?:@[^/]+\/)?[^/]+)/);
    if (!match) continue;
    const pkg = match[1];
    const set = byPkg.get(pkg) ?? new Set();
    const versionHint = mod.source.split(`node_modules/${pkg}/`)[1]?.split("/").slice(0, 2).join("/") ?? "";
    set.add(versionHint);
    byPkg.set(pkg, set);
  }
  const summary = [];
  for (const [pkg, paths] of byPkg.entries()) {
    const pkgRaw = modules
      .filter((m) => m.source.includes(`node_modules/${pkg}/`))
      .reduce((acc, m) => acc + m.raw, 0);
    const pkgGzip = modules
      .filter((m) => m.source.includes(`node_modules/${pkg}/`))
      .reduce((acc, m) => acc + m.gzipProportional, 0);
    summary.push({ pkg, raw: pkgRaw, gzipProportional: pkgGzip, subpaths: [...paths].sort() });
  }
  return summary.sort((a, b) => b.raw - a.raw);
}

function collectLazyChunks(distDir, entryJsList) {
  const assetsDirName = resolveAssetsDirName(entryJsList);
  const assetsDir = path.join(distDir, assetsDirName);
  if (!fs.existsSync(assetsDir)) return [];
  const entrySet = new Set(entryJsList);
  return fs
    .readdirSync(assetsDir)
    .filter((name) => name.endsWith(".js") && !entrySet.has(`${assetsDirName}/${name}`))
    .map((name) => {
      const buf = fs.readFileSync(path.join(assetsDir, name));
      return {
        file: `${assetsDirName}/${name}`,
        raw: buf.length,
        gzip: zlib.gzipSync(buf, { level: 9 }).length,
      };
    })
    .sort((a, b) => b.gzip - a.gzip);
}

function main() {
  const opts = parseArgs(process.argv.slice(2));
  const indexPath = path.join(opts.distDir, "index.html");
  if (!fs.existsSync(indexPath)) {
    console.error(`[analyze-bundle] FAIL: missing ${indexPath}`);
    process.exit(1);
  }

  const entry = collectEntryAssets(fs.readFileSync(indexPath, "utf8"));
  const allModules = [];
  let totalRaw = 0;
  let totalGzip = 0;
  let totalMapDeps = 0;
  const entryFiles = [];

  for (const rel of entry.js) {
    const attr = attributeEntryFile(path.join(opts.distDir, rel));
    totalRaw += attr.entryRaw;
    totalGzip += attr.entryGzip;
    totalMapDeps += attr.mapDepsBytes;
    entryFiles.push({ file: rel, raw: attr.entryRaw, gzip: attr.entryGzip, mapDepsBytes: attr.mapDepsBytes });
    for (const mod of attr.modules) {
      allModules.push(mod);
    }
  }
  allModules.sort((a, b) => b.raw - a.raw);

  const cssFiles = entry.css.map((rel) => {
    const buf = fs.readFileSync(path.join(opts.distDir, rel));
    return { file: rel, raw: buf.length, gzip: zlib.gzipSync(buf, { level: 9 }).length };
  });
  const categories = summarizeByCategory(allModules);
  const packages = detectDuplicatePackages(allModules);
  const lazyChunks = collectLazyChunks(opts.distDir, entry.js);
  const featureMessagesInEntry = allModules.filter((m) => m.category === "各功能的 messages");

  const report = {
    distDir: opts.distDir,
    entryJs: { raw: totalRaw, gzip: totalGzip, mapDepsBytes: totalMapDeps, files: entryFiles },
    entryCss: {
      raw: cssFiles.reduce((s, f) => s + f.raw, 0),
      gzip: cssFiles.reduce((s, f) => s + f.gzip, 0),
      files: cssFiles,
    },
    categories,
    topModules: allModules.slice(0, opts.top),
    featureMessagesInEntry,
    packages,
    lazyChunkCount: lazyChunks.length,
    topLazyChunks: lazyChunks.slice(0, 15),
  };

  if (opts.json) {
    process.stdout.write(`${JSON.stringify(report, null, 2)}\n`);
    return;
  }

  console.log(`=== Bundle Analysis: ${opts.distDir} ===`);
  console.log(
    `Entry JS: ${formatKb(totalRaw)} raw / ${formatKb(totalGzip)} gzip (files=${entryFiles.length}, __vite__mapDeps=${totalMapDeps} B)`,
  );
  console.log(
    `Entry CSS: ${formatKb(report.entryCss.raw)} raw / ${formatKb(report.entryCss.gzip)} gzip`,
  );
  console.log(`Lazy JS chunks: ${lazyChunks.length}`);

  console.log("\n--- By Category ---");
  for (const cat of categories) {
    console.log(
      `  ${cat.category.padEnd(16)} count=${String(cat.count).padStart(3)}  raw=${formatKb(cat.raw).padStart(9)}  gzip~=${formatKb(cat.gzipProportional).padStart(8)}`,
    );
  }

  console.log(`\n--- Top ${opts.top} Entry Modules ---`);
  report.topModules.forEach((mod, idx) => {
    console.log(
      `  ${String(idx + 1).padStart(2)}. [${mod.category}] ${formatKb(mod.raw).padStart(9)} raw | ${formatKb(mod.gzipProportional).padStart(8)} gzip~ (${formatKb(mod.gzipStandalone)} solo) | ${mod.sharePct.toFixed(2).padStart(5)}% | ${mod.source}`,
    );
  });

  console.log("\n--- Feature Messages Statically in Entry ---");
  if (featureMessagesInEntry.length === 0) {
    console.log("  (none)");
  } else {
    for (const mod of featureMessagesInEntry) {
      console.log(`  - ${mod.source}: ${formatKb(mod.raw)} raw / ${formatKb(mod.gzipProportional)} gzip~`);
    }
  }

  console.log("\n--- Packages in Entry ---");
  for (const pkg of packages) {
    console.log(`  - ${pkg.pkg}: ${formatKb(pkg.raw)} raw / ${formatKb(pkg.gzipProportional)} gzip~ | subpaths=${pkg.subpaths.join(", ")}`);
  }

  console.log("\n--- Top 15 Lazy JS Chunks (by gzip) ---");
  for (const chunk of report.topLazyChunks) {
    const flag = chunk.gzip > 40_000 ? " [>40kB!]" : chunk.gzip > 30_000 ? " [>30kB]" : "";
    console.log(`  - ${chunk.file}: ${formatKb(chunk.raw).padStart(8)} raw / ${formatKb(chunk.gzip).padStart(8)} gzip${flag}`);
  }
}

main();
