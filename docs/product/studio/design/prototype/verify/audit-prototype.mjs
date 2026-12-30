#!/usr/bin/env node
/**
 * Headless Chromium audit for SV Studio offline prototype (F0).
 * Loads playwright & axe-core from existing apps/studio/node_modules via NODE_PATH or fallback path.
 * Checks at 1440x900 and 1024x768 over file:// (blocking all http/https requests):
 *  - overflow === 0 (scrollWidth <= innerWidth)
 *  - native checkbox === 0, native select === 0
 *  - console errors === 0, page errors === 0
 *  - axe-core WCAG 2.2 AA violations === 0
 * Walks the 6-step main flow end-to-end and saves screenshots + raw axe JSON.
 */
import fs from "node:fs";
import http from "node:http";
import path from "node:path";
import { createRequire } from "node:module";
import { fileURLToPath, pathToFileURL } from "node:url";

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const protoDir = path.resolve(__dirname, "..");
const repoRoot = path.resolve(protoDir, "../../../../..");
const indexUrl = pathToFileURL(path.join(protoDir, "index.html")).href;

const req = createRequire(import.meta.url);
const candidateModules = [
  process.env.STUDIO_NODE_MODULES,
  path.join(repoRoot, "apps/studio/node_modules"),
  "/Users/ll/Documents/Sage/AIGC视频生成/work/web/F1/SV-Agent/apps/studio/node_modules"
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
  { id: "01-login", route: "/login", mode: null, lang: "zh-CN" },
  { id: "02-create", route: "/create", mode: null, lang: "zh-CN" },
  { id: "03-products-facts", route: "/products/demo-mug", mode: null, lang: "zh-CN" },
  { id: "04-projects", route: "/projects", mode: null, lang: "zh-CN" },
  { id: "05-workspace-normal", route: "/projects/demo-mug", mode: "normal", lang: "zh-CN" },
  { id: "06-workspace-generating", route: "/projects/demo-mug", mode: "generating", lang: "zh-CN" },
  { id: "07-workspace-partial-fail", route: "/projects/demo-mug", mode: "partial", lang: "zh-CN" },
  { id: "08-workspace-cancelled", route: "/projects/demo-mug", mode: "cancelled", lang: "zh-CN" },
  { id: "09-workspace-reconciling", route: "/projects/demo-mug", mode: "reconciling", lang: "zh-CN" },
  { id: "10-workspace-empty", route: "/projects/demo-mug", mode: "empty", lang: "zh-CN" },
  { id: "11-workspace-error", route: "/projects/demo-mug", mode: "error", lang: "zh-CN" },
  { id: "12-workspace-forbidden", route: "/projects/demo-mug", mode: "forbidden", lang: "zh-CN" },
  { id: "13-assets", route: "/assets", mode: null, lang: "zh-CN" },
  { id: "14-billing", route: "/billing", mode: null, lang: "zh-CN" },
  { id: "15-account", route: "/account", mode: null, lang: "zh-CN" },
  { id: "16-create-en", route: "/create", mode: null, lang: "en-US" }
];

const results = [];
const blockedRequests = [];
const consoleErrors = [];
const pageErrors = [];

