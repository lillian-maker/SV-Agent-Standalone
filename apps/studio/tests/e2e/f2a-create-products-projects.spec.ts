import { createRequire } from "node:module";
import { expect, test, type Page } from "./fixtures";

const require = createRequire(import.meta.url);
const axeSource: string = require("axe-core").source;

async function assertZeroAxeViolations(page: Page) {
  await page.evaluate(axeSource);
  const violations = await page.evaluate(async () => {
    const win = window as unknown as {
      axe: { run: () => Promise<{ violations: Array<{ id: string; impact?: string }> }> };
    };
    const res = await win.axe.run();
    return res.violations;
  });
  expect(violations).toEqual([]);
}

async function assertCleanBrowserStorage(page: Page) {
  const findings = await page.evaluate(async () => {
    const tokenKeyRe = /token|bearer|jwt|secret|session|cookie|auth|csrf/i;
    const issues: string[] = [];

    for (let i = 0; i < window.localStorage.length; i += 1) {
      const k = window.localStorage.key(i) ?? "";
      const v = window.localStorage.getItem(k) ?? "";
      if (tokenKeyRe.test(k) || tokenKeyRe.test(v)) {
        issues.push(`localStorage:${k}`);
      }
    }
    for (let i = 0; i < window.sessionStorage.length; i += 1) {
      const k = window.sessionStorage.key(i) ?? "";
      const v = window.sessionStorage.getItem(k) ?? "";
      if (tokenKeyRe.test(k) || tokenKeyRe.test(v)) {
        issues.push(`sessionStorage:${k}`);
      }
    }
    if (typeof window.indexedDB?.databases === "function") {
      const dbs = await window.indexedDB.databases();
      for (const db of dbs) {
        if (db.name && tokenKeyRe.test(db.name)) {
          issues.push(`indexedDB:${db.name}`);
        }
      }
    }
    if (document.cookie.trim().length > 0) {
      issues.push(`document.cookie:${document.cookie}`);
    }
    return issues;
  });
  expect(findings).toEqual([]);
}

async function assertRedlines(page: Page) {
  const metrics = await page.evaluate(() => ({
    overflow: document.documentElement.scrollWidth > window.innerWidth,
    scrollWidth: document.documentElement.scrollWidth,
    innerWidth: window.innerWidth,
    nativeControls: document.querySelectorAll('select, input[type="checkbox"], input[type="radio"]').length,
    reservedText: /敬请期待|Coming Soon|爆款复刻|批量任务|参考视频|Reference video|Reference Remake|Batch Runs/i.test(
      document.body.innerText,
    ),
  }));
  expect(metrics.overflow, `horizontal overflow: ${metrics.scrollWidth} > ${metrics.innerWidth}`).toBe(false);
  expect(metrics.nativeControls).toBe(0);
  expect(metrics.reservedText).toBe(false);
  await assertZeroAxeViolations(page);
}

async function signInTo(page: Page, path: string) {
  await page.goto(path);
  const loginLink = page.getByRole("link", { name: "使用 Sage 账号登录" });
  await expect(loginLink).toBeVisible();
  await loginLink.click();
  await expect(page).toHaveURL(new RegExp(path.replace(/[.*+?^${}()|[\]\\]/g, "\\$&")));
}

