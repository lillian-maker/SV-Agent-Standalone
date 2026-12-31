import { expect, test } from "@playwright/test";

const devBaseURL = process.env.STUDIO_VISUAL_DEV_BASE_URL ?? "http://127.0.0.1:15276";

test("visual regression: shell at 1440x900 and 1024x768", async ({ page }) => {
  await page.setViewportSize({ width: 1440, height: 900 });
  await page.goto("/create");
  await page.getByRole("link", { name: "使用 Sage 账号登录" }).click();
  await expect(page).toHaveURL(/\/create$/);
  await expect(page.locator("aside")).toBeVisible();
  await expect(page.getByTestId("create-page")).toBeVisible();
  await expect(page.getByRole("navigation", { name: "主导航" }).getByRole("link", { name: /用量与点数/ })).toBeVisible();
  await page.evaluate(() => document.fonts.ready);
  await expect(page).toHaveScreenshot("shell-1440x900.png");

  await page.setViewportSize({ width: 1024, height: 768 });
  await expect(page.getByTestId("studio-topbar-narrow")).toBeVisible();
  await page.evaluate(() => document.fonts.ready);
  await expect(page).toHaveScreenshot("shell-1024x768.png");
});

test("visual regression: component showcase at 1440x900 and 1024x768", async ({ page }) => {
  await page.setViewportSize({ width: 1440, height: 900 });
  await page.goto(`${devBaseURL}/dev/components`);
  await expect(page.getByTestId("studio-component-showcase")).toBeVisible();
  await expect(page.getByTestId("showcase-buttons").locator("button[disabled]").first()).toBeDisabled();
  await expect(page.getByTestId("showcase-checkbox").getByRole("checkbox").first()).toBeVisible();
  await expect(page.getByTestId("showcase-badges")).toContainText("已完成");
  await expect(page.getByTestId("showcase-taskbar")).toContainText("第 2 个镜头被合规拦截");
  await page.evaluate(() => document.fonts.ready);
  await expect(page).toHaveScreenshot("showcase-1440x900.png", { fullPage: true });

  await page.setViewportSize({ width: 1024, height: 768 });
  await page.evaluate(() => document.fonts.ready);
  await expect(page).toHaveScreenshot("showcase-1024x768.png", { fullPage: true });
});
