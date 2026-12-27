import { expect, test } from "@playwright/test";

import { E2E_BILLING_ACCOUNT_ID, mintE2eBearerToken, opsPath } from "./auth";

test("prompts in Chinese on 401 and recovers after entering local Bearer token", async ({
  page,
}) => {
  const apiUrls: string[] = [];
  page.on("request", (req) => {
    const pathname = new URL(req.url()).pathname;
    if (pathname.includes("/api/")) {
      apiUrls.push(pathname);
    }
  });
  const token = await mintE2eBearerToken();
  await page.goto(opsPath("/products"));

  await expect(page.getByText("需要访问凭据才能继续")).toBeVisible();
  await page.getByLabel("访问凭据").fill(token);
  await page.getByLabel("计费账户 UUID").fill(E2E_BILLING_ACCOUNT_ID);
  await page.getByRole("button", { name: "保存并重试" }).click();

  await expect(page.getByText("需要访问凭据才能继续")).toBeHidden();
  await expect(page.getByRole("heading", { name: "商品事实" })).toBeVisible();
  expect(apiUrls.some((p) => p.startsWith("/api/desktop/v1/"))).toBe(true);
  expect(apiUrls.filter((p) => p.startsWith("/ops/api/"))).toEqual([]);
});
