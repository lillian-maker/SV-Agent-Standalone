import { expect, test } from "./fixtures";

test("route render error keeps sidebar visible, resets on navigation, and does not stick on goBack", async ({
  page,
}) => {
  await page.setViewportSize({ width: 1440, height: 900 });
  await page.goto("/projects");
  await expect(page.getByRole("link", { name: "使用 Sage 账号登录" })).toBeVisible();
  await page.getByRole("link", { name: "使用 Sage 账号登录" }).click();
  await expect(page).toHaveURL(/\/projects$/);
  await expect(page.getByTestId("project-list-page")).toBeVisible();

  // Inject malformed API data so BillingPage throws synchronously during render (no prod code change).
  await page.route("**/api/v1/credits/projects-usage*", async (route) => {
    await route.fulfill({
      status: 200,
      contentType: "application/json",
      body: JSON.stringify({ items: [null], next_cursor: null, has_more: false }),
    });
  });

  const nav = page.getByRole("navigation", { name: "主导航" });
  await nav.getByRole("link", { name: /用量与点数/ }).click();
  await expect(page).toHaveURL(/\/billing$/);

  const alert = page.getByRole("alert");
  await expect(alert).toBeVisible();
  await expect(alert.getByRole("heading", { name: "页面渲染出现问题" })).toBeVisible();
  await expect(nav).toBeVisible();
  await expect(page.locator("main")).toHaveCount(1);

  // Clicking another sidebar menu resets the boundary and renders normally.
  await nav.getByRole("link", { name: /商品/ }).click();
  await expect(page).toHaveURL(/\/products$/);
  await expect(page.getByTestId("products-page")).toBeVisible();
  await expect(page.getByRole("alert")).toHaveCount(0);

  // Re-trigger the error, then verify browser Back resets cleanly to /products instead of sticking.
  await nav.getByRole("link", { name: /用量与点数/ }).click();
  await expect(page).toHaveURL(/\/billing$/);
  await expect(page.getByRole("alert").getByRole("heading", { name: "页面渲染出现问题" })).toBeVisible();
  await expect(nav).toBeVisible();

  await page.goBack();
  await expect(page).toHaveURL(/\/products$/);
  await expect(page.getByTestId("products-page")).toBeVisible();
  await expect(page.getByRole("alert")).toHaveCount(0);
});
