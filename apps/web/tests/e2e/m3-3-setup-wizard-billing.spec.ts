import { expect, test } from "@playwright/test";

import { runA11yAudit } from "./a11yAudit";
import {
  E2E_BILLING_ACCOUNT_ID,
  E2E_OIDC_BASE_URL,
  injectAccessToken,
  mintE2eBearerToken,
  opsPath,
} from "./auth";

async function provisionSyntheticTenant(sub: string) {
  const tokenRes = await fetch(`${E2E_OIDC_BASE_URL}/dev/token`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      sub,
      email: `${sub}@example.test`,
      email_verified: true,
      scope: "desktop.commerce.read desktop.store desktop.governance.write",
    }),
  });
  expect(tokenRes.ok).toBe(true);
  const { access_token: token } = (await tokenRes.json()) as {
    access_token: string;
  };
  const accountsRes = await fetch(
    `${process.env.E2E_BASE_URL ?? "http://127.0.0.1:5173"}/api/desktop/v1/auth/accounts`,
    {
      headers: {
        Authorization: `Bearer ${token}`,
        // Isolate per-run device fingerprint so 3 consecutive runs stay within D-69 IP/hour limit (3/h).
        "X-Device-Fingerprint": `m33-e2e-${sub}`,
      },
    },
  );
  expect(accountsRes.ok).toBe(true);
  const accountsBody = (await accountsRes.json()) as {
    accounts: Array<{ id: string }>;
  };
  const billingAccountId = accountsBody.accounts[0]?.id;
  expect(billingAccountId).toBeTruthy();
  return { token, billingAccountId };
}

