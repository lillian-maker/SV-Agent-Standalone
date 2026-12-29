import { createRequire } from "node:module";
import { expect, test, type Page } from "@playwright/test";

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

test("unauthenticated redirect, login round-trip, 5 menus, tenant switch, logout, storage & request hygiene", async ({
  page,
}) => {
  const forbiddenRequests: string[] = [];
  const authHeaderRequests: string[] = [];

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

  // 1. Open protected route unauthenticated -> redirected to /login preserving return_to.
  await page.goto("/projects");
  await expect(page).toHaveURL(/\/login\?return_to=%2Fprojects/);
  await assertCleanBrowserStorage(page);
  await assertZeroAxeViolations(page);

  // 2. Sign in via mock BFF OIDC redirect -> lands back on /projects.
  await page.getByRole("link", { name: "使用 Sage 账号登录" }).click();
  await expect(page).toHaveURL(/\/projects$/);
  await assertCleanBrowserStorage(page);
  await assertZeroAxeViolations(page);

  // 3. Verify shell and all 5 primary menus.
  const nav = page.getByRole("navigation", { name: "主导航" });
  for (const label of ["创作", "项目", "商品", "资产库", "用量与点数"]) {
    await expect(nav.getByRole("link", { name: label })).toBeVisible();
  }

  // 4. Switch tenant via CSRF-protected POST.
  await expect(page.getByTestId("active-tenant-name")).toHaveText("Northwind Home");
  await page.getByLabel("切换工作区").selectOption("11111111-1111-4111-8111-111111111102");
  await expect(page.getByTestId("active-tenant-name")).toHaveText("个人工作区");
  await assertCleanBrowserStorage(page);

  // 5. Log out -> redirected to /login, revisiting /projects redirects back to login.
  await page.getByRole("button", { name: "退出登录" }).click();
  await expect(page).toHaveURL(/\/login$/);
  await page.goto("/projects");
  await expect(page).toHaveURL(/\/login\?return_to=%2Fprojects/);
  await assertCleanBrowserStorage(page);

  // 6. Status pages render cleanly and pass axe.
  await page.goto("/does-not-exist");
  await expect(page.getByRole("heading", { name: /404/ })).toBeVisible();
  await assertZeroAxeViolations(page);

  await page.goto("/403");
  await expect(page.getByRole("heading", { name: /403/ })).toBeVisible();
  await assertZeroAxeViolations(page);

  await page.goto("/session-expired?return_to=%2Fcreate");
  await expect(page.getByRole("heading", { name: "会话已过期" })).toBeVisible();
  await assertZeroAxeViolations(page);

  // 7. Zero forbidden endpoints or Authorization headers across the entire session.
  expect(forbiddenRequests).toEqual([]);
  expect(authHeaderRequests).toEqual([]);
});
