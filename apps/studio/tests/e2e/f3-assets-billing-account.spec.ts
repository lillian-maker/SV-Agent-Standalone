import { createRequire } from "node:module";
import { expect, test, type Page } from "./fixtures";

const require = createRequire(import.meta.url);
const axeSource: string = require("axe-core").source;

async function assertZeroAxeViolations(page: Page) {
  await page.evaluate(axeSource);
  const violations = await page.evaluate(async () => {
    const win = window as unknown as {
      axe: { run: () => Promise<{ violations: Array<{ id: string; impact?: string }> }> };
    };
    const res = await win.axe.run();
    return res.violations;
  });
  expect(violations).toEqual([]);
}

async function assertCleanBrowserStorage(page: Page) {
  const findings = await page.evaluate(async () => {
    const tokenKeyRe = /token|bearer|jwt|secret|session|cookie|auth|csrf/i;
    const issues: string[] = [];
    for (let i = 0; i < window.localStorage.length; i += 1) {
      const k = window.localStorage.key(i) ?? "";
      const v = window.localStorage.getItem(k) ?? "";
      if (tokenKeyRe.test(k) || tokenKeyRe.test(v)) issues.push(`localStorage:${k}`);
    }
    for (let i = 0; i < window.sessionStorage.length; i += 1) {
      const k = window.sessionStorage.key(i) ?? "";
      const v = window.sessionStorage.getItem(k) ?? "";
      if (tokenKeyRe.test(k) || tokenKeyRe.test(v)) issues.push(`sessionStorage:${k}`);
    }
    if (typeof window.indexedDB?.databases === "function") {
      const dbs = await window.indexedDB.databases();
      for (const db of dbs) {
        if (db.name && tokenKeyRe.test(db.name)) issues.push(`indexedDB:${db.name}`);
      }
    }
    if (document.cookie.trim().length > 0) issues.push(`document.cookie:${document.cookie}`);
    return issues;
  });
  expect(findings).toEqual([]);
}

async function assertRedlines(page: Page, label: string) {
  const metrics = await page.evaluate(() => ({
    overflow: document.documentElement.scrollWidth > window.innerWidth,
    scrollWidth: document.documentElement.scrollWidth,
    innerWidth: window.innerWidth,
    nativeControls: document.querySelectorAll('select, input[type="checkbox"], input[type="radio"]').length,
    nativeVideoControls: document.querySelectorAll("video[controls]").length,
    reservedText: /敬请期待|Coming Soon|爆款复刻|批量任务|Reference Remake|Batch Runs/i.test(
      document.body.innerText,
    ),
  }));
  expect(metrics.overflow, `${label} overflow: ${metrics.scrollWidth} > ${metrics.innerWidth}`).toBe(false);
  expect(metrics.nativeControls, `${label} native controls`).toBe(0);
  expect(metrics.nativeVideoControls, `${label} native video controls`).toBe(0);
  expect(metrics.reservedText, `${label} reserved B7-B9 text`).toBe(false);
  await assertZeroAxeViolations(page);
}

