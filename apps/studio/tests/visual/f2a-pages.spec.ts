import { expect, test } from "@playwright/test";

test("visual regression: F2a pages at 1440x900 and 1024x768", async ({ page }) => {
  await page.setViewportSize({ width: 1440, height: 900 });
  await page.goto("/create");
  await page.getByRole("link", { name: "使用 Sage 账号登录" }).click();
  await expect(page).toHaveURL(/\/create$/);
  await expect(page.getByTestId("create-submit-btn")).toBeEnabled();
  await page.evaluate(() => document.fonts.ready);

  const pages = [
    { name: "create", path: "/create", ready: "create-page" },
    { name: "projects", path: "/projects", ready: "project-list-page" },
    { name: "products", path: "/products", ready: "products-page" },
    {
      name: "product-detail",
      path: "/products/33333333-3333-4333-8333-333333333301",
      ready: "product-detail-page",
    },
  ];

  for (const item of pages) {
    await page.setViewportSize({ width: 1440, height: 900 });
    await page.goto(item.path);
    await expect(page.getByTestId(item.ready)).toBeVisible();
    await page.waitForLoadState("networkidle");
    await page.evaluate(() => document.fonts.ready);
    await expect(page).toHaveScreenshot(`${item.name}-1440x900.png`, { fullPage: true });

    await page.setViewportSize({ width: 1024, height: 768 });
    await expect(page.getByTestId(item.ready)).toBeVisible();
    await page.evaluate(() => document.fonts.ready);
    await expect(page).toHaveScreenshot(`${item.name}-1024x768.png`, { fullPage: true });
  }
});
