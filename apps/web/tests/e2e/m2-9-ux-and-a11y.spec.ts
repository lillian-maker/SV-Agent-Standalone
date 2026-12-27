import fs from "node:fs";
import path from "node:path";

import { expect, test } from "@playwright/test";

import { runA11yAudit } from "./a11yAudit";
import { injectAccessToken, opsPath } from "./auth";

const SCREENSHOT_DIR = process.env.M2_9_SCREENSHOT_DIR ?? "";

const AUDIT_PAGES = [
  { name: "video-projects", path: "/video-projects" },
  { name: "tasks", path: "/tasks" },
  { name: "tasks-new", path: "/tasks/new" },
  { name: "products", path: "/products" },
  { name: "products-new", path: "/products/new" },
  { name: "settings", path: "/settings/providers" },
] as const;

test.describe("M2-9 UX, navigation, a11y, and light/dark contrast", () => {
  test("verifies 404 route, /s3 active nav highlight, contextual back links, and WCAG AA in light & dark themes", async ({
    page,
  }) => {
    await injectAccessToken(page);

    if (SCREENSHOT_DIR) {
      fs.mkdirSync(SCREENSHOT_DIR, { recursive: true });
    }

    // 1. Unknown route renders friendly 404 page
    await page.goto(opsPath("/definitely-not-a-real-route"));
    await expect(page.getByRole("heading", { name: "找不到该页面" })).toBeVisible();
    await expect(page.getByRole("link", { name: "返回视频工作台" })).toBeVisible();

    // 2. /s3 highlights 视频工作台 in main nav
    await page.goto(opsPath("/s3"));
    const videoNav = page.getByRole("navigation", { name: "主导航" }).getByRole("link", {
      name: "视频工作台",
    });
    await expect(videoNav).toHaveAttribute("aria-current", "page");

    // 3. /products/new has contextual back link & accessible tabs
    await page.goto(opsPath("/products/new"));
    await expect(page.getByRole("link", { name: "← 返回商品列表" })).toBeVisible();
    await expect(page.getByRole("tab", { name: "手动录入" })).toHaveAttribute(
      "aria-selected",
      "true",
    );
    await expect(page.getByRole("tab", { name: "公开 URL 导入" })).toHaveAttribute(
      "aria-selected",
      "false",
    );

    // 4. Audit both light and dark themes across key routes
    for (const theme of ["light", "dark"] as const) {
      await page.setViewportSize({ width: 1280, height: 800 });
      for (const target of AUDIT_PAGES) {
        await page.goto(opsPath(`${target.path}?theme=${theme}`));
        await page.waitForLoadState("networkidle");
        await expect
          .poll(() => page.evaluate(() => document.documentElement.getAttribute("data-theme")))
          .toBe(theme);

        const audit = await runA11yAudit(page);
        expect(audit.nestedMainCount, `${target.name} (${theme}): nested <main>`).toBe(0);
        expect(audit.invalidTabs, `${target.name} (${theme}): invalid tabs`).toEqual([]);
        expect(audit.tinyFonts, `${target.name} (${theme}): fonts < 12px`).toEqual([]);
        expect(
          audit.contrastFailures,
          `${target.name} (${theme}): WCAG AA contrast failures`,
        ).toEqual([]);
        expect(audit.overflowAt320, `${target.name} (${theme}): horizontal overflow at 320px`).toBe(
          false,
        );

        if (SCREENSHOT_DIR) {
          await page.screenshot({
            path: path.join(SCREENSHOT_DIR, `${target.name}-${theme}.png`),
            fullPage: true,
          });
        }
      }
    }
  });
});
