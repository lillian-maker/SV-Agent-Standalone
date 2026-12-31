#!/usr/bin/env node
/**
 * Dual-viewport (1440x900 & 1024x768) offline Playwright + axe-core audit for F6 prototype.
 * Writes f6-axe-audit-raw.json, f6-audit-summary.md, and screenshots under screenshots/f6-<vp>/.
 */
import fs from "node:fs";
import http from "node:http";
import path from "node:path";
import { createRequire } from "node:module";
import { fileURLToPath, pathToFileURL } from "node:url";

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const protoDir = path.resolve(__dirname, "..");
const repoRoot = path.resolve(protoDir, "../../../../..");
const indexUrl = pathToFileURL(path.join(protoDir, "f6-avatar-multilingual.html")).href;

const req = createRequire(import.meta.url);
const candidateModules = [
  process.env.STUDIO_NODE_MODULES,
  path.join(repoRoot, "apps/studio/node_modules"),
  "/app/node_modules"
].filter(Boolean);

let playwright;
let axeSource;
for (const modDir of candidateModules) {
  try {
    playwright = req(path.join(modDir, "playwright"));
    axeSource = fs.readFileSync(path.join(modDir, "axe-core/axe.min.js"), "utf8");
    break;
  } catch {
    // try next
  }
}
if (!playwright || !axeSource) {
  console.error("Could not locate playwright / axe-core in:", candidateModules);
  process.exit(1);
}

const viewports = [
  { name: "1440x900", width: 1440, height: 900 },
  { name: "1024x768", width: 1024, height: 768 }
];

const scenarios = [
  { id: "01-talent-normal", module: "talent", scene: "normal", lang: "zh-CN" },
  { id: "02-talent-empty", module: "talent", scene: "empty", lang: "zh-CN" },
  { id: "03-talent-license-error", module: "talent", scene: "license_error", lang: "zh-CN" },
  { id: "04-translations-mixed", module: "translations", scene: "normal", lang: "zh-CN" },
  { id: "05-translations-prohibited", module: "translations", scene: "prohibited", lang: "zh-CN" },
  { id: "06-locales-normal", module: "locales", scene: "normal", lang: "zh-CN" },
  { id: "07-locales-unconfirmed", module: "locales", scene: "unconfirmed", lang: "zh-CN" },
  { id: "08-disclosure-cn", module: "disclosure", scene: "normal", lang: "zh-CN" },
  { id: "09-disclosure-optout-dialog", module: "disclosure", scene: "non_cn", lang: "zh-CN", openOptOut: true },
  { id: "10-talent-en", module: "talent", scene: "normal", lang: "en-US" },
  { id: "11-translations-en", module: "translations", scene: "normal", lang: "en-US" },
  { id: "12-locales-en", module: "locales", scene: "normal", lang: "en-US" }
];

const results = [];
const blockedRequests = [];
const consoleErrors = [];
const pageErrors = [];

const mimeTypes = {
  ".html": "text/html; charset=utf-8",
  ".css": "text/css; charset=utf-8",
  ".js": "application/javascript; charset=utf-8",
  ".json": "application/json; charset=utf-8"
};
const staticServer = http.createServer((reqObj, res) => {
  const reqPath = (reqObj.url || "/").split("?")[0];
  const filePath = path.join(protoDir, reqPath === "/" ? "f6-avatar-multilingual.html" : reqPath);
  if (!filePath.startsWith(protoDir) || !fs.existsSync(filePath)) {
    res.writeHead(404);
    res.end("Not found");
    return;
  }
  const ext = path.extname(filePath);
  res.writeHead(200, { "Content-Type": mimeTypes[ext] || "application/octet-stream" });
  fs.createReadStream(filePath).pipe(res);
});
await new Promise((resolve) => staticServer.listen(0, "127.0.0.1", resolve));
const { port } = staticServer.address();
const localHttpUrl = `http://127.0.0.1:${port}/f6-avatar-multilingual.html`;

const browser = await playwright.chromium.launch({ headless: true });
try {
  // Offline file:// check
  const fileCtx = await browser.newContext({ viewport: { width: 1440, height: 900 } });
  const filePage = await fileCtx.newPage();
  await filePage.route("**/*", (route) => {
    const url = route.request().url();
    if (url.startsWith("http://") || url.startsWith("https://")) {
      blockedRequests.push(`[file://] ${url}`);
      return route.abort();
    }
    return route.continue();
  });
  filePage.on("console", (msg) => {
    if (msg.type() === "error") consoleErrors.push(`[file://] ${msg.text()}`);
  });
  filePage.on("pageerror", (err) => pageErrors.push(`[file://] ${err.message}`));
  await filePage.goto(indexUrl, { waitUntil: "domcontentloaded" });
  await filePage.waitForSelector("#main-content h1");
  await fileCtx.close();

  // Dual-viewport audit
  for (const vp of viewports) {
    const shotDir = path.join(protoDir, "screenshots", `f6-${vp.name}`);
    fs.mkdirSync(shotDir, { recursive: true });
    const ctx = await browser.newContext({ viewport: { width: vp.width, height: vp.height } });
    const page = await ctx.newPage();
    await page.route("**/*", (route) => {
      const url = route.request().url();
      if ((url.startsWith("http://") || url.startsWith("https://")) && !url.startsWith(`http://127.0.0.1:${port}/`)) {
        blockedRequests.push(url);
        return route.abort();
      }
      return route.continue();
    });
    page.on("console", (msg) => {
      if (msg.type() === "error") consoleErrors.push(`[${vp.name}] ${msg.text()}`);
    });
    page.on("pageerror", (err) => pageErrors.push(`[${vp.name}] ${err.message}`));

    await page.goto(localHttpUrl, { waitUntil: "domcontentloaded" });
    await page.addScriptTag({ content: axeSource });
    for (const sc of scenarios) {
      await page.evaluate(({ module, scene, lang, openOptOut }) => {
        window.__F6_PROTO__.state.module = module;
        window.__F6_PROTO__.state.scene = scene;
        window.__F6_PROTO__.state.locale = lang;
        window.__F6_PROTO__.state.optedOut = scene === "opted_out";
        window.__F6_PROTO__.state.optOutDialogOpen = Boolean(openOptOut);
        window.__F6_PROTO__.state.openDropdown = null;
        window.__F6_PROTO__.render();
      }, sc);
      await page.waitForSelector("#main-content h1");
      const check = await page.evaluate(async () => {
        const r = await window.axe.run(document, {
          runOnly: ["wcag2a", "wcag2aa", "wcag21a", "wcag21aa", "wcag22aa"]
        });
        return {
          violations: r.violations,
          overflow: Math.max(0, document.documentElement.scrollWidth - window.innerWidth),
          nativeCheckbox: document.querySelectorAll('input[type="checkbox"], input[type="radio"]').length,
          nativeSelect: document.querySelectorAll("select").length
        };
      });
      await page.screenshot({ path: path.join(shotDir, `${sc.id}.png`), fullPage: true });
      results.push({ viewport: vp.name, scenario: sc.id, ...check });
    }
    await ctx.close();
  }
} finally {
  await browser.close();
  await new Promise((resolve) => staticServer.close(resolve));
}

