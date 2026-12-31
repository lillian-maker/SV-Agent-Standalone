import { expect, test } from "./fixtures";

test("slow lazy route shows indeterminate progress bar and aria-busy within 600ms and clears on ready", async ({
  page,
}) => {
  await page.setViewportSize({ width: 1440, height: 900 });
  await page.goto("/create");
  await expect(page.getByRole("link", { name: "使用 Sage 账号登录" })).toBeVisible();
  await page.getByRole("link", { name: "使用 Sage 账号登录" }).click();
  await expect(page.getByTestId("create-page")).toBeVisible();

  await page.route("**/_studio/BillingPage-*.js", async (route) => {
    await new Promise((resolve) => setTimeout(resolve, 1200));
    if (page.isClosed()) return;
    try {
      await route.fallback();
    } catch {
      // Ignore teardown errors.
    }
  });

  const nav = page.getByRole("navigation", { name: "主导航" });
  await nav.getByRole("link", { name: /用量与点数/ }).click();

  const bar = page.getByTestId("studio-nav-progress");
  await expect(bar).toBeVisible();
  await expect(bar).toHaveAttribute("role", "progressbar");
  await expect(bar).not.toHaveAttribute("aria-valuenow");
  await expect(page.locator("#main-content")).toHaveAttribute("aria-busy", "true");

  await expect(page.getByRole("heading", { level: 1, name: "用量与点数" })).toBeVisible();
  await expect(bar).toHaveCount(0);
  await expect(page.locator("#main-content")).toHaveAttribute("aria-busy", "false");
});

test("unauthenticated cold /products/:id does not preload shell or product chunks", async ({
  page,
}) => {
  const unexpectedChunks: string[] = [];
  page.on("request", (req) => {
    const url = req.url();
    if (/\/_studio\/(?:ShellLayout|GlobalTaskContext|entry)-[^/]+\.js/.test(url)) {
      unexpectedChunks.push(url.split("/_studio/")[1]);
    }
  });

  await page.setViewportSize({ width: 1440, height: 900 });
  await page.goto("/products/prod-e2e");
  await expect(page).toHaveURL(/\/login\?return_to=%2Fproducts%2Fprod-e2e/);
  await expect(page.getByRole("link", { name: "使用 Sage 账号登录" })).toBeVisible();
  expect(unexpectedChunks).toEqual([]);
});

