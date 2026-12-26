import { expect, test } from "@playwright/test";

import { runA11yAudit } from "./a11yAudit";
import { E2E_BILLING_ACCOUNT_ID, injectAccessToken, mintE2eBearerToken } from "./auth";

test.describe("M3-2 Media Asset Library", () => {
  test("navigates to /assets, passes light/dark WCAG AA audit, and renders /embed/assets in sandboxed iframe", async ({
    page,
    request,
  }) => {
    await injectAccessToken(page);

    // 1. Navigate via top nav link to /assets
    await page.goto("/video-projects");
    const assetsNav = page
      .getByRole("navigation", { name: "主导航" })
      .getByRole("link", { name: "资产库" });
    await expect(assetsNav).toBeVisible();
    await assetsNav.click();
    await expect(page).toHaveURL(/\/assets$/);
    await expect(page.getByRole("heading", { name: "成片资产库" })).toBeVisible();
    await expect(page.getByRole("search", { name: "资产检索筛选" })).toBeVisible();

    // 2. Audit /assets in both light and dark themes
    for (const theme of ["light", "dark"] as const) {
      await page.setViewportSize({ width: 1280, height: 800 });
      await page.goto(`/assets?theme=${theme}`);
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

    // 3. Controlled embed /embed/assets?matter_ref=mr_* inside no-storage sandboxed iframe
    const baseUrl = new URL(page.url()).origin;
    const token = await mintE2eBearerToken(request);
    const mintRes = await request.post(`${baseUrl}/api/desktop/v1/embed/claims`, {
      headers: {
        Authorization: `Bearer ${token}`,
        "X-Billing-Account": E2E_BILLING_ACCOUNT_ID,
      },
      data: { subworkbench: "assets" },
    });
    expect(mintRes.ok()).toBe(true);
    const claim = (await mintRes.json()) as { matter_ref: string; embed_path: string };
    expect(claim.embed_path).toContain("/embed/assets?matter_ref=");

    const pageErrors: string[] = [];
    page.on("pageerror", (err) => pageErrors.push(err.message));

    await page.setContent(`<!doctype html><html><body>
      <iframe
        id="assets-sandbox"
        sandbox="allow-scripts"
        src="${baseUrl}${claim.embed_path}"
        style="width:100%;height:600px;border:0;"
      ></iframe>
    </body></html>`);
    await page.waitForTimeout(800);
    // Verify iframe did not crash the host or stay blank white (renders shell header).
    const frame = page.frameLocator("#assets-sandbox");
    await expect(frame.locator(".embed-shell")).toBeVisible();
    expect(pageErrors).toEqual([]);
  });
});
