import { expect, test } from "@playwright/test";

import { getE2eAuthHeaders, injectAccessToken, opsPath } from "./auth";

const SEEDED_TASK_ID = "25000000-0000-0000-0000-000000000001";

test.describe("M3-6 SV-Agent five screens, compare navigation, and sandboxed lazy embed", () => {
  test("traverses inbox, new task, mission control, evidence, compare, and approval replay", async ({
    page,
    request,
  }) => {
    const authHeaders = await getE2eAuthHeaders();
    await injectAccessToken(page);

    // Confirm seeded task exists in PostgreSQL.
    const inboxApi = await request.get("/api/desktop/v1/tasks", { headers: authHeaders });
    expect(inboxApi.ok()).toBe(true);
    const inboxData = (await inboxApi.json()) as { items: Array<{ task_id: string }> };
    expect(
      inboxData.items.some((item) => item.task_id === SEEDED_TASK_ID),
      "Run tools/seed_sv_agent_dev_fixture.py before M3-6 five-screen E2E",
    ).toBe(true);

    // Screen 1: Task Inbox (/tasks)
    await page.goto(opsPath("/tasks"));
    await expect(page.getByRole("heading", { name: "Task 与决定收件箱" })).toBeVisible({
      timeout: 15_000,
    });
    const taskLink = page.locator(`a[href*="/tasks/${SEEDED_TASK_ID}"]`).first();
    await expect(taskLink).toBeVisible();

    // Screen 2: New Task (/tasks/new)
    await page.goto(opsPath("/tasks/new"));
    await expect(page.getByRole("heading", { name: "新建复刻任务草稿" })).toBeVisible({
      timeout: 15_000,
    });
    await page.getByLabel("主题").fill("M3-6 E2E 复刻草稿");
    await page.getByLabel("决策问题").fill("验证新建任务五屏草稿交互");
    await expect(page.getByRole("complementary", { name: "草稿处理范围" })).toBeVisible();

    // Screen 3: Mission Control / Task Detail (/tasks/:taskId)
    await page.goto(opsPath(`/tasks/${SEEDED_TASK_ID}`));
    await expect(page.getByRole("heading", { level: 1 })).toBeVisible({ timeout: 15_000 });
    await expect(page.locator("main")).not.toContainText("正在加载页面…");
    await expect(
      page.locator(`a[href="${opsPath(`/tasks/${SEEDED_TASK_ID}/evidence`)}"]`).first(),
    ).toBeVisible();
    await expect(
      page.locator(`a[href="${opsPath(`/tasks/${SEEDED_TASK_ID}/approval-replay`)}"]`).first(),
    ).toBeVisible();

    // Screen 4: Evidence & Artifacts (/tasks/:taskId/evidence)
    await page.goto(opsPath(`/tasks/${SEEDED_TASK_ID}/evidence`));
    await expect(page.getByText(/证据与产物/)).toBeVisible({ timeout: 15_000 });
    await expect(page.getByText("PostgreSQL 权威投影")).toBeVisible();

    // Screen 5: Approval & Replay (/tasks/:taskId/approval-replay)
    await page.goto(opsPath(`/tasks/${SEEDED_TASK_ID}/approval-replay`));
    await expect(page.locator("main")).not.toContainText("正在加载页面…");
    await expect(page.getByRole("heading", { level: 1 })).toBeVisible({ timeout: 15_000 });
    await expect(page.locator("main")).toContainText(/审批|回放/);

    // Verify lazy /embed/assets works cleanly inside a storage-less sandboxed iframe (constraint 3).
    const origin = new URL(page.url()).origin;
    const ctxSb = await page.context().browser()!.newContext();
    const sbPage = await ctxSb.newPage();
    const pageErrors: string[] = [];
    sbPage.on("pageerror", (err) => pageErrors.push(err.message));
    const hostPath = `${origin}/__e2e-sandbox-host-m36`;
    const embedRedirect = await request.get("/embed/assets?matter_ref=mr_invalid_check", {
      maxRedirects: 0,
    });
    expect(embedRedirect.status()).toBe(302);
    expect(embedRedirect.headers()["location"]).toBe(
      "/ops/embed/assets?matter_ref=mr_invalid_check",
    );
    const embedUrl = `${origin}/ops/embed/assets?matter_ref=mr_invalid_check`;
    try {
      await sbPage.route("**/assets/**", async (routeHandler) => {
        const res = await routeHandler.fetch();
        await routeHandler.fulfill({
          response: res,
          headers: { ...res.headers(), "access-control-allow-origin": "*" },
        });
      });
      await sbPage.route(`${origin}/ops/embed/assets**`, async (routeHandler) => {
        const res = await routeHandler.fetch();
        const headers = { ...res.headers() };
        delete headers["x-frame-options"];
        headers["content-security-policy"] = `frame-ancestors 'self' ${origin}`;
        await routeHandler.fulfill({ response: res, headers });
      });
      await sbPage.route(hostPath, async (routeHandler) => {
        await routeHandler.fulfill({
          status: 200,
          contentType: "text/html; charset=utf-8",
          body: `<!doctype html><html><body><iframe id="sandboxed" sandbox="allow-scripts" src="${embedUrl}" style="width:1200px;height:800px;border:0"></iframe></body></html>`,
        });
      });
      await sbPage.goto(hostPath);
      const frame = sbPage.frameLocator("#sandboxed");
      await expect(frame.locator(".embed-shell")).toBeVisible({ timeout: 15_000 });
      await expect(frame.locator(".embed-badge")).toContainText("仅内存会话");
    } finally {
      await ctxSb.close();
    }
    expect(pageErrors).toEqual([]);
  });
});
