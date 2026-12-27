import { expect, test, type APIRequestContext } from "@playwright/test";

import {
  E2E_BILLING_ACCOUNT_ID,
  getE2eAuthHeaders,
  injectAccessToken,
  mintE2eBearerToken,
  opsPath,
} from "./auth";

let AUTH_HEADERS: Record<string, string> = {};

test.beforeAll(async () => {
  AUTH_HEADERS = await getE2eAuthHeaders();
});

test.beforeEach(async () => {
  // Confirmations now render in-page ConfirmDialog modals instead of window.confirm.
});

async function createScriptWithTwoVersions(
  page: import("@playwright/test").Page,
  request: APIRequestContext,
  title: string,
) {
  const createdProduct = await request.post("/api/desktop/v1/products", {
    headers: AUTH_HEADERS,
    data: {
      title,
      description: "First verified pouch feature",
      category_path: [],
      images: [],
      facts: [
        {
          claim_type: "feature",
          claim: "The pouch is resealable",
          value: { text: "The pouch is resealable" },
          evidence_excerpt: "Front packaging note",
        },
        {
          claim_type: "spec",
          claim: "Each pouch holds 300 milliliters",
          value: { text: "Each pouch holds 300 milliliters" },
          evidence_excerpt: "Back label specification",
        },
      ],
    },
  });
  expect(createdProduct.status()).toBe(201);
  const product = (await createdProduct.json()) as {
    product_id: string;
    facts: Array<{ id: string }>;
  };

  for (const fact of product.facts) {
    const confirmed = await request.patch(
      `/api/desktop/v1/products/${product.product_id}/facts/${fact.id}`,
      { headers: AUTH_HEADERS, data: { status: "confirmed" } },
    );
    expect(confirmed.status()).toBe(200);
    const locked = await request.patch(
      `/api/desktop/v1/products/${product.product_id}/facts/${fact.id}`,
      { headers: AUTH_HEADERS, data: { status: "locked" } },
    );
    expect(locked.status()).toBe(200);
  }

  await page.goto(opsPath(`/products/${product.product_id}/generate`));
  const includeButtons = page.getByRole("button", { name: "纳入" });
  await includeButtons.nth(0).click();
  await includeButtons.nth(1).click();
  await page.getByRole("button", { name: "创建生成任务" }).click();
  await expect(page.locator("h1[role='status']")).toHaveText("任务完成", { timeout: 20_000 });
  await page.getByRole("link", { name: "查看脚本" }).click();
  await expect(page.getByRole("heading", { name: "结构化脚本" })).toBeVisible();

  const scriptId = new URL(page.url()).pathname.split("/").at(-1) ?? "";
  expect(scriptId).not.toBe("");

  const scriptRes = await request.get(`/api/desktop/v1/scripts/${scriptId}`, {
    headers: AUTH_HEADERS,
  });
  expect(scriptRes.status()).toBe(200);
  const script = (await scriptRes.json()) as {
    versions: Array<{
      id: string;
      draft: { shots: Array<{ supported_fact_ids: string[] }> };
    }>;
  };
  const v1 = script.versions[0];
  const factIds = product.facts.map((fact) => fact.id);
  const alternateBindings = v1.draft.shots.map((shot, index) => {
    const current = shot.supported_fact_ids[0];
    const next =
      index === 0 ? factIds.find((id) => id !== current) ?? current : current;
    return { shot_index: index, fact_id: next };
  });

  const deriveRes = await request.post(
    `/api/desktop/v1/scripts/${scriptId}/versions/${v1.id}/derive`,
    {
      headers: {
        ...AUTH_HEADERS,
        "Idempotency-Key": `e2e-derive-${Date.now()}`,
      },
      data: { fact_bindings: alternateBindings },
    },
  );
  expect(deriveRes.status()).toBe(201);
  const v2 = (await deriveRes.json()) as { id: string };
  return { scriptId, v1: v1.id, v2: v2.id };
}