const rawOut = {
  audited_at: new Date().toISOString(),
  target: "docs/product/studio/design/prototype/f6-avatar-multilingual.html",
  viewports: viewports.map((v) => v.name),
  blocked_external_requests: blockedRequests,
  console_errors: consoleErrors,
  page_errors: pageErrors,
  total_runs: results.length,
  summary: {
    overflow_failures: results.filter((r) => r.overflow > 0).length,
    wcag_aa_violation_runs: results.filter((r) => r.violations.length > 0).length,
    total_wcag_aa_violations: results.reduce((acc, r) => acc + r.violations.length, 0),
    native_checkbox_total: results.reduce((acc, r) => acc + r.nativeCheckbox, 0),
    native_select_total: results.reduce((acc, r) => acc + r.nativeSelect, 0),
    blocked_external_count: blockedRequests.length,
    console_error_count: consoleErrors.length,
    page_error_count: pageErrors.length
  },
  results
};

fs.writeFileSync(path.join(__dirname, "f6-axe-audit-raw.json"), JSON.stringify(rawOut, null, 2) + "\n", "utf8");

const mdLines = [
  "# F6 离线原型双视口红线审计报告",
  "",
  "- 审计对象：`docs/product/studio/design/prototype/f6-avatar-multilingual.html`（`file://` 断网直开，拦截全部外部请求）",
  `- 视口：\`1440×900\` 与 \`1024×768\`（共 ${rawOut.total_runs} 组场景，含中英文）`,
  "- 原始输出：[f6-axe-audit-raw.json](f6-axe-audit-raw.json) · 令牌扫描：[f6-token-scan-report.txt](f6-token-scan-report.txt)",
  "",
  "## 红线汇总",
  "",
  "| 指标 | 结果 | 门槛 |",
  "| --- | ---: | --- |",
  `| 横向溢出（\`overflow\`） | \`${rawOut.summary.overflow_failures}\` | \`0\` |`,
  `| WCAG 2.2 AA 违规总数（\`axe-core\`） | \`${rawOut.summary.total_wcag_aa_violations}\` | \`0\` |`,
  `| 原生 \`checkbox\` / \`radio\` | \`${rawOut.summary.native_checkbox_total}\` | \`0\` |`,
  `| 原生 \`<select>\` | \`${rawOut.summary.native_select_total}\` | \`0\` |`,
  `| 外部网络请求尝试 | \`${rawOut.summary.blocked_external_count}\` | \`0\` |`,
  `| 控制台错误 | \`${rawOut.summary.console_error_count}\` | \`0\` |`,
  `| 页面异常 | \`${rawOut.summary.page_error_count}\` | \`0\` |`,
  "",
  "## 逐场景明细",
  "",
  "| 视口 | 场景 | overflow (px) | axe 违规 | checkbox | select |",
  "| --- | --- | ---: | ---: | ---: | ---: |",
  ...results.map((r) => `| \`${r.viewport}\` | \`${r.scenario}\` | ${r.overflow} | ${r.violations.length} | ${r.nativeCheckbox} | ${r.nativeSelect} |`)
];
fs.writeFileSync(path.join(__dirname, "f6-audit-summary.md"), mdLines.join("\n") + "\n", "utf8");

console.log(JSON.stringify(rawOut.summary, null, 2));
if (
  rawOut.summary.overflow_failures > 0 ||
  rawOut.summary.total_wcag_aa_violations > 0 ||
  rawOut.summary.native_checkbox_total > 0 ||
  rawOut.summary.native_select_total > 0 ||
  rawOut.summary.blocked_external_count > 0 ||
  rawOut.summary.console_error_count > 0 ||
  rawOut.summary.page_error_count > 0
) {
  console.error("AUDIT FAILED — inspect f6-axe-audit-raw.json");
  for (const r of results) {
    if (r.overflow > 0 || r.violations.length > 0) {
      console.error(`  ${r.viewport} ${r.scenario}: overflow=${r.overflow}, violations=${r.violations.map((v) => `${v.id}(${v.nodes.length})`).join(", ")}`);
    }
  }
  process.exit(1);
}
console.log("F6 AUDIT PASSED: 0 overflows, 0 WCAG AA violations, 0 native controls, 0 external requests, 0 errors.");