test("F2a dual-viewport redlines across /create, /projects, /products, and /products/:productId", async ({
  page,
}) => {
  const forbiddenRequests: string[] = [];
  const authHeaderRequests: string[] = [];
  const consoleErrors: string[] = [];
  const pageErrors: string[] = [];
  let expectAuthProbes = true;

  page.on("request", (req) => {
    const url = req.url();
    if (url.includes("/api/desktop/v1") || url.includes("/mcp/v1")) {
      forbiddenRequests.push(url);
    }
    if ("authorization" in req.headers()) {
      authHeaderRequests.push(url);
    }
  });
  page.on("console", (msg) => {
    if (msg.type() !== "error") return;
    const text = msg.text();
    if (
      expectAuthProbes &&
      text === "Failed to load resource: the server responded with a status of 401 (Unauthorized)"
    ) {
      return;
    }
    // Synthetic mock server returns non-image bytes for /media-assets/*/file & /uploads/*/file
    if (text.includes("Failed to load resource") && text.includes("/file")) {
      return;
    }
    consoleErrors.push(text);
  });
  page.on("pageerror", (err) => pageErrors.push(String(err)));

  await page.setViewportSize({ width: 1440, height: 900 });
  await signInTo(page, "/create");
  await expect(page.getByTestId("create-page")).toBeVisible();
  await expect(page.getByTestId("create-submit-btn")).toBeEnabled();
  expectAuthProbes = false;

  const routes = [
    { path: "/create", ready: "create-page" },
    { path: "/projects", ready: "project-list-page" },
    { path: "/products", ready: "products-page" },
    { path: "/products/33333333-3333-4333-8333-333333333301", ready: "product-detail-page" },
  ];

  for (const r of routes) {
    await page.setViewportSize({ width: 1440, height: 900 });
    await page.goto(r.path);
    await expect(page.getByTestId(r.ready)).toBeVisible();
    await page.waitForLoadState("networkidle");
    await assertRedlines(page);
    await assertCleanBrowserStorage(page);

    await page.setViewportSize({ width: 1024, height: 768 });
    await expect(page.getByTestId(r.ready)).toBeVisible();
    await assertRedlines(page);
  }

  expect(forbiddenRequests).toEqual([]);
  expect(authHeaderRequests).toEqual([]);
  expect(consoleErrors).toEqual([]);
  expect(pageErrors).toEqual([]);
});

