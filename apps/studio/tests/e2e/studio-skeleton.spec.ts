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
      if (tokenKeyRe.test(k) || tokenKeyRe.test(v)) {
        issues.push(`localStorage:${k}`);
      }
    }
    for (let i = 0; i < window.sessionStorage.length; i += 1) {
      const k = window.sessionStorage.key(i) ?? "";
      const v = window.sessionStorage.getItem(k) ?? "";
      if (tokenKeyRe.test(k) || tokenKeyRe.test(v)) {
        issues.push(`sessionStorage:${k}`);
      }
    }
    if (typeof window.indexedDB?.databases === "function") {
      const dbs = await window.indexedDB.databases();
      for (const db of dbs) {
        if (db.name && tokenKeyRe.test(db.name)) {
          issues.push(`indexedDB:${db.name}`);
        }
      }
    }
    if (document.cookie.trim().length > 0) {
      issues.push(`document.cookie:${document.cookie}`);
    }
    return issues;
  });
  expect(findings).toEqual([]);
}

async function assertRedlines(page: Page) {
  const metrics = await page.evaluate(() => ({
    overflow: document.documentElement.scrollWidth > window.innerWidth,
    scrollWidth: document.documentElement.scrollWidth,
    innerWidth: window.innerWidth,
    nativeControls: document.querySelectorAll('select, input[type="checkbox"], input[type="radio"]').length,
    reservedText: /敬请期待|Coming Soon|爆款复刻|批量任务|Reference Remake|Batch Runs/i.test(
      document.body.innerText,
    ),
  }));
  expect(metrics.overflow, `horizontal overflow: ${metrics.scrollWidth} > ${metrics.innerWidth}`).toBe(false);
  expect(metrics.nativeControls).toBe(0);
  expect(metrics.reservedText).toBe(false);
  await assertZeroAxeViolations(page);
}

async function assertCardWidthAtLeast(page: Page, selector: string, minWidth: number, label: string) {
  const locator = page.locator(selector).first();
  await expect(locator).toBeVisible();
  await expect
    .poll(async () => Math.round((await locator.boundingBox())?.width ?? 0), {
      message: `${label} card width must be >= ${minWidth}px`,
    })
    .toBeGreaterThanOrEqual(minWidth);
}

