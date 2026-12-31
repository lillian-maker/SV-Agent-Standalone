import { expect, test } from "@playwright/test";

import { createFakeHostServer } from "../embed/fake-host-server.mjs";

const CTX = {
  tenant_id: "11111111-1111-4111-8111-111111111101",
  scope_id: "scope-visual-demo",
  matter_id: "MAT-VIS-2026-01",
  case_id: "CASE-VIS-01",
  metric_version: "v1.4",
};

test("visual regression: controlled embed onboarding at 1440x900 and 1024x768", async ({
  page,
  baseURL,
}) => {
  const host = await createFakeHostServer({ port: 0, host: "127.0.0.1" });
  try {
    const studioOrigin = new URL(baseURL ?? "http://127.0.0.1:15275").origin;
    await page.route("**/embed-config.json", async (route) => {
      await route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify({ allowed_frame_ancestors: [host.origin] }),
      });
    });

    await page.setViewportSize({ width: 1440, height: 900 });
    await page.goto(
      `${host.url}/?target_origin=${encodeURIComponent(studioOrigin)}` +
        `&embed_path=/embed-studio&autolaunch=1` +
        `&tenant_id=${encodeURIComponent(CTX.tenant_id)}` +
        `&scope_id=${encodeURIComponent(CTX.scope_id)}` +
        `&matter_id=${encodeURIComponent(CTX.matter_id)}` +
        `&case_id=${encodeURIComponent(CTX.case_id)}` +
        `&metric_version=${encodeURIComponent(CTX.metric_version)}`,
    );

    const frame = page.frameLocator("#studio-frame");
    await expect(frame.getByTestId("embed-onboarding-card")).toBeVisible();
    await page.evaluate(() => document.fonts.ready);
    await expect(page.locator("#studio-frame")).toHaveScreenshot("embed-onboarding-1440x900.png");

    await page.setViewportSize({ width: 1024, height: 768 });
    await page.evaluate(() => document.fonts.ready);
    await expect(page.locator("#studio-frame")).toHaveScreenshot("embed-onboarding-1024x768.png");
  } finally {
    await host.close();
  }
});