test("F3 dual-viewport redlines (zh-CN & en-US), URL filters, drawer, delivery info, billing error, workspace switch, logout", async ({
  page,
}) => {
  const forbiddenRequests: string[] = [];
  const authHeaderRequests: string[] = [];
  const consoleErrors: string[] = [];
  const pageErrors: string[] = [];
  let expectAuthProbes = true;
  let expectBalance503 = false;

  page.on("request", (req) => {
    const url = req.url();
    if (url.includes("/api/desktop/v1") || url.includes("/mcp/v1")) forbiddenRequests.push(url);
    if ("authorization" in req.headers()) authHeaderRequests.push(url);
  });
  page.on("console", (msg) => {
    if (msg.type() !== "error") return;
    const text = msg.text();
    if (
      expectAuthProbes &&
      text === "Failed to load resource: the server responded with a status of 401 (Unauthorized)"
    ) {
      return;
    }
    if (
      expectBalance503 &&
      text.includes("503")
    ) {
      return;
    }
    consoleErrors.push(text);
  });
  page.on("pageerror", (err) => pageErrors.push(String(err)));

  // Sign in and land on /assets
  await page.setViewportSize({ width: 1440, height: 900 });
  await page.goto("/assets");
  await expect(page).toHaveURL(/\/login\?return_to=%2Fassets/);
  await page.getByRole("link", { name: "使用 Sage 账号登录" }).click();
  await expect(page).toHaveURL(/\/assets$/);
  expectAuthProbes = false;

  // 1. Assets page dual viewport + URL filter back/forward + drawer + delivery info
  await expect(page.getByRole("heading", { level: 1, name: "资产库" })).toBeVisible();
  await expect(page.getByText("Northwind 随行杯 15秒成片", { exact: true })).toBeVisible();
  await assertRedlines(page, "assets-zh-1440");

  await page.getByRole("tab", { name: "成片" }).click();
  await expect(page).toHaveURL(/kind=final_video/);
  await expect(page.getByText("Northwind 随行杯 温柔女声旁白")).toHaveCount(0);

  await page.goBack();
  await expect(page).toHaveURL(/\/assets$/);
  await expect(page.getByText("Northwind 随行杯 温柔女声旁白")).toBeVisible();

  await page.setViewportSize({ width: 1024, height: 768 });
  await assertRedlines(page, "assets-zh-1024");

  await page.setViewportSize({ width: 1440, height: 900 });
  await page.getByRole("button", { name: "Northwind 随行杯 15秒成片", exact: true }).click();
  const drawer = page.getByRole("dialog", { name: "资产详情" });
  await expect(drawer).toBeVisible();
  await expect(drawer.getByText("交付信息")).toBeVisible();
  await expect(drawer.getByText("已自动存入资产库", { exact: true })).toBeVisible();
  await page.keyboard.press("Escape");
  await expect(drawer).toHaveCount(0);

  // Pending-review final video asset shows review-pending badge & copy (never waived/frozen)
  const pendingCard = page
    .getByTestId("asset-card")
    .filter({ hasText: "Northwind 随行杯 15秒成片（待审核）" });
  await expect(pendingCard).toBeVisible();
  await expect(pendingCard).toContainText("待审核");
  await expect(pendingCard).toContainText("批准成片");
  await expect(pendingCard).not.toContainText(/免扣|冻结/);
  await expect(pendingCard.getByRole("button", { name: "下载" })).toBeDisabled();
  await expect(pendingCard.getByRole("button", { name: "复用到新项目" })).toBeDisabled();
  await pendingCard
    .getByRole("button", { name: "Northwind 随行杯 15秒成片（待审核）", exact: true })
    .click();
  const pendingDrawer = page.getByRole("dialog", { name: "资产详情" });
  await expect(pendingDrawer).toContainText("待审核");
  await expect(pendingDrawer).toContainText("批准成片");
  await expect(pendingDrawer).not.toContainText(/免扣|冻结/);
  await expect(pendingDrawer).not.toContainText("已自动存入资产库");
  await page.keyboard.press("Escape");
  await expect(pendingDrawer).toHaveCount(0);

  // 2. Billing page dual viewport + thousand separators + 503 check
  await page.goto("/billing");
  await expect(page.getByRole("heading", { level: 1, name: "用量与点数" })).toBeVisible();
  await expect(page.getByText("2,480").first()).toBeVisible();
  await expect(page.getByRole("link", { name: /套餐与充值管理/ })).toBeVisible();
  await assertRedlines(page, "billing-zh-1440");

  await page.setViewportSize({ width: 1024, height: 768 });
  await assertRedlines(page, "billing-zh-1024");

  expectBalance503 = true;
  await page.route("**/api/v1/credits/balance", (route) =>
    route.fulfill({
      status: 503,
      contentType: "application/problem+json",
      body: JSON.stringify({
        type: "/problems/credits-ledger-unavailable",
        title: "Unavailable",
        status: 503,
        detail: "Unavailable",
        code: "CREDITS_LEDGER_UNAVAILABLE",
        request_id: "req-e2e-503",
      }),
    }),
  );
  await page.reload();
  const availCard = page.getByTestId("balance-available-card");
  await expect(availCard).toContainText("暂时无法获取");
  await expect(availCard).not.toContainText(/\b0\b/);
  await page.unroute("**/api/v1/credits/balance");
  expectBalance503 = false;

  // 3. Account & About pages dual viewport (zh-CN)
  await page.setViewportSize({ width: 1440, height: 900 });
  await page.goto("/account");
  await expect(page.getByRole("heading", { name: "账户" })).toBeVisible();
  await assertRedlines(page, "account-zh-1440");

  await page.setViewportSize({ width: 1024, height: 768 });
  await assertRedlines(page, "account-zh-1024");

  await page.goto("/account/about");
  await expect(page.getByRole("heading", { name: "关于与帮助" })).toBeVisible();
  await assertRedlines(page, "about-zh-1024");
  await page.setViewportSize({ width: 1440, height: 900 });
  await assertRedlines(page, "about-zh-1440");

  // 4. Switch to English via Account page and verify all 4 routes at both viewports
  await page.goto("/account");
  await expect(page.getByRole("heading", { name: "账户" })).toBeVisible();
  await page.getByRole("tab", { name: "English" }).click();
  await expect(page.getByRole("heading", { name: "Account" })).toBeVisible();
  await assertRedlines(page, "account-en-1440");
  await page.setViewportSize({ width: 1024, height: 768 });
  await assertRedlines(page, "account-en-1024");

  await page.getByRole("link", { name: "Open About & Help page" }).click();
  await expect(page.getByRole("heading", { name: "About & Help" })).toBeVisible();
  await assertRedlines(page, "about-en-1024");
  await page.setViewportSize({ width: 1440, height: 900 });
  await assertRedlines(page, "about-en-1440");

  await page.getByRole("navigation", { name: "Primary navigation" }).getByRole("link", { name: /Assets/ }).click();
  await expect(page.getByRole("heading", { name: "Assets" })).toBeVisible();
  const pendingCardEn = page
    .getByTestId("asset-card")
    .filter({ hasText: "Northwind 随行杯 15秒成片（待审核）" });
  await expect(pendingCardEn).toContainText("Pending review");
  await expect(pendingCardEn).toContainText(/approve the final video/i);
  await expect(pendingCardEn).not.toContainText(/waived|frozen/i);
  await page.mouse.move(700, 400);
  await assertRedlines(page, "assets-en-1440");
  await page.setViewportSize({ width: 1024, height: 768 });
  await assertRedlines(page, "assets-en-1024");

  await page.getByRole("navigation", { name: "Primary navigation" }).getByRole("link", { name: /Credits/ }).click();
  await expect(page.getByRole("heading", { name: "Credits & Usage" })).toBeVisible();
  await page.mouse.move(700, 400);
  await assertRedlines(page, "billing-en-1024");
  await page.setViewportSize({ width: 1440, height: 900 });
  await assertRedlines(page, "billing-en-1440");

  // 5. Switch workspace & sign out -> back button must not reveal previous content
  await page.getByRole("button", { name: /Open account menu/ }).click();
  await page.getByRole("link", { name: "Account" }).click();
  await expect(page.getByRole("heading", { name: "Account" })).toBeVisible();
  await page.getByRole("button", { name: "Switch to workspace" }).click();
  await expect(page.getByText("Active").first()).toBeVisible();
  await assertCleanBrowserStorage(page);

  expectAuthProbes = true;
  await page.getByRole("button", { name: "Sign out", exact: true }).click();
  await expect(page).toHaveURL(/\/login(?:\?|$)/);
  await expect(page.locator("main section").first()).toBeVisible();
  await page.goBack();
  await expect(page).toHaveURL(/\/login/);
  await page.goto("/assets");
  await expect(page).toHaveURL(/\/login\?return_to=%2Fassets/);
  await expect(page.locator("main section").first()).toBeVisible();

  expect(forbiddenRequests).toEqual([]);
  expect(authHeaderRequests).toEqual([]);
  expect(consoleErrors).toEqual([]);
  expect(pageErrors).toEqual([]);
});