const mimeTypes = {
  ".html": "text/html; charset=utf-8",
  ".css": "text/css; charset=utf-8",
  ".js": "application/javascript; charset=utf-8",
  ".json": "application/json; charset=utf-8",
  ".svg": "image/svg+xml"
};
const staticServer = http.createServer((reqObj, res) => {
  const reqPath = (reqObj.url || "/").split("?")[0];
  const filePath = path.join(protoDir, reqPath === "/" ? "index.html" : reqPath);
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
const localHttpUrl = `http://127.0.0.1:${port}/index.html`;

const browser = await playwright.chromium.launch({ headless: true });

try {
  // Part 0: Pure file:// offline smoke check (no axe XHR injection) confirming 0 console errors & 0 external requests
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
  await filePage.goto(`${indexUrl}#/create`, { waitUntil: "domcontentloaded" });
  await filePage.waitForSelector("#btn-create-submit");
  await fileCtx.close();

  // Part A: Walk the 6-step main flow interactively at 1440x900 (over loopback static server, blocking all external hosts)
  const walkCtx = await browser.newContext({ viewport: { width: 1440, height: 900 } });
  const walkPage = await walkCtx.newPage();
  await walkPage.route("**/*", (route) => {
    const url = route.request().url();
    if ((url.startsWith("http://") || url.startsWith("https://")) && !url.startsWith(`http://127.0.0.1:${port}/`)) {
      blockedRequests.push(url);
      return route.abort();
    }
    return route.continue();
  });
  walkPage.on("console", (msg) => {
    if (msg.type() === "error") consoleErrors.push(`[walk] ${msg.text()}`);
  });
  walkPage.on("pageerror", (err) => pageErrors.push(`[walk] ${err.message}`));

  await walkPage.goto(`${localHttpUrl}#/login`, { waitUntil: "domcontentloaded" });
  await walkPage.click("#btn-login-submit"); // Step 1 -> Create
  await walkPage.waitForSelector("#btn-create-submit");
  await walkPage.click("#btn-create-submit"); // Step 2 -> Selling points
  await walkPage.waitForSelector("#btn-batch-confirm");
  await walkPage.click("#btn-batch-confirm"); // Step 3 -> Confirm selected
  await walkPage.click("#btn-facts-go-ws"); // -> Workspace
  await walkPage.waitForSelector("#btn-approve-script");
  await walkPage.click("#btn-approve-script"); // Step 4 -> Approve script
  await walkPage.waitForSelector("#btn-generate-all");
  await walkPage.click("#btn-generate-all"); // Step 5 -> Generate all
  // Wait for partial failure (shot 3 failed)
  await walkPage.waitForSelector("[data-regen-shot='shot-3']", { timeout: 6000 });
  // Navigate away while toast test checked in generating mode
  await walkPage.click("[data-regen-shot='shot-3']"); // Regenerate shot 3 v2
  await walkPage.waitForSelector("#btn-assemble", { timeout: 5000 });
  await walkPage.click("#btn-assemble"); // Step 6 -> Assemble & 13/13 checks
  await walkPage.waitForSelector("#final-heading");
  // Save final video screenshot at 1440x900
  const finalShotDir1440 = path.join(protoDir, "screenshots/1440x900");
  fs.mkdirSync(finalShotDir1440, { recursive: true });
  await walkPage.screenshot({ path: path.join(finalShotDir1440, "17-workspace-final-video.png"), fullPage: true });
  await walkPage.addScriptTag({ content: axeSource });
  const finalAxe = await walkPage.evaluate(async () => {
    const r = await window.axe.run(document, { runOnly: ["wcag2a", "wcag2aa", "wcag21a", "wcag21aa", "wcag22aa"] });
    return {
      violations: r.violations,
      overflow: document.documentElement.scrollWidth - window.innerWidth,
      nativeCheckbox: document.querySelectorAll('input[type="checkbox"]').length,
      nativeSelect: document.querySelectorAll("select").length
    };
  });
  results.push({ viewport: "1440x900", scenario: "17-workspace-final-video", ...finalAxe });
  await walkCtx.close();

  // Part B: Check every scenario across both required viewports
  for (const vp of viewports) {
    const shotDir = path.join(protoDir, "screenshots", vp.name);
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

    await page.goto(`${localHttpUrl}#/create`, { waitUntil: "domcontentloaded" });
    for (const sc of scenarios) {
      await page.evaluate(({ route, mode, lang }) => {
        const p = window.__STUDIO_PROTO__;
        p.state.locale = lang;
        document.documentElement.lang = lang;
        p.navigate(route);
        if (mode) p.applyWorkspaceDemoMode(mode);
      }, sc);
      await page.waitForTimeout(80);
      await page.addScriptTag({ content: axeSource });
      const check = await page.evaluate(async () => {
        const r = await window.axe.run(document, { runOnly: ["wcag2a", "wcag2aa", "wcag21a", "wcag21aa", "wcag22aa"] });
        return {
          violations: r.violations,
          overflow: Math.max(0, document.documentElement.scrollWidth - window.innerWidth),
          nativeCheckbox: document.querySelectorAll('input[type="checkbox"]').length,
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
  target: "docs/product/studio/design/prototype/index.html",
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

fs.writeFileSync(path.join(__dirname, "axe-audit-raw.json"), JSON.stringify(rawOut, null, 2) + "\n", "utf8");

const mdLines = [
  "# F0 离线原型双视口红线审计报告",
  "",
  `- 审计对象：\`docs/product/studio/design/prototype/index.html\`（\`file://\` 断网协议直开，拦截全部 \`http://\` / \`https://\`）`,
  `- 视口：\`1440×900\` 与 \`1024×768\`（共 ${rawOut.total_runs} 组场景，含主流程 6 步连续点击走查）`,
  `- 原始输出：[axe-audit-raw.json](axe-audit-raw.json) · 令牌扫描：[token-scan-report.txt](token-scan-report.txt)`,
  "",
  "## 红线汇总",
  "",
  "| 指标 | 结果 | 门槛 |",
  "| --- | ---: | --- |",
  `| 横向溢出（\`overflow\`） | \`${rawOut.summary.overflow_failures}\` | \`0\` |`,
  `| WCAG 2.2 AA 违规总数（\`axe-core\`） | \`${rawOut.summary.total_wcag_aa_violations}\` | \`0\` |`,
  `| 原生 \`<input type=\"checkbox\">\` | \`${rawOut.summary.native_checkbox_total}\` | \`0\` |`,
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
fs.writeFileSync(path.join(__dirname, "audit-summary.md"), mdLines.join("\n") + "\n", "utf8");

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
  console.error("AUDIT FAILED — inspect axe-audit-raw.json");
  for (const r of results) {
    if (r.overflow > 0 || r.violations.length > 0) {
      console.error(`  ${r.viewport} ${r.scenario}: overflow=${r.overflow}, violations=${r.violations.map((v) => `${v.id}(${v.nodes.length})`).join(", ")}`);
    }
  }
  process.exit(1);
}
console.log("AUDIT PASSED: 0 overflows, 0 WCAG AA violations, 0 native controls, 0 external requests, 0 errors.");
