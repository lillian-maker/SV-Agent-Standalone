import fs from "node:fs";
import http from "node:http";
import path from "node:path";

import { expect, test } from "@playwright/test";

import { runA11yAudit } from "./a11yAudit";
import {
  E2E_BILLING_ACCOUNT_ID,
  getE2eAuthHeaders,
  injectAccessToken,
  mintE2eBearerToken,
  opsPath,
} from "./auth";

const FIXTURE_HTML = fs.readFileSync(
  path.resolve(process.cwd(), "tests/e2e/fixtures/mock-sage-host.html"),
  "utf-8",
);

const ALLOWED_HOST_PORT = 15179;

function startHostServer(port: number): Promise<http.Server> {
  return new Promise((resolve, reject) => {
    const server = http.createServer((_req, res) => {
      res.writeHead(200, { "Content-Type": "text/html; charset=utf-8" });
      res.end(FIXTURE_HTML);
    });
    server.on("error", reject);
    server.listen(port, "127.0.0.1", () => resolve(server));
  });
}

function stopServer(server: http.Server | null): Promise<void> {
  if (!server) return Promise.resolve();
  return new Promise((resolve) => server.close(() => resolve()));
}

test.describe("M3-2 Media Asset Library", () => {
  let allowedServer: http.Server | null = null;

  test.beforeAll(async () => {
    allowedServer = await startHostServer(ALLOWED_HOST_PORT);
  });

  test.afterAll(async () => {
    await stopServer(allowedServer);
  });

  test("navigates to /assets, passes light/dark WCAG AA audit, and renders /embed/assets via allowlisted host CSP", async ({
    page,
    request,
  }) => {
    await injectAccessToken(page);

    // 1. Navigate via top nav link to /assets
    await page.goto(opsPath("/video-projects"));
    const assetsNav = page
      .getByRole("navigation", { name: "主导航" })
      .getByRole("link", { name: "资产库" });
    await expect(assetsNav).toBeVisible();
    await assetsNav.click();
    await expect(page).toHaveURL(new RegExp(`${opsPath("/assets")}$`));
    await expect(page.getByRole("heading", { name: "成片资产库" })).toBeVisible();
    await expect(page.getByRole("search", { name: "资产检索筛选" })).toBeVisible();

    // 2. Audit /assets in both light and dark themes
    for (const theme of ["light", "dark"] as const) {
      await page.setViewportSize({ width: 1280, height: 800 });
      await page.goto(opsPath(`/assets?theme=${theme}`));
      await page.waitForLoadState("networkidle");
      await expect
        .poll(() => page.evaluate(() => document.documentElement.getAttribute("data-theme")))
        .toBe(theme);

      const audit = await runA11yAudit(page);
      expect(audit.nestedMainCount, `/assets (${theme}): nested <main>`).toBe(0);
      expect(audit.invalidTabs, `/assets (${theme}): invalid tabs`).toEqual([]);
      expect(audit.tinyFonts, `/assets (${theme}): fonts < 12px`).toEqual([]);
      expect(audit.contrastFailures, `/assets (${theme}): WCAG AA contrast`).toEqual([]);
      expect(audit.overflowAt320, `/assets (${theme}): overflow at 320px`).toBe(false);
    }

    // 3. Controlled embed /embed/assets?matter_ref=mr_* inside allowlisted host iframe
    const baseUrl = process.env.E2E_BASE_URL ?? new URL(page.url()).origin;
    const targetOrigin = new URL(baseUrl).origin;
    const authHeaders = await getE2eAuthHeaders();
    const bearerToken = await mintE2eBearerToken();

    const mintRes = await request.post(`${baseUrl}/api/desktop/v1/embed/claims`, {
      headers: authHeaders,
      data: { subworkbench: "assets" },
    });
    expect(mintRes.status()).toBe(201);
    const claim = (await mintRes.json()) as { matter_ref: string; embed_path: string };
    expect(claim.embed_path).toContain("/embed/assets?matter_ref=");
    expect(claim.embed_path).not.toMatch(/token|ticket|bearer/i);

    const pageErrors: string[] = [];
    page.on("pageerror", (err) => pageErrors.push(err.message));

    await page.goto(
      `http://127.0.0.1:${ALLOWED_HOST_PORT}/?` +
        new URLSearchParams({
          target_origin: targetOrigin,
          embed_path: claim.embed_path,
          token_for_post_message: bearerToken,
          billing_account_id: E2E_BILLING_ACCOUNT_ID,
          theme: "light",
        }).toString(),
    );

    const frame = page.frameLocator("#embed-frame");
    await expect(frame.getByText("成片资产库")).toBeVisible({
      timeout: 15_000,
    });
    await expect(frame.getByRole("search", { name: "资产检索筛选" })).toBeVisible();
    await expect(frame.locator("main")).toHaveCount(1);
    expect(pageErrors).toEqual([]);
  });
});