test("DoD #3: opens compare from evidence artifacts using control/variant and still supports left/right", async ({
  page,
  request,
}) => {
  await injectAccessToken(page);
  const { scriptId, v1, v2 } = await createScriptWithTwoVersions(
    page,
    request,
    "Compare Flow E2E",
  );

  await page.route("**/api/desktop/v1/tasks/e2e-task-compare/artifacts", async (route) => {
    await route.fulfill({
      status: 200,
      contentType: "application/json",
      body: JSON.stringify({
        schema_version: "sv-evidence-artifacts/v1",
        authority: "postgresql",
        task: {
          task_id: "e2e-task-compare",
          task_revision: 1,
          subject: "E2E Compare Task",
          performance_window: {
            start: "2026-10-01",
            end: "2026-10-08",
            timezone: "America/Los_Angeles",
          },
        },
        run: null,
        graph: {
          state: "unavailable",
          public_code: "RUN_NOT_STARTED",
          nodes: [],
          edges: [],
          limitations: [],
        },
        evidence_planes: [],
        comparison: {
          state: "available",
          public_code: "COMPARISON_AVAILABLE",
          script_ref: scriptId,
          control_version_ref: v1,
          variant_version_ref: v2,
          limitations: [],
        },
        explicit_non_effects: ["does_not_write_postgresql"],
      }),
    });
  });

  await page.goto(opsPath("/tasks/e2e-task-compare/evidence"));
  const compareLink = page.getByRole("link", { name: "打开 Control / Variant 对比" });
  await expect(compareLink).toBeVisible();
  await compareLink.click();

  await expect(page).toHaveURL(
    new RegExp(`${opsPath(`/scripts/${scriptId}/compare`)}\\?control=${v1}&variant=${v2}$`),
  );
  await expect(page.getByRole("heading", { name: "创意对比实验台" })).toBeVisible();
  await expect(page.getByRole("heading", { name: "Control" })).toBeVisible();
  await expect(page.getByRole("heading", { name: "Variant" })).toBeVisible();
  await expect(page.locator(".comparison-difference").first()).toBeVisible();

  await page.goto(opsPath(`/scripts/${scriptId}/compare?left=${v1}&right=${v2}`));
  await expect(page.getByRole("heading", { name: "创意对比实验台" })).toBeVisible();
  await expect(page.locator(".comparison-difference").first()).toBeVisible();
});

test("DoD #4: degrades gracefully without uncaught errors when sessionStorage throws", async ({
  browser,
  baseURL,
  request,
}) => {
  const createdProduct = await request.post("/api/desktop/v1/products", {
    headers: AUTH_HEADERS,
    data: {
      title: "Storage Fault Script E2E",
      description: "The lid snaps shut tightly",
      category_path: [],
      images: [],
      facts: [
        {
          claim_type: "feature",
          claim: "The lid snaps shut tightly",
          value: { text: "The lid snaps shut tightly" },
          evidence_excerpt: "Product manual",
        },
      ],
    },
  });
  expect(createdProduct.status()).toBe(201);
  const product = (await createdProduct.json()) as {
    product_id: string;
    facts: Array<{ id: string }>;
  };
  const confirmed = await request.patch(
    `/api/desktop/v1/products/${product.product_id}/facts/${product.facts[0].id}`,
    { headers: AUTH_HEADERS, data: { status: "confirmed" } },
  );
  expect(confirmed.status()).toBe(200);
  const locked = await request.patch(
    `/api/desktop/v1/products/${product.product_id}/facts/${product.facts[0].id}`,
    { headers: AUTH_HEADERS, data: { status: "locked" } },
  );
  expect(locked.status()).toBe(200);

  const context = await browser.newContext({ baseURL });
  const page = await context.newPage();
  const pageErrors: string[] = [];
  page.on("pageerror", (err) => pageErrors.push(err.message));
  await page.addInitScript(() => {
    Object.defineProperty(window, "sessionStorage", {
      configurable: true,
      get() {
        throw new DOMException("Storage disabled in private context", "SecurityError");
      },
    });
  });

  await page.goto(opsPath(`/products/${product.product_id}/generate`));
  await expect(page.getByText("需要访问凭据才能继续")).toBeVisible();
  await expect(page.getByText(/当前环境无法访问浏览器本地存储/)).toBeVisible();
  await expect(page.getByText(/页面遇到未预期错误/)).toHaveCount(0);

  const bearerToken = await mintE2eBearerToken();
  await page.getByLabel("访问凭据").fill(bearerToken);
  await page.getByLabel("计费账户 UUID").fill(E2E_BILLING_ACCOUNT_ID);
  await page.getByRole("button", { name: "保存并重试" }).click();

  await page.getByRole("button", { name: "纳入" }).click();
  await page.getByRole("button", { name: "创建生成任务" }).click();
  await expect(page.locator("h1[role='status']")).toHaveText("任务完成", { timeout: 20_000 });
  await page.getByRole("link", { name: "查看脚本" }).click();
  await expect(page.getByRole("heading", { name: "结构化脚本" })).toBeVisible();
  await expect(page.getByText(/当前环境无法访问浏览器本地存储/)).toBeVisible();

  await page.getByRole("link", { name: "设置" }).click();
  await expect(page.getByRole("heading", { name: "API Key 设置" })).toBeVisible();
  await expect(page.getByText(/当前环境无法访问浏览器本地存储/)).toBeVisible();

  await page.getByRole("link", { name: "任务中心", exact: true }).click();
  await expect(page.getByRole("heading", { name: "Task 与决定收件箱" })).toBeVisible();
  await expect(page.getByText(/当前环境无法访问浏览器本地存储/)).toBeVisible();

  expect(pageErrors).toEqual([]);
  await context.close();
});

