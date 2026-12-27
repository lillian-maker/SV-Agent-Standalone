import { expect, test } from "@playwright/test";

import { injectAccessToken, opsPath } from "./auth";

test.describe("M3-6 mobile viewport key pages (390x844)", () => {
  test.use({ viewport: { width: 390, height: 844 } });

  test("renders key workspace pages cleanly without horizontal overflow on mobile", async ({
    page,
  }) => {
    await injectAccessToken(page);

    const routes: Array<{ path: string; heading: RegExp }> = [
      { path: "/video-projects", heading: /视频创作场景/ },
      { path: "/assets", heading: /成片资产库/ },
      { path: "/tasks", heading: /Task 与决定收件箱/ },
      { path: "/settings/providers", heading: /API Key 设置/ },
      { path: "/billing", heading: /账单对账/ },
    ];

    for (const item of routes) {
      await page.goto(opsPath(item.path));
      await expect(page.getByRole("navigation", { name: "主导航" })).toBeVisible({
        timeout: 15_000,
      });
      await expect(page.getByRole("heading", { name: item.heading }).first()).toBeVisible({
        timeout: 15_000,
      });
      const overflow = await page.evaluate(() => ({
        scrollWidth: document.documentElement.scrollWidth,
        innerWidth: window.innerWidth,
      }));
      expect(
        overflow.scrollWidth,
        `Horizontal overflow on mobile ${item.path}: scrollWidth=${overflow.scrollWidth}, innerWidth=${overflow.innerWidth}`,
      ).toBeLessThanOrEqual(overflow.innerWidth + 2);
    }
  });
});
