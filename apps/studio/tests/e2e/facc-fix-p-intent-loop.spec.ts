import { expect, test, type Page } from "./fixtures";

async function loginMock(page: Page, returnTo: string) {
  await page.goto(`/api/v1/auth/login?return_to=${encodeURIComponent(returnTo)}`);
  await page.waitForURL((url) => url.pathname.startsWith("/"));
}

test.describe("FACC-FIX-P one-sentence intent loop", () => {
  test("confirm selling points -> generate storyboard -> preview drawer fact jump -> approve into shot workspace", async ({
    page,
  }) => {
    const productId = "33333333-3333-4333-8333-333333333301";
    await loginMock(page, `/products/${productId}`);
    await expect(page.getByTestId("product-detail-page")).toBeVisible();

    const genBtn = page.getByTestId("btn-generate-storyboard");
    await expect(genBtn).toBeVisible();
    if (await genBtn.isDisabled()) {
      const confirmBtn = page.getByRole("button", { name: /^确认$|^Confirm$/ }).first();
      await confirmBtn.click();
    }
    await expect(genBtn).toBeEnabled();
    await genBtn.click();

    const dialog = page.getByRole("dialog");
    await expect(dialog).toBeVisible();
    await dialog.getByRole("button", { name: /开始生成|Start generating/ }).click();

    await page.waitForURL(/\/projects\/draft-/);
    const reviewSection = page.getByTestId("storyboard-review-section");
    await expect(reviewSection).toBeVisible({ timeout: 10_000 });
    await expect(page.getByTestId("storyboard-preview-card-1")).toBeVisible();

    // A5 fidelity assertions on draft review page
    await expect(page.locator("body")).not.toContainText("undefined");
    await expect(page.locator("body")).not.toContainText(/连接短暂中断|Connection interrupted/);
    await expect(page.locator("video")).toHaveCount(0);
    await expect(page.locator("body")).not.toContainText(/成片预览与技术评审|Final video & Quality check/);
    await expect(page.locator("body")).toContainText(/已结算 0|Settled 0/);

    // Open read-only preview drawer and verify #fact- jump link.
    await page.getByTestId("btn-open-preview-shot-1").click();
    const drawer = page.getByTestId("storyboard-preview-drawer");
    await expect(drawer).toBeVisible();
    const factLink = drawer.locator('a[href*="#fact-"]').first();
    await expect(factLink).toBeVisible();
    await page.keyboard.press("Escape");
    await expect(drawer).toBeHidden();

    // Approve & promote into bound project with expanded shots.
    await page.getByTestId("btn-approve-storyboard").click();
    await page.waitForURL(/\/projects\/proj-/);
    await expect(page.getByTestId("storyboard-scroll-strip")).toBeVisible({ timeout: 10_000 });

    // A5 fidelity assertions on promoted shot workspace
    await expect(page.locator("body")).not.toContainText("undefined");
    await expect(page.locator("body")).not.toContainText(/连接短暂中断|Connection interrupted/);
    await expect(page.locator("video")).toHaveCount(0);
    await expect(page.getByTestId("storyboard-scroll-strip")).toContainText("v0");
  });

  test("rejecting a bound fact after generation shows stale banner and disables approve", async ({
    page,
  }) => {
    const productId = "33333333-3333-4333-8333-333333333301";
    await loginMock(page, `/products/${productId}`);
    await expect(page.getByTestId("product-detail-page")).toBeVisible();

    const genBtn = page.getByTestId("btn-generate-storyboard");
    if (await genBtn.isDisabled()) {
      await page.getByRole("button", { name: /^确认$|^Confirm$/ }).first().click();
    }
    await expect(genBtn).toBeEnabled();
    await genBtn.click();
    await page.getByRole("dialog").getByRole("button", { name: /开始生成|Start generating/ }).click();
    await page.waitForURL(/\/projects\/draft-/);
    await expect(page.getByTestId("storyboard-review-section")).toBeVisible({ timeout: 10_000 });
    const draftUrl = page.url();

    // Navigate via fact jump link to product page and reject the bound fact.
    await page.getByTestId("btn-open-preview-shot-1").click();
    const factLink = page
      .getByTestId("storyboard-preview-drawer")
      .locator('a[href*="#fact-"]')
      .first();
    await factLink.click();
    await expect(page.getByTestId("product-detail-page")).toBeVisible();

    const rejectBtn = page.getByRole("button", { name: /^驳回$|^Reject$/ }).first();
    if (await rejectBtn.isVisible()) {
      await rejectBtn.click();
      const confirmReject = page.getByRole("dialog").getByRole("button", { name: /驳回|Reject/ });
      if (await confirmReject.isVisible().catch(() => false)) {
        await confirmReject.click();
      }
    }

    await page.goto(draftUrl);
    await expect(page.getByTestId("storyboard-review-section")).toBeVisible({ timeout: 10_000 });
    await expect(page.getByTestId("storyboard-stale-banner")).toBeVisible();
    await expect(page.getByTestId("btn-approve-storyboard")).toBeDisabled();
  });
});
