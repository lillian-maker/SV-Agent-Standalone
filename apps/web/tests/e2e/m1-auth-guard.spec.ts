import { expect, test } from "@playwright/test";

import { E2E_ACCESS_TOKEN } from "./auth";

test("prompts in Chinese on 401 and recovers after entering local access token", async ({
  page,
}) => {
  await page.goto("/products");

  await expect(page.getByText("需要访问凭据才能继续")).toBeVisible();
  await page.getByLabel("访问凭据").fill(E2E_ACCESS_TOKEN);
  await page.getByRole("button", { name: "保存并重试" }).click();

  await expect(page.getByText("需要访问凭据才能继续")).toBeHidden();
  await expect(page.getByRole("heading", { name: "商品事实" })).toBeVisible();
});