test("F2a Create Home: all 3 inputs, rapid double-click idempotency, reload recovery, estimate failure & insufficient balance", async ({
  page,
}) => {
  await page.setViewportSize({ width: 1440, height: 900 });
  await signInTo(page, "/create");
  await expect(page.getByTestId("create-submit-btn")).toBeEnabled();

  // Strictly 3 input tabs and exact fast-mode copy
  const tablist = page.getByRole("tablist", { name: "输入方式" });
  await expect(tablist.getByRole("tab")).toHaveCount(3);
  await expect(page.getByText("没有已确认卖点时仍会停在卖点核对")).toBeVisible();

  // 1. product_url -> /products/:productId
  const intentBodies: Array<{ intent_kind: string; idempotencyKey: string }> = [];
  await page.route("**/api/v1/studio/intents", async (route) => {
    const body = route.request().postDataJSON() as { intent_kind: string };
    intentBodies.push({
      intent_kind: body.intent_kind,
      idempotencyKey: route.request().headers()["idempotency-key"] ?? "",
    });
    if (body.intent_kind === "idea_text") {
      await route.fulfill({
        status: 201,
        contentType: "application/json",
        body: JSON.stringify({
          product_id: null,
          project_id: "22222222-2222-4222-8222-222222222201",
          import_job_id: null,
          next_step: "workspace",
          proposed_fact_count: 0,
          estimated_credits: 520,
          provisional: true,
        }),
      });
      return;
    }
    await route.fulfill({
      status: 201,
      contentType: "application/json",
      body: JSON.stringify({
        product_id: "33333333-3333-4333-8333-333333333301",
        project_id: "22222222-2222-4222-8222-222222222201",
        import_job_id: null,
        next_step: "confirm_facts",
        proposed_fact_count: 3,
        estimated_credits: 520,
        provisional: true,
      }),
    });
  });

  await page.getByLabel("公开商品页面链接").fill("https://shop.example.com/items/mug-01");
  await page.getByTestId("create-submit-btn").dblclick();
  await expect(page).toHaveURL(/\/products\/33333333-3333-4333-8333-333333333301$/);
  await expect(page.getByTestId("product-detail-page")).toBeVisible();
  expect(intentBodies).toHaveLength(1);
  expect(intentBodies[0].intent_kind).toBe("product_url");

  // 2. product_media (3-step direct upload) -> /products/:productId
  await page.goto("/create");
  await expect(page.getByTestId("create-page")).toBeVisible();
  await expect(page.getByTestId("create-submit-btn")).toBeEnabled();
  await page.getByRole("tab", { name: "商品图文" }).click();
  const fileInput = page.locator('input[type="file"]');
  await fileInput.setInputFiles({
    name: "hero.png",
    mimeType: "image/png",
    buffer: Buffer.from("synthetic-png-bytes"),
  });
  await expect(page.getByText("已校验")).toBeVisible();
  await page.getByTestId("create-submit-btn").click();
  await expect(page).toHaveURL(/\/products\/33333333-3333-4333-8333-333333333301$/);
  await expect(page.getByTestId("product-detail-page")).toBeVisible();
  expect(intentBodies[1].intent_kind).toBe("product_media");

  // 3. idea_text -> /projects/:projectId
  await page.goto("/create");
  await expect(page.getByTestId("create-page")).toBeVisible();
  await expect(page.getByTestId("create-submit-btn")).toBeEnabled();
  await page.getByRole("tab", { name: "一句想法" }).click();
  await page.getByLabel("写一句想法").fill("做一条随行杯通勤短视频");
  await page.getByTestId("create-submit-btn").click();
  await expect(page).toHaveURL(/\/projects\/22222222-2222-4222-8222-222222222201$/);
  await expect(page.getByTestId("project-workspace-page")).toBeVisible();
  expect(intentBodies[2].intent_kind).toBe("idea_text");

  // 4. Reload recovery with same Idempotency-Key
  await page.goto("/create");
  await expect(page.getByTestId("create-page")).toBeVisible();
  await page.evaluate(() => {
    window.sessionStorage.setItem(
      "sv-studio.create-intent-recovery.v1",
      JSON.stringify({
        version: 1,
        idempotency_key: "idem-e2e-recover-001",
        input: {
          intent_kind: "idea_text",
          idea_text: "刷新恢复",
          target_duration_seconds: 15,
          aspect_ratio: "9:16",
          fast_mode: false,
        },
        state: "submitting",
        tenant_id: "11111111-1111-4111-8111-111111111101",
        user_id: "usr_demo_001",
        created_at: "2026-12-31T00:00:00Z",
        updated_at: "2026-12-31T00:00:00Z",
      }),
    );
  });
  await page.reload();
  await expect(page).toHaveURL(/\/projects\/22222222-2222-4222-8222-222222222201$/);
  await expect(page.getByTestId("project-workspace-page")).toBeVisible();
  expect(intentBodies[3].idempotencyKey).toBe("idem-e2e-recover-001");

  // 5. Insufficient balance & estimate failure
  await page.route("**/api/v1/credits/estimate", async (route) => {
    const body = route.request().postDataJSON() as { target_duration_seconds: number; aspect_ratio: string };
    if (body.target_duration_seconds === 30) {
      await route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify({
          estimated_credits: 1220,
          breakdown: [{ item_key: "shots", label: "6 个镜头", credits: 1220 }],
          price_card_version: "sell-provisional-v1",
          provisional: true,
          available_credits: 400,
          sufficient_balance: false,
        }),
      });
      return;
    }
    if (body.aspect_ratio === "16:9") {
      await route.fulfill({
        status: 503,
        contentType: "application/problem+json",
        body: JSON.stringify({
          code: "PRICE_UNAVAILABLE",
          detail: "Pricing unavailable",
          status: 503,
          title: "Unavailable",
          type: "about:blank",
          request_id: "req-e2e-est",
        }),
      });
      return;
    }
    await route.continue();
  });

  await page.goto("/create");
  await expect(page.getByTestId("create-submit-btn")).toBeEnabled();
  await page.getByRole("tab", { name: "30 秒" }).click();
  await expect(page.getByTestId("insufficient-balance-banner")).toBeVisible();
  await expect(page.getByTestId("create-submit-btn")).toBeDisabled();

  await page.getByRole("tab", { name: "15 秒" }).click();
  await page.getByTestId("create-aspect-select").click();
  await page.getByRole("option", { name: "横屏 16:9" }).click();
  await expect(page.getByTestId("estimate-error-banner")).toBeVisible();
});