test.describe("M3-3 cold-start setup wizard, fake provider first project, and billing", () => {
  test("new tenant configures TokenHub via wizard, runs FAST project, views cost on /billing, isolated from tenant 2", async ({
    page,
    browser,
  }) => {
    const suffix = `${Date.now()}-${Math.floor(Math.random() * 10000)}`;
    const tenantA = await provisionSyntheticTenant(`m33-e2e-a-${suffix}`);
    // Reuse pre-seeded dev-e2e tenant as Tenant B (consumes 0 provisioning quota).
    const tenantB = {
      token: await mintE2eBearerToken(),
      billingAccountId: E2E_BILLING_ACCOUNT_ID,
    };

    await injectAccessToken(page, tenantA.token, tenantA.billingAccountId);

    // 1. Open Settings -> wizard shows tokenhub unconfigured
    await page.goto(opsPath("/settings/providers"));
    await expect(page.getByTestId("setup-wizard")).toBeVisible();
    await expect(page.getByTestId("verify-status-tokenhub")).toHaveText("未配置");
    await expect(page.getByTestId("live-charge-lock-banner")).toBeVisible();

    // 2. Configure TokenHub pointing to local dev fake provider (zero paid external calls)
    const tokenhubCard = page.locator("#provider-card-tokenhub");
    await tokenhubCard.getByLabel("接口地址").fill("http://dev-oidc:8090/fake-provider/v1");
    await tokenhubCard.getByLabel("模型").fill("deepseek-v4-flash");
    await tokenhubCard.getByLabel("API Key").fill("sk-fake-e2e-tokenhub-0001");
    await tokenhubCard.getByLabel("启用此 provider").check();
    await tokenhubCard.getByRole("button", { name: "保存" }).click();
    await expect(page.getByTestId("verify-status-tokenhub")).toHaveText("已配置未验证");

    // 3. Probe -> verified -> FAST CTA unlocks
    await tokenhubCard.getByRole("button", { name: "测试连接" }).click();
    await expect(page.getByTestId("verify-status-tokenhub")).toHaveText("已验证", {
      timeout: 15_000,
    });
    const cta = page.getByRole("link", { name: "去新建第一个项目（快速模式）" });
    await expect(cta).toBeVisible();

    // 4. Reload proves state is server-backed (not browser storage)
    await page.reload();
    await expect(page.getByTestId("verify-status-tokenhub")).toHaveText("已验证");

    // 5. Follow wizard CTA -> create FAST project & run all steps to completion
    await cta.click();
    await expect(page).toHaveURL(new RegExp(`${opsPath("/s6")}$`));
    await page.getByLabel("项目标题").fill("M3-3 首个合成项目");
    await page.getByLabel(/一句话提示词/).fill("A bright tabletop bottle showcase");
    await page.getByRole("button", { name: /创建/ }).click();
    await expect(page).toHaveURL(new RegExp(`${opsPath("/video-projects")}/[0-9a-f-]+$`));

    // Run through FAST_MODE steps (fast_draft -> seedance_clips -> assemble_final -> audit)
    const projectUrl = page.url();
    const projectId = projectUrl.split("/").at(-1) ?? "";
    expect(projectId).toMatch(/^[0-9a-f-]+$/);
    await expect
      .poll(
        async () => {
          const runNext = page.getByRole("button", { name: "运行下一步" });
          if ((await runNext.isVisible().catch(() => false)) && (await runNext.isEnabled().catch(() => false))) {
            await runNext.click();
          }
          const res = await page.request.get(
            `/api/desktop/v1/video-projects/${projectId}/ledger`,
            {
              headers: {
                Authorization: `Bearer ${tenantA.token}`,
                "X-Billing-Account": tenantA.billingAccountId,
              },
            },
          );
          if (!res.ok()) return 0;
          const body = (await res.json()) as { entry_count: number };
          return body.entry_count;
        },
        { timeout: 30_000, intervals: [1000] },
      )
      .toBeGreaterThan(0);

    // 6. Open /billing -> auto-queries current UTC month and displays project cost & price card version
    await page.goto(opsPath("/billing"));
    await expect(page.getByTestId("billing-synthetic-notice")).toBeVisible();
    await expect(page.getByTestId(`project-usage-row-${projectId}`)).toBeVisible({
      timeout: 15_000,
    });
    const projectRow = page.getByTestId(`project-usage-row-${projectId}`);
    await expect(projectRow).toContainText("synthetic-2026-12-v1");
    await expect(projectRow).toContainText("¥");

    // 7. Tenant B cannot see Tenant A's settings or billing project usage
    const ctxB = await browser.newContext();
    const pageB = await ctxB.newPage();
    try {
      await injectAccessToken(pageB, tenantB.token, tenantB.billingAccountId);
      await pageB.goto(opsPath("/settings/providers"));
      await expect(pageB.getByTestId("verify-status-tokenhub")).toHaveText("未配置");
      await pageB.goto(opsPath("/billing"));
      await expect(pageB.getByTestId("billing-synthetic-notice")).toBeVisible();
      await expect(pageB.getByTestId(`project-usage-row-${projectId}`)).toHaveCount(0);
    } finally {
      await ctxB.close();
    }

    // 8. Light/dark WCAG AA audit on /settings/providers and /billing
    for (const theme of ["light", "dark"] as const) {
      await page.setViewportSize({ width: 1280, height: 800 });
      for (const route of ["/settings/providers", "/billing"]) {
        await page.goto(opsPath(`${route}?theme=${theme}`));
        await page.waitForLoadState("networkidle");
        await expect
          .poll(() => page.evaluate(() => document.documentElement.getAttribute("data-theme")))
          .toBe(theme);
        const audit = await runA11yAudit(page);
        expect(audit.nestedMainCount, `${route} (${theme}) nested <main>`).toBe(0);
        expect(audit.tinyFonts, `${route} (${theme}) fonts < 12px`).toEqual([]);
        expect(audit.contrastFailures, `${route} (${theme}) contrast failures`).toEqual([]);
        expect(audit.overflowAt320, `${route} (${theme}) 320px overflow`).toBe(false);
      }
    }

    // 9. Sandboxed iframe (no storage) renders /settings/providers and /billing without white screen
    // Use a fresh context without injectAccessToken's addInitScript (which writes sessionStorage in every frame).
    const origin = new URL(page.url()).origin;
    const errors: string[] = [];
    const ctxSb = await browser.newContext();
    const sbPage = await ctxSb.newPage();
    sbPage.on("pageerror", (err) => errors.push(err.message));
    const corsAssets = async (routeHandler: Parameters<Parameters<typeof sbPage.route>[1]>[0]) => {
      const res = await routeHandler.fetch();
      const headers = { ...res.headers(), "access-control-allow-origin": "*" };
      await routeHandler.fulfill({ response: res, headers });
    };
    const corsApi = async (routeHandler: Parameters<Parameters<typeof sbPage.route>[1]>[0]) => {
      if (routeHandler.request().method() === "OPTIONS") {
        await routeHandler.fulfill({
          status: 204,
          headers: {
            "access-control-allow-origin": "*",
            "access-control-allow-headers": "*",
            "access-control-allow-methods": "GET, OPTIONS",
          },
        });
        return;
      }
      const res = await routeHandler.fetch();
      const headers = {
        ...res.headers(),
        "access-control-allow-origin": "*",
        "access-control-allow-headers": "*",
      };
      await routeHandler.fulfill({ response: res, headers });
    };
    try {
      await sbPage.route("**/assets/**", corsAssets);
      await sbPage.route("**/api/desktop/v1/**", corsApi);
      for (const route of ["/settings/providers", "/billing"]) {
        const hostPath = `${origin}/__e2e-sandbox-host-m33`;
        await sbPage.route(`${origin}${opsPath(route)}`, async (routeHandler) => {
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
            body: `<!doctype html><html><body><iframe id="sb" sandbox="allow-scripts" src="${origin}${opsPath(route)}" style="width:1200px;height:800px;border:0"></iframe></body></html>`,
          });
        });
        await sbPage.goto(hostPath);
        const frame = sbPage.frameLocator("#sb");
        await expect(frame.getByText(/当前环境无法访问浏览器本地存储/)).toBeVisible({
          timeout: 15_000,
        });
        await expect(frame.getByText("需要访问凭据才能继续")).toBeVisible({
          timeout: 15_000,
        });
        await sbPage.unroute(`${origin}${opsPath(route)}`);
        await sbPage.unroute(hostPath);
      }
    } finally {
      await ctxSb.close();
    }
    expect(errors).toEqual([]);
  });
});
