import { expect, test } from "@playwright/test";

const PROJECT_ID = "22222222-2222-4222-8222-222222222201";

test("visual regression: project workspace at 1440x900 and 1024x768", async ({ page }) => {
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

  await page.route("**/api/v1/media-assets/*/file*", async (route) => {
    // 1x1 transparent PNG prevents broken image noise in headless screenshots.
    const png1x1 = Buffer.from(
      "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+ip1sAAAAASUVORK5CYII=",
      "base64",
    );
    await route.fulfill({ status: 200, contentType: "image/png", body: png1x1 });
  });

  await page.setViewportSize({ width: 1440, height: 900 });
  await page.goto(`/projects/${PROJECT_ID}`);
  await page.getByRole("link", { name: "使用 Sage 账号登录" }).click();
  await expect(page).toHaveURL(new RegExp(`/projects/${PROJECT_ID}$`));
  await expect(page.getByTestId("project-workspace-page")).toBeVisible();
  await expect(page.getByRole("list", { name: "四道人工闸门进度" })).toBeVisible();
  await expect(page.getByRole("region", { name: "后台任务状态" })).toHaveCount(0);
  await page.evaluate(() => document.fonts.ready);
  await expect(page).toHaveScreenshot("workspace-1440x900.png", { fullPage: true });

  await page.setViewportSize({ width: 1024, height: 768 });
  await page.evaluate(() => document.fonts.ready);
  await expect(page).toHaveScreenshot("workspace-1024x768.png", { fullPage: true });
});
