import { expect, test } from "./fixtures";

test("lazy route chunk 404 renders friendly retryable ErrorBoundary and recovers on retry", async ({
  page,
}) => {
  await page.setViewportSize({ width: 1440, height: 900 });
  await page.goto("/create");
  await page.getByRole("link", { name: "使用 Sage 账号登录" }).click();
  await expect(page).toHaveURL(/\/create$/);
  await expect(page.getByTestId("create-page")).toBeVisible();

  let intercepted = false;
  await page.route("**/_studio/BillingPage-*.js", async (route) => {
    intercepted = true;
    await route.fulfill({
      status: 404,
      contentType: "text/plain",
      body: "Chunk not found",
    });
  });

  const nav = page.getByRole("navigation", { name: "主导航" });
  await nav.getByRole("link", { name: /用量与点数/ }).click();

  await expect.poll(() => intercepted).toBe(true);
  const alert = page.getByRole("alert");
  await expect(alert).toBeVisible();
  await expect(alert.getByRole("heading", { name: "页面渲染出现问题" })).toBeVisible();

  await page.unroute("**/_studio/BillingPage-*.js");
  await alert.getByRole("button", { name: "重试" }).click();
  await expect(page).toHaveURL(/\/billing$/);
  await expect(page.getByRole("heading", { level: 1, name: "用量与点数" })).toBeVisible();
  await expect(page.getByText("2,480").first()).toBeVisible();
});