test("dual-viewport probes: sidebar zero clipping, task bar non-overlap, and local-only logout notice", async ({
  page,
}) => {
  const projectId = "22222222-2222-4222-8222-222222222201";
  await page.route(`**/api/v1/video-projects/${projectId}/events/stream*`, async (route) => {
    await route.fulfill({
      status: 200,
      headers: { "Content-Type": "text/event-stream; charset=utf-8" },
      body: ": keep-alive\n\n",
    });
  });

  await page.setViewportSize({ width: 1440, height: 900 });
  await page.goto("/billing");
  await expect(page.getByRole("link", { name: "使用 Sage 账号登录" })).toBeVisible();
  await page.getByRole("link", { name: "使用 Sage 账号登录" }).click();
  await expect(page.getByRole("heading", { level: 1, name: "用量与点数" })).toBeVisible();

  // Probe 1: 1440px SidebarRail "用量与点数" text is not clipped left or right
  const clipping = await page.evaluate(() => {
    const aside = document.querySelector("aside");
    const link = aside?.querySelector('a[href="/billing"]');
    const label = link?.querySelector("span");
    if (!aside || !link || !label) return { ok: false, reason: "missing-elements" };
    const asideRect = aside.getBoundingClientRect();
    const linkRect = link.getBoundingClientRect();
    const labelRect = label.getBoundingClientRect();
    return {
      ok:
        labelRect.left >= linkRect.left &&
        labelRect.right <= linkRect.right + 0.5 &&
        labelRect.left >= asideRect.left &&
        labelRect.right <= asideRect.right &&
        link.scrollWidth <= link.clientWidth + 1,
      asideW: asideRect.width,
      linkW: linkRect.width,
      labelW: labelRect.width,
      scrollW: link.scrollWidth,
      clientW: link.clientWidth,
    };
  });
  expect(clipping.ok, JSON.stringify(clipping)).toBe(true);

  // Enter workspace via SPA navigation to register task in GlobalTaskContext, then return via SPA nav
  const nav = page.getByRole("navigation", { name: "主导航" });
  await nav.getByRole("link", { name: /项目/ }).click();
  await expect(page.getByTestId("project-list-page")).toBeVisible();
  await page.getByText("Northwind 便携恒温随行杯 15秒竖版").first().click();
  await expect(page.getByTestId("project-workspace-page")).toBeVisible();
  // On current project page, GlobalTaskBar must NOT duplicate card
  await expect(page.getByRole("region", { name: "后台任务状态" })).toHaveCount(0);

  // Navigate to /billing via SPA nav so GlobalTaskBar renders collapsed pill -> check non-overlap at both viewports
  await nav.getByRole("link", { name: /用量与点数/ }).click();
  await expect(page.getByRole("heading", { level: 1, name: "用量与点数" })).toBeVisible();
  const taskRegion = page.getByRole("region", { name: "后台任务状态" });
  await expect(taskRegion).toBeVisible();

  const checkOverlap = async (label: string) => {
    await page.evaluate(() => window.scrollTo(0, document.documentElement.scrollHeight));
    const overlap = await page.evaluate(() => {
      const bar = document.querySelector('section[aria-label="后台任务状态"]');
      const main = document.getElementById("main-content");
      if (!bar || !main) return { hasBar: false, hit: false };
      const barRect = bar.getBoundingClientRect();
      const targets = Array.from(main.querySelectorAll("button, a")).filter((el) => {
        const r = el.getBoundingClientRect();
        return r.width > 0 && r.height > 0 && r.bottom > 0 && r.top < window.innerHeight;
      });
      const hitEl = targets.find((el) => {
        const r = el.getBoundingClientRect();
        return (
          r.left < barRect.right &&
          r.right > barRect.left &&
          r.top < barRect.bottom &&
          r.bottom > barRect.top
        );
      });
      return { hasBar: true, hit: Boolean(hitEl), text: hitEl?.textContent?.trim() ?? "" };
    });
    expect(overlap.hasBar, `${label} task bar missing`).toBe(true);
    expect(overlap.hit, `${label} overlapped: ${overlap.text}`).toBe(false);
  };

  for (const vp of [
    { width: 1440, height: 900 },
    { width: 1024, height: 768 },
  ]) {
    await page.setViewportSize(vp);
    await expect(vp.width >= 1200 ? page.locator("aside") : page.getByTestId("studio-topbar-narrow")).toBeVisible();
    // Collapsed pill non-overlap
    await checkOverlap(`collapsed@${vp.width}x${vp.height}`);
    // Expanded panel non-overlap
    await taskRegion.getByRole("button", { name: /展开/ }).click();
    await expect(taskRegion.getByRole("button", { name: "收起" })).toBeVisible();
    await checkOverlap(`expanded@${vp.width}x${vp.height}`);
    // Collapse again for next viewport
    await taskRegion.getByRole("button", { name: "收起" }).click();
    await expect(taskRegion.getByRole("button", { name: /展开/ })).toBeVisible();
  }

  // Probe 4: logout returning 500 still clears local session and shows local-only notice on /login
  await page.setViewportSize({ width: 1440, height: 900 });
  await page.route("**/api/v1/auth/logout*", async (route) => {
    await route.fulfill({
      status: 500,
      contentType: "application/problem+json",
      body: JSON.stringify({
        type: "about:blank",
        title: "Internal Server Error",
        status: 500,
        detail: "Logout failed",
        code: "INTERNAL_ERROR",
        request_id: "req-logout-500",
      }),
    });
  });
  await page.getByRole("button", { name: /打开账户菜单/ }).click();
  await page.getByRole("button", { name: "退出登录" }).click();
  await expect(page).toHaveURL(/\/login\?reason=logout_local_only$/);
  await expect(page.getByRole("alert")).toContainText("本机已退出并清除本地缓存");
});
