import { expect, test } from "@playwright/test";

const PROJECT_ID = "22222222-2222-4222-8222-222222222201";

test("visual regression: F3-EN English baselines at 1024x768 (create, workspace, billing)", async ({
  page,
}) => {
  await page.route(`**/api/v1/video-projects/${PROJECT_ID}/events/stream*`, async (route) => {
    await route.fulfill({
      status: 200,
      headers: { "Content-Type": "text/event-stream; charset=utf-8" },
      body: ": keep-alive\n\n",
    });
  });

  const minimalMp4 = Buffer.from(
    "AAAAHGZ0eXBpc29tAAACAGlzb21pc28ybXA0MQAAAHRtb292AAAAbG12aGQAAAAAAAAAAAAAAAAAAAPoAAA6mAABAAABAAAAAAAAAAAAAAAAAQAAAAAAAAAAAAAAAAAAAAEAAAAAAAAAAAAAAAAAAEAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAC",
    "base64",
  );
  await page.route(`**/api/v1/video-projects/${PROJECT_ID}/artifact*`, async (route) => {
    await route.fulfill({
      status: 200,
      contentType: "video/mp4",
      body: minimalMp4,
    });
  });

  const png1x1 = Buffer.from(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+ip1sAAAAASUVORK5CYII=",
    "base64",
  );
  await page.route("**/api/v1/media-assets/*/file*", async (route) => {
    await route.fulfill({ status: 200, contentType: "image/png", body: png1x1 });
  });

  await page.setViewportSize({ width: 1024, height: 768 });
  await page.goto("/create");
  const loginLink = page.getByRole("link", { name: "使用 Sage 账号登录" });
  await expect(loginLink).toBeVisible();
  await loginLink.click();
  await expect(page.getByTestId("create-page")).toBeVisible();
  await expect(page.getByTestId("create-submit-btn")).toBeEnabled();

  // Switch to English via avatar menu, then navigate strictly in-app (locale is in memory).
  await page.locator('button[aria-label*="打开账户菜单"]').first().click();
  const enBtn = page.getByRole("button", { name: "English" });
  await expect(enBtn).toBeVisible();
  await enBtn.click();
  await expect(page.locator("html")).toHaveAttribute("lang", "en-US");
  await expect(page.getByRole("navigation", { name: "Primary navigation" })).toBeVisible();
  await expect(page.getByRole("heading", { level: 1, name: "Create a product video" })).toBeVisible();
  await page.keyboard.press("Escape");
  await page.mouse.move(10, 10);
  await page.waitForLoadState("networkidle");
  await page.evaluate(() => document.fonts.ready);
  await expect(page).toHaveScreenshot("create-en-1024x768.png", { fullPage: true });

  await page
    .getByRole("navigation", { name: "Primary navigation" })
    .getByRole("link", { name: /Credits/ })
    .click();
  await expect(page.getByRole("heading", { level: 1, name: "Credits & Usage" })).toBeVisible();
  await expect(page.getByText("2,480").first()).toBeVisible();
  await expect(page.getByTestId("balance-available-card")).toBeVisible();
  await page.mouse.move(10, 10);
  await page.waitForLoadState("networkidle");
  await page.evaluate(() => document.fonts.ready);
  await expect(page).toHaveScreenshot("billing-en-1024x768.png", { fullPage: true });

  await page
    .getByRole("navigation", { name: "Primary navigation" })
    .getByRole("link", { name: /Projects/ })
    .click();
  await expect(page.getByTestId("project-list-page")).toBeVisible();
  await expect(page.getByRole("heading", { level: 1, name: "Projects" })).toBeVisible();
  const projectLink = page.locator(`a[href="/projects/${PROJECT_ID}"]`).first();
  await expect(projectLink).toBeVisible();
  await projectLink.click();
  await expect(page.getByTestId("project-workspace-page")).toBeVisible();
  await expect(page.getByRole("heading", { level: 1 })).toBeVisible();
  await expect(page.getByRole("list", { name: /gates/i })).toBeVisible();
  await expect(page.getByRole("region", { name: "Background task status" })).toHaveCount(0);
  await page.mouse.move(10, 10);
  await page.waitForLoadState("networkidle");
  await page.evaluate(() => document.fonts.ready);
  await expect(page).toHaveScreenshot("workspace-en-1024x768.png", { fullPage: true });
});