test("unauthenticated redirect, login round-trip, responsive shell, tenant switch via CustomSelect, logout, storage & request hygiene", async ({
  page,
}) => {
  const forbiddenRequests: string[] = [];
  const authHeaderRequests: string[] = [];
  const consoleErrors: string[] = [];
  const pageErrors: string[] = [];
  let expectAuthProbes = true;

  page.on("request", (req) => {
    const url = req.url();
    if (url.includes("/api/desktop/v1") || url.includes("/mcp/v1")) {
      forbiddenRequests.push(url);
    }
    const headers = req.headers();
    if ("authorization" in headers) {
      authHeaderRequests.push(url);
    }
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
    consoleErrors.push(text);
  });
  page.on("pageerror", (err) => pageErrors.push(String(err)));

  // 1. Desktop 1440x900: protected route redirects to /login preserving return_to.
  await page.setViewportSize({ width: 1440, height: 900 });
  await page.goto("/projects");
  await expect(page).toHaveURL(/\/login\?return_to=%2Fprojects/);
  await expect(page.getByRole("link", { name: "使用 Sage 账号登录" })).toBeVisible();
  await assertCardWidthAtLeast(page, "main section", 320, "login@1440");
  await assertCleanBrowserStorage(page);
  await assertRedlines(page);

  // Verify login card width at 1024x768 as well (regression guard against Tailwind v4 spacing shadowing).
  await page.setViewportSize({ width: 1024, height: 768 });
  await assertCardWidthAtLeast(page, "main section", 320, "login@1024");
  await page.setViewportSize({ width: 1440, height: 900 });

  // 2. Sign in via mock BFF OIDC redirect -> lands back on /projects.
  await page.getByRole("link", { name: "使用 Sage 账号登录" }).click();
  await expect(page).toHaveURL(/\/projects$/);
  expectAuthProbes = false;
  await expect(page.getByTestId("project-list-page")).toBeVisible();
  await assertCleanBrowserStorage(page);

  // 3. Verify 68px SidebarRail at 1440x900 and all 5 primary menus.
  const rail = page.locator("aside");
  await expect(rail).toBeVisible();
  await expect.poll(async () => Math.round((await rail.boundingBox())?.width ?? 0)).toBe(68);
  const nav = page.getByRole("navigation", { name: "主导航" });
  for (const label of ["创作", "项目", "商品", "资产库", "用量与点数"]) {
    await expect(nav.getByRole("link", { name: new RegExp(label) })).toBeVisible();
  }
  await expect(page.getByRole("heading", { level: 1 })).toBeVisible();
  await assertRedlines(page);

  // 4. Verify 56px TopbarNarrow at 1024x768 (zero overflow, zero axe, zero native controls).
  await page.setViewportSize({ width: 1024, height: 768 });
  const topbar = page.getByTestId("studio-topbar-narrow");
  await expect(topbar).toBeVisible();
  await expect(page.locator("aside")).toHaveCount(0);
  await expect.poll(async () => Math.round((await topbar.boundingBox())?.height ?? 0)).toBe(56);
  await assertRedlines(page);

  // Switch back to 1440x900 and open account menu -> switch tenant via CustomSelect.
  await page.setViewportSize({ width: 1440, height: 900 });
  await expect(page.locator("aside")).toBeVisible();
  await page.getByRole("button", { name: /打开账户菜单/ }).click();
  await expect(page.getByTestId("active-tenant-name")).toHaveText("Northwind Home");
  await page.getByTestId("tenant-switcher").click();
  await page.getByRole("option", { name: "个人工作区" }).click();
  await expect(page.getByTestId("active-tenant-name")).toHaveText("个人工作区");
  await assertCleanBrowserStorage(page);

  // Switch language to English and check both viewports for zero overflow & axe.
  await page.getByRole("button", { name: "English" }).click();
  await expect(page.locator("html")).toHaveAttribute("lang", "en-US");
  await page.keyboard.press("Escape");
  await assertRedlines(page);
  await page.setViewportSize({ width: 1024, height: 768 });
  await expect(page.getByTestId("studio-topbar-narrow")).toBeVisible();
  await assertRedlines(page);

  // Switch back to Chinese and log out via account menu.
  await page.getByRole("button", { name: /Open account menu/ }).click();
  expectAuthProbes = true;
  await page.getByRole("button", { name: "Sign out" }).click();
  await expect(page).toHaveURL(/\/login$/);
  await expect(page.locator("main section").first()).toBeVisible();
  await page.goto("/projects");
  await expect(page).toHaveURL(/\/login\?return_to=%2Fprojects/);
  await expect(page.locator("main section").first()).toBeVisible();
  await assertCleanBrowserStorage(page);

  // 5. Status pages render cleanly and pass redlines.
  await page.setViewportSize({ width: 1440, height: 900 });
  await page.goto("/does-not-exist");
  await expect(page.getByRole("heading", { name: /404/ })).toBeVisible();
  await assertCardWidthAtLeast(page, "main section", 320, "404@1440");
  await assertRedlines(page);

  await page.setViewportSize({ width: 1024, height: 768 });
  await assertCardWidthAtLeast(page, "main section", 320, "404@1024");
  await page.setViewportSize({ width: 1440, height: 900 });

  await page.goto("/403");
  await expect(page.getByRole("heading", { name: /403/ })).toBeVisible();
  await assertRedlines(page);

  await page.goto("/session-expired?return_to=%2Fcreate");
  await expect(page.getByRole("heading", { name: "会话已过期" })).toBeVisible();
  await assertRedlines(page);

  // 6. Production build must NOT serve /dev/components (falls through to 404).
  await page.goto("/dev/components");
  await expect(page.getByRole("heading", { name: /404/ })).toBeVisible();
  await expect(page.getByTestId("studio-component-showcase")).toHaveCount(0);

  // 7. Zero forbidden endpoints, Authorization headers, console errors, or page errors.
  expect(forbiddenRequests).toEqual([]);
  expect(authHeaderRequests).toEqual([]);
  expect(consoleErrors).toEqual([]);
  expect(pageErrors).toEqual([]);
});