test("DoD #4: renders SettingsPage inside a sandboxed iframe without allow-same-origin", async ({
  page,
  baseURL,
}) => {
  const origin = baseURL ?? "http://127.0.0.1:5173";
  const pageErrors: string[] = [];
  page.on("pageerror", (err) => pageErrors.push(err.message));

  await page.route("**/assets/**", async (route) => {
    const response = await route.fetch();
    const headers = {
      ...response.headers(),
      "access-control-allow-origin": "*",
    };
    await route.fulfill({ response, headers });
  });

  await page.route("**/api/desktop/v1/settings/providers", async (route) => {
    if (route.request().method() === "OPTIONS") {
      await route.fulfill({
        status: 204,
        headers: {
          "access-control-allow-origin": "*",
          "access-control-allow-headers": "*",
          "access-control-allow-methods": "GET, OPTIONS",
        },
      });
      return;
    }
    const response = await route.fetch();
    const headers = {
      ...response.headers(),
      "access-control-allow-origin": "*",
      "access-control-allow-headers": "*",
    };
    await route.fulfill({ response, headers });
  });

  await page.route(`${origin}${opsPath("/settings/providers")}`, async (route) => {
    const response = await route.fetch();
    const headers = { ...response.headers() };
    delete headers["x-frame-options"];
    headers["content-security-policy"] = `frame-ancestors 'self' ${origin}`;
    await route.fulfill({ response, headers });
  });

  await page.route(`${origin}/__e2e-sandbox-host`, async (route) => {
    await route.fulfill({
      status: 200,
      contentType: "text/html; charset=utf-8",
      body: `<!doctype html><html><body><iframe id="sandboxed" sandbox="allow-scripts" src="${origin}${opsPath("/settings/providers")}" style="width:1200px;height:800px;border:0"></iframe></body></html>`,
    });
  });

  await page.goto(`${origin}/__e2e-sandbox-host`);
  const frame = page.frameLocator("#sandboxed");
  await expect(frame.getByText("需要访问凭据才能继续")).toBeVisible({
    timeout: 15_000,
  });
  await expect(frame.getByText(/当前环境无法访问浏览器本地存储/)).toBeVisible();
  const bearerToken = await mintE2eBearerToken();
  await frame.getByLabel("访问凭据").fill(bearerToken);
  await frame.getByLabel("计费账户 UUID").fill(E2E_BILLING_ACCOUNT_ID);
  await frame.getByRole("button", { name: "保存并重试" }).click();
  await expect(frame.getByRole("heading", { name: "API Key 设置" })).toBeVisible({
    timeout: 15_000,
  });
  expect(pageErrors).toEqual([]);
});

test("DoD #7: creates regular facts, confirms to enable generation, and replaces a locked fact", async ({
  page,
  request,
}) => {
  await injectAccessToken(page);
  const createdProduct = await request.post("/api/desktop/v1/products", {
    headers: AUTH_HEADERS,
    data: {
      title: "Manual Fact Lifecycle E2E",
      description: null,
      category_path: [],
      images: [],
      facts: [],
    },
  });
  expect(createdProduct.status()).toBe(201);
  const { product_id: productId } = (await createdProduct.json()) as {
    product_id: string;
  };

  await page.goto(opsPath(`/products/${productId}`));
  const disabledGenerate = page.getByRole("button", { name: "生成脚本" });
  await expect(disabledGenerate).toBeDisabled();
  await expect(page.getByText(/尚无已确认或已锁定的事实/)).toBeVisible();

  await page.getByLabel("事实声明").fill("BPA-free silicone material");
  await page.getByLabel("证据摘录", { exact: true }).fill("Certificate excerpt line 1");
  await page.getByRole("button", { name: "添加常规事实" }).click();
  await expect(page.getByText("BPA-free silicone material")).toBeVisible();

  await page.getByLabel("事实声明").fill("Compact 300ml travel size");
  await page.getByLabel("证据摘录", { exact: true }).fill("Spec sheet dimension table");
  await page.getByRole("button", { name: "添加常规事实" }).click();
  await expect(page.getByText("Compact 300ml travel size")).toBeVisible();

  await expect(page.getByRole("button", { name: "生成脚本" })).toBeDisabled();
  await page.getByRole("button", { name: "确认" }).first().click();

  const generateLink = page.getByRole("link", { name: "生成脚本" });
  await expect(generateLink).toBeVisible();
  await generateLink.click();
  await expect(page).toHaveURL(new RegExp(`${opsPath(`/products/${productId}/generate`)}$`));

  await page.goto(opsPath(`/products/${productId}`));
  await page.getByRole("button", { name: "锁定" }).first().click();
  await page.getByRole("dialog").getByRole("button", { name: "确定锁定" }).click();
  await expect(page.getByText("已锁定", { exact: true }).first()).toBeVisible();

  await page.getByRole("button", { name: "基于此条创建替代事实" }).click();
  await page.getByLabel("事实声明").fill("Food-grade silicone material");
  await page.getByRole("button", { name: "提交替代事实" }).click();

  await expect(page.getByText("Food-grade silicone material")).toBeVisible();
  await expect(page.getByText("BPA-free silicone material")).toBeVisible();
});