test("F2a Selling Points & Project List flows with keyboard support", async ({ page }) => {
  await page.setViewportSize({ width: 1440, height: 900 });
  await page.route("**/api/v1/studio/products/prod-e2e", async (route) => {
    await route.fulfill({
      status: 200,
      contentType: "application/json",
      body: JSON.stringify({
        product_id: "prod-e2e",
        title: "E2E 随行杯",
        description: "380ml 不锈钢",
        images: [],
        updated_at: "2026-12-27T08:00:00Z",
        facts: [
          {
            id: "f1",
            claim_type: "feature",
            claim: "6 小时保温",
            evidence_kind: "source_field",
            evidence_excerpt: "Schema.org 参数",
            status: "proposed",
            referenced_project_count: 0,
            referenced_projects: [],
            updated_at: "2026-12-27T08:00:00Z",
          },
          {
            id: "f2",
            claim_type: "feature",
            claim: "一键防漏杯盖",
            evidence_kind: "user_assertion",
            evidence_excerpt: "包装说明",
            status: "confirmed",
            referenced_project_count: 7,
            referenced_projects: [
              { project_id: "p1", title: "项目1" },
              { project_id: "p2", title: "项目2" },
              { project_id: "p3", title: "项目3" },
              { project_id: "p4", title: "项目4" },
              { project_id: "p5", title: "项目5" },
            ],
            updated_at: "2026-12-27T08:00:00Z",
          },
        ],
      }),
    });
  });

  await signInTo(page, "/products/prod-e2e");
  await page.goto("/products/prod-e2e#fact-f1");
  await expect(page.getByTestId("fact-row-f1")).toHaveAttribute("data-highlighted", "true");
  await expect(page.getByRole("button", { name: /一键确认全部/ })).toHaveCount(0);

  // Proposed starts unchecked; select visible pending row via filter + select-all
  await page.getByRole("tab", { name: "待确认" }).click();
  await page.getByRole("checkbox", { name: /全选当前可见（0\/1）/ }).click();
  await page.getByRole("button", { name: "批量确认所选" }).click();
  await expect(page.getByRole("dialog")).toContainText("即将确认 1 条卖点");
  await page.keyboard.press("Escape");

  // Reject referenced fact shows up to 5 projects + "另有 2 个项目"
  await page.getByRole("tab", { name: "全部" }).click();
  const refRow = page.getByTestId("fact-row-f2");
  await expect(refRow).toContainText("项目1");
  await expect(refRow).toContainText("另有 2 个项目");
  await refRow.getByRole("button", { name: "驳回" }).click();
  await expect(page.getByRole("dialog")).toContainText("项目5");
  await expect(page.getByRole("dialog")).toContainText("另有 2 个项目");
  await page.keyboard.press("Escape");

  // Project list: archived hidden by default, shown & marked when toggled, filters restored on return
  await page.goto("/projects");
  await expect(page.getByTestId("project-list-page")).toBeVisible();
  await expect(page.getByText("Northwind 随行杯 冬季归档成片")).toHaveCount(0);
  await page.getByRole("checkbox", { name: "显示已归档" }).click();
  await expect(page.getByText("Northwind 随行杯 冬季归档成片")).toBeVisible();
  await expect(page).toHaveURL(/archived=1/);

  await page.getByText("Northwind 便携恒温随行杯 15秒竖版").first().click();
  await expect(page).toHaveURL(/\/projects\/22222222-2222-4222-8222-222222222201$/);
  await expect(page.getByTestId("project-workspace-page")).toBeVisible();
  await page.goBack();
  await expect(page).toHaveURL(/archived=1/);
  await expect(page.getByTestId("project-list-page")).toBeVisible();
  await expect(page.getByRole("checkbox", { name: "显示已归档" })).toHaveAttribute("aria-checked", "true");
});