test("F3 1,000-asset virtualization scroll benchmark and zero offscreen thumbnail loads", async ({
  page,
}) => {
  const ticketPaths = new Set<string>();
  const items = Array.from({ length: 1000 }, (_, i) => {
    const idx = i + 1;
    const id = `77777777-7777-4777-8777-${String(idx).padStart(12, "0")}`;
    return {
      id,
      title: `性能测试资产 ${idx}`,
      asset_kind: idx % 3 === 0 ? "final_video" : idx % 3 === 1 ? "keyframe_image" : "voiceover_audio",
      source_project_id: "22222222-2222-4222-8222-222222222201",
      source_project_title: "Northwind 性能测试项目",
      duration_seconds: idx % 3 === 1 ? null : 15,
      mime_type: idx % 3 === 0 ? "video/mp4" : idx % 3 === 1 ? "image/png" : "audio/mpeg",
      file_url: `/api/v1/media-assets/${id}/file`,
      thumbnail_url: idx % 3 === 2 ? null : `/api/v1/media-assets/${id}/file?rendition=proxy_thumbnail`,
      aspect_ratio: idx % 3 === 2 ? null : "9:16",
      downloadable: true,
      reusable: true,
      tags: ["perf"],
      created_at: "2026-12-27T08:03:00Z",
    };
  });

  await page.route("**/api/v1/studio/media-assets*", (route) =>
    route.fulfill({
      status: 200,
      contentType: "application/json",
      body: JSON.stringify({ items, next_cursor: null, has_more: false }),
    }),
  );
  await page.route("**/api/v1/auth/resource-tickets", async (route) => {
    const payload = JSON.parse(route.request().postData() ?? "{}") as { resource_path?: string };
    if (payload.resource_path) ticketPaths.add(payload.resource_path);
    await route.fulfill({
      status: 200,
      contentType: "application/json",
      body: JSON.stringify({
        resource_path: payload.resource_path ?? "",
        expires_in_seconds: 120,
      }),
    });
  });

  await page.setViewportSize({ width: 1440, height: 900 });
  await page.goto("/assets");
  await expect(page.getByRole("link", { name: "使用 Sage 账号登录" })).toBeVisible();
  await page.getByRole("link", { name: "使用 Sage 账号登录" }).click();
  await expect(page.getByRole("heading", { level: 1, name: "资产库" })).toBeVisible();
  await expect(page.getByText("性能测试资产 1", { exact: true })).toBeVisible();
  await expect.poll(() => ticketPaths.size).toBeGreaterThan(0);

  const initialDomCount = await page.getByTestId("asset-card").count();
  const initialTickets = ticketPaths.size;
  expect(initialDomCount).toBeLessThan(35);
  expect(initialTickets).toBeLessThan(25);

  const metrics = await page.evaluate(async () => {
    const stepTimes: number[] = [];
    for (let y = 0; y <= 6000; y += 1200) {
      const t0 = performance.now();
      window.scrollTo(0, y);
      await new Promise((r) => requestAnimationFrame(() => requestAnimationFrame(r)));
      stepTimes.push(performance.now() - t0);
    }
    const maxMs = Math.max(...stepTimes);
    const avgMs = stepTimes.reduce((a, b) => a + b, 0) / stepTimes.length;
    return { maxMs, avgMs, stepCount: stepTimes.length };
  });

  console.log(
    `[F3-PERF-1000] initialDomCards=${initialDomCount} initialTickets=${initialTickets} avgStepMs=${metrics.avgMs.toFixed(1)} maxStepMs=${metrics.maxMs.toFixed(1)} steps=${metrics.stepCount}`,
  );
  expect(metrics.avgMs).toBeLessThan(120);
  expect(ticketPaths.size).toBeLessThan(80);
});
