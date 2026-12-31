import { expect, test } from "@playwright/test";

test.describe("F3 visual regression", () => {
  test("assets, billing, account, and about pages at 1440x900 and 1024x768", async ({ page }) => {
    await page.setViewportSize({ width: 1440, height: 900 });
    await page.goto("/assets");
    await page.getByRole("link", { name: "使用 Sage 账号登录" }).click();
    await expect(page).toHaveURL(/\/assets$/);
    await expect(page.getByRole("heading", { level: 1, name: "资产库" })).toBeVisible();
    await expect(page.getByText("Northwind 随行杯 15秒成片", { exact: true })).toBeVisible();
    await page.waitForLoadState("networkidle");
    await page.evaluate(() => document.fonts.ready);
    await expect(page).toHaveScreenshot("assets-1440x900.png", { fullPage: true });

    await page.setViewportSize({ width: 1024, height: 768 });
    await page.waitForLoadState("networkidle");
    await page.evaluate(() => document.fonts.ready);
    await expect(page).toHaveScreenshot("assets-1024x768.png", { fullPage: true });

    await page.setViewportSize({ width: 1440, height: 900 });
    await page.goto("/billing");
    await expect(page.getByRole("heading", { level: 1, name: "用量与点数" })).toBeVisible();
    await expect(page.getByText("2,480").first()).toBeVisible();
    await expect(page.getByTestId("balance-available-card")).toBeVisible();
    await page.waitForLoadState("networkidle");
    await page.evaluate(() => document.fonts.ready);
    await expect(page).toHaveScreenshot("billing-1440x900.png", { fullPage: true });

    await page.setViewportSize({ width: 1024, height: 768 });
    await page.waitForLoadState("networkidle");
    await page.evaluate(() => document.fonts.ready);
    await expect(page).toHaveScreenshot("billing-1024x768.png", { fullPage: true });

    await page.setViewportSize({ width: 1440, height: 900 });
    await page.goto("/account");
    await expect(page.getByRole("heading", { name: "账户" })).toBeVisible();
    await expect(page.getByText("Northwind Home").first()).toBeVisible();
    await page.waitForLoadState("networkidle");
    await page.evaluate(() => document.fonts.ready);
    await expect(page).toHaveScreenshot("account-1440x900.png", { fullPage: true });

    await page.setViewportSize({ width: 1024, height: 768 });
    await page.waitForLoadState("networkidle");
    await page.evaluate(() => document.fonts.ready);
    await expect(page).toHaveScreenshot("account-1024x768.png", { fullPage: true });

    await page.setViewportSize({ width: 1440, height: 900 });
    await page.goto("/account/about");
    await expect(page.getByRole("heading", { name: "关于与帮助" })).toBeVisible();
    await page.waitForLoadState("networkidle");
    await page.evaluate(() => document.fonts.ready);
    await expect(page).toHaveScreenshot("system-about-1440x900.png", { fullPage: true });

    await page.setViewportSize({ width: 1024, height: 768 });
    await page.waitForLoadState("networkidle");
    await page.evaluate(() => document.fonts.ready);
    await expect(page).toHaveScreenshot("system-about-1024x768.png", { fullPage: true });
  });
});
