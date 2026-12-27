import { expect, test } from "@playwright/test";

import { getE2eAuthHeaders, injectAccessToken, opsPath } from "./auth";

let AUTH_HEADERS: Record<string, string> = {};

test.beforeAll(async () => {
  AUTH_HEADERS = await getE2eAuthHeaders();
});

test("M2-7: confirms fact, enforces binding on S1, allows FAST exempt, and blocks degraded run-next", async ({
  page,
  request,
}) => {
  await injectAccessToken(page);

  // 1. Seed a product with a proposed fact via API, then confirm it in the UI.
  const createdProduct = await request.post("/api/desktop/v1/products", {
    headers: AUTH_HEADERS,
    data: {
      title: "M2-7 E2E Kettle",
      description: "Fast electric kettle",
      facts: [
        {
          claim_type: "feature",
          claim: "Boils water in 90 seconds",
          value: { seconds: 90 },
          evidence_excerpt: "Spec sheet line 1",
        },
      ],
    },
  });
  expect(createdProduct.status()).toBe(201);
  const product = (await createdProduct.json()) as {
    product_id: string;
    snapshot: { id: string };
    facts: Array<{ id: string }>;
  };

  await page.goto(opsPath(`/products/${product.product_id}`));
  await page.getByRole("button", { name: "确认" }).first().click();
  await expect(page.getByText("已确认", { exact: true }).first()).toBeVisible();

  // 2. Direct unbound S1 API creation is rejected with 422 FACT_BINDING_REQUIRED.
  const unboundApi = await request.post("/api/desktop/v1/video-projects", {
    headers: AUTH_HEADERS,
    data: {
      scene_key: "product_direct",
      title: "Unbound S1 API",
      brief: {
        product_name: "M2-7 E2E Kettle",
        selling_points: ["Boils water in 90 seconds"],
        usage_scene: "morning tea",
        tone: "calm",
      },
    },
  });
  expect(unboundApi.status()).toBe(422);
  const unboundBody = (await unboundApi.json()) as {
    error: { code: string; reason_code: string };
    request_id: string;
  };
  expect(unboundBody.error.code).toBe("INVALID_REQUEST");
  expect(unboundBody.error.reason_code).toBe("FACT_BINDING_REQUIRED");
  expect(unboundBody.request_id).toBeTruthy();

  // 3. UI enforces binding on S1 before enabling submit, then creates bound project.
  await page.goto(opsPath("/s1"));
  await page.getByLabel("项目标题").fill("M2-7 Bound S1 E2E");
  await page.getByLabel("商品名称").fill("M2-7 E2E Kettle");
  await page.getByLabel("核心卖点").fill("Boils water in 90 seconds");
  await page.getByLabel("使用场景").fill("morning tea");
  await page.getByLabel("语气").fill("calm");
  await expect(page.getByRole("button", { name: "创建项目" })).toBeDisabled();

  await page.getByLabel("关联商品").selectOption(product.product_id);
  await page.getByLabel("已确认事实快照").selectOption(product.snapshot.id);
  await expect(page.getByRole("button", { name: "创建项目" })).toBeEnabled();
  await page.getByRole("button", { name: "创建项目" }).click();

  await expect(
    page.getByRole("heading", { name: "M2-7 Bound S1 E2E" }),
  ).toBeVisible();
  await expect(page.getByText("已绑定商品事实快照")).toBeVisible();
  await expect(
    page.getByRole("link", { name: "查看并确认商品事实" }),
  ).toHaveAttribute("href", opsPath(`/products/${product.product_id}`));

  const projectUrl = page.url();
  const projectId = projectUrl.split("/").pop() ?? "";

  // 4. FAST exempt scene can still be created without binding.
  const exemptFast = await request.post("/api/desktop/v1/video-projects", {
    headers: AUTH_HEADERS,
    data: {
      scene_key: "fast_mode",
      title: "M2-7 Exempt FAST",
      brief: { prompt: "Minimal kitchen sunlight" },
    },
  });
  expect(exemptFast.status()).toBe(201);
  expect(
    ((await exemptFast.json()) as { fact_binding_mode: string })
      .fact_binding_mode,
  ).toBe("exempt");

  // 5. Downgrading the bound fact blocks run-next with 409 FACT_STATE_DEGRADED.
  const downgrade = await request.patch(
    `/api/desktop/v1/products/${product.product_id}/facts/${product.facts[0].id}`,
    { headers: AUTH_HEADERS, data: { status: "rejected" } },
  );
  expect(downgrade.status()).toBe(200);

  const blockedRun = await request.post(
    `/api/desktop/v1/video-projects/${projectId}/run-next`,
    { headers: AUTH_HEADERS },
  );
  expect(blockedRun.status()).toBe(409);
  const blockedBody = (await blockedRun.json()) as {
    error: { code: string; reason_code: string };
    request_id: string;
  };
  expect(blockedBody.error.code).toBe("RUN_NOT_RETRYABLE");
  expect(blockedBody.error.reason_code).toBe("FACT_STATE_DEGRADED");
  expect(blockedBody.request_id).toBeTruthy();
});