test("DoD #9: blocks S3 creation without motion_video_url in UI and returns 422 from API", async ({
  page,
  request,
}) => {
  const createdProduct = await request.post("/api/desktop/v1/products", {
    headers: AUTH_HEADERS,
    data: {
      title: "S3 Fact Bound Warmer",
      description: "Warmer for S3 E2E",
      facts: [
        {
          claim_type: "feature",
          claim: "Heats milk evenly",
          value: { feature: "even_heating" },
          evidence_excerpt: "Manual spec",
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
  const confirmed = await request.patch(
    `/api/desktop/v1/products/${product.product_id}/facts/${product.facts[0].id}`,
    { headers: AUTH_HEADERS, data: { status: "confirmed" } },
  );
  expect(confirmed.status()).toBe(200);

  await injectAccessToken(page);
  await page.goto(opsPath("/s3"));
  await page.getByLabel("项目标题").fill("S3 Motion Guard E2E");
  await page.getByLabel("要植入的商品").fill("Bottle warmer");
  await page.getByLabel("网红名称").fill("Creator");
  await page.getByLabel("商品链接").fill("https://example.com/product");
  await page.getByLabel("行动引导文案").fill("Shop now");
  await page.getByLabel("关联商品").selectOption(product.product_id);
  await page.getByLabel("已确认事实快照").selectOption(product.snapshot.id);

  await expect(
    page.getByText(/当前 S3 主模型需要动作参考视频/),
  ).toBeVisible();
  await expect(page.getByRole("button", { name: "创建项目" })).toBeDisabled();

  const direct = await request.post("/api/desktop/v1/video-projects", {
    headers: AUTH_HEADERS,
    data: {
      scene_key: "influencer_remix",
      title: "Direct API Missing Motion",
      product_id: product.product_id,
      fact_snapshot_id: product.snapshot.id,
      brief: {
        product_to_feature: "Bottle warmer",
        influencer_name: "Creator",
        product_url: "https://example.com/product",
        cta_text: "Shop now",
      },
    },
  });
  expect(direct.status()).toBe(422);
  const problem = (await direct.json()) as {
    error: { code: string; reason_code: string };
    request_id: string;
  };
  expect(problem.error.reason_code).toBe("MOTION_INPUT_REQUIRED");
  expect(problem.request_id).toBeTruthy();

  const privateMotion = await request.post("/api/desktop/v1/video-projects", {
    headers: AUTH_HEADERS,
    data: {
      scene_key: "influencer_remix",
      title: "Direct API Private Motion",
      product_id: product.product_id,
      fact_snapshot_id: product.snapshot.id,
      brief: {
        product_to_feature: "Bottle warmer",
        influencer_name: "Creator",
        product_url: "https://example.com/product",
        cta_text: "Shop now",
        motion_video_url: "https://127.0.0.1/motion.mp4",
      },
    },
  });
  expect(privateMotion.status()).toBe(422);
  const privateProblem = (await privateMotion.json()) as {
    error: { code: string; reason_code: string };
    request_id: string;
  };
  expect(privateProblem.error.reason_code).toBe("MOTION_URL_INVALID");
  expect(privateProblem.request_id).toBeTruthy();

  // Public IPv4 literal avoids any real DNS lookup while passing M1-2 SSRF validation.
  await page.getByLabel(/动作参考视频 URL/).fill("https://93.184.216.34/motion.mp4");
  await expect(page.getByRole("button", { name: "创建项目" })).toBeEnabled();
  await page.getByRole("button", { name: "创建项目" }).click();
  await expect(page.getByRole("heading", { name: "S3 Motion Guard E2E" })).toBeVisible();
});
