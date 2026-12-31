import fs from "node:fs";
import path from "node:path";
import { expect, test, type Page } from "./fixtures";

const PROJECT_ID = "22222222-2222-4222-8222-222222222201";
const PRODUCT_ID = "33333333-3333-4333-8333-333333333301";
const CJK_RE = /[\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff\u3000-\u303f\uff01-\uff60]/g;

const GRAMMAR_REGRESSIONS = [
  /\b1\s+shots\b/i,
  /\b1\s+credits\b/i,
  /\b1\s+assets\b/i,
  /\b1\s+projects\b/i,
  /\b1\s+selling points\b/i,
  /\b1\s+verified images\b/i,
  /\bshot\(s\)/i,
  /\bpoint\(s\)/i,
  /\bproject\(s\)/i,
  /\bimage\(s\)/i,
];

const USER_CONTENT_KEYS = new Set([
  "display_name",
  "name",
  "title",
  "product_title",
  "project_title",
  "source_project_title",
  "description",
  "claim",
  "evidence_excerpt",
  "visual_prompt",
  "voiceover_text",
  "caption_text",
  "tags",
]);

function resolveMocksDir(): string {
  const candidates = [
    path.resolve(process.cwd(), "../../docs/product/studio/mocks/endpoints"),
    path.resolve(process.cwd(), "docs/product/studio/mocks/endpoints"),
  ];
  for (const dir of candidates) {
    if (fs.existsSync(dir)) return dir;
  }
  throw new Error(`Unable to locate mock endpoints directory from ${process.cwd()}`);
}

function buildUserContentWhitelist(): string[] {
  const mocksDir = resolveMocksDir();
  const files = [
    "01-auth-and-intents.json",
    "02-products-and-projects.json",
    "03-shots-and-gates.json",
    "04-assets-uploads-credits-metadata.json",
  ];

  const found = new Set<string>(["中文"]);

  const collect = (node: unknown, parentKey?: string) => {
    if (typeof node === "string") {
      if (parentKey && USER_CONTENT_KEYS.has(parentKey) && CJK_RE.test(node)) {
        CJK_RE.lastIndex = 0;
        const trimmed = node.trim();
        if (trimmed) {
          found.add(trimmed);
          // Account avatar badge renders the first character of display_name.
          if (parentKey === "display_name") {
            found.add(trimmed.slice(0, 1));
          }
        }
      }
      return;
    }
    if (Array.isArray(node)) {
      for (const item of node) collect(item, parentKey);
      return;
    }
    if (node && typeof node === "object") {
      for (const [k, v] of Object.entries(node as Record<string, unknown>)) {
        if (k === "request") continue;
        // Only treat `name` as user content when nested under tenant objects.
        if (k === "name" && parentKey !== "active_tenant" && parentKey !== "tenants") {
          collect(v, undefined);
        } else {
          collect(v, k);
        }
      }
    }
  };

  for (const file of files) {
    const raw = fs.readFileSync(path.join(mocksDir, file), "utf-8");
    collect(JSON.parse(raw));
  }

  return Array.from(found).sort((a, b) => b.length - a.length);
}

function stripWhitelisted(text: string, whitelist: string[]): string {
  let result = text;
  for (const allowed of whitelist) {
    if (result.includes(allowed)) {
      result = result.split(allowed).join("");
    }
  }
  return result;
}

async function stubWorkspaceMedia(page: Page) {
  await page.route(`**/api/v1/video-projects/${PROJECT_ID}/events/stream*`, async (route) => {
    await route.fulfill({
      status: 200,
      headers: { "Content-Type": "text/event-stream; charset=utf-8" },
      body: ": keep-alive\n\n",
    });
  });

  const minimalMp4 = Buffer.from(
    "AAAAHGZ0eXBpc29tAAACAGlzb21pc28ybXA0MQAAAHRtb292AAAAbG12aGQAAAAAAAAAAAAAAAAAAAPoAAA6mAABAAABAAAAAAAAAAAAAAAAAQAAAAAAAAAAAAAAAAAAAAEAAAAAAAAAAAAAAAAAAEAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAC",
    "base64",
  );
  await page.route(`**/api/v1/video-projects/${PROJECT_ID}/artifact*`, async (route) => {
    await route.fulfill({
      status: 200,
      contentType: "video/mp4",
      body: minimalMp4,
    });
  });

  const png1x1 = Buffer.from(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+ip1sAAAAASUVORK5CYII=",
    "base64",
  );
  await page.route("**/api/v1/media-assets/*/file*", async (route) => {
    await route.fulfill({ status: 200, contentType: "image/png", body: png1x1 });
  });
}

async function switchToEnglishViaMenu(page: Page) {
  const trigger = page.locator('button[aria-label*="打开账户菜单"], button[aria-label*="Open account menu"]').first();
  await expect(trigger).toBeVisible();
  await trigger.click();
  const enBtn = page.getByRole("button", { name: "English" });
  await expect(enBtn).toBeVisible();
  await enBtn.click();
  await expect(page.locator("html")).toHaveAttribute("lang", "en-US");
  await expect(page.getByRole("navigation", { name: "Primary navigation" })).toBeVisible();
  await expect(page.getByRole("heading", { level: 1, name: "Create a product video" })).toBeVisible();
  await page.keyboard.press("Escape");
}

async function collectLeakReport(page: Page, whitelist: string[], routeLabel: string) {
  const snapshot = await page.evaluate(() => {
    const visibleTexts: string[] = [];
    const walker = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT, {
      acceptNode(node) {
        const parent = node.parentElement;
        if (!parent) return NodeFilter.FILTER_REJECT;
        const tag = parent.tagName.toLowerCase();
        if (tag === "script" || tag === "style" || tag === "noscript") {
          return NodeFilter.FILTER_REJECT;
        }
        const style = window.getComputedStyle(parent);
        if (style.display === "none" || style.visibility === "hidden") {
          return NodeFilter.FILTER_REJECT;
        }
        return NodeFilter.FILTER_ACCEPT;
      },
    });

    while (walker.nextNode()) {
      const value = walker.currentNode.nodeValue?.trim();
      if (value) visibleTexts.push(value);
    }

    const attrs: Array<{ kind: string; value: string }> = [];
    for (const el of Array.from(document.querySelectorAll("[placeholder],[aria-label],[title]"))) {
      for (const attr of ["placeholder", "aria-label", "title"]) {
        const v = el.getAttribute(attr)?.trim();
        if (v) attrs.push({ kind: attr, value: v });
      }
    }

    return {
      visibleTexts,
      attrs,
      scrollWidth: document.documentElement.scrollWidth,
      innerWidth: window.innerWidth,
    };
  });

  const cjkLeaks: string[] = [];
  for (const raw of snapshot.visibleTexts) {
    const stripped = stripWhitelisted(raw, whitelist);
    CJK_RE.lastIndex = 0;
    if (CJK_RE.test(stripped)) {
      cjkLeaks.push(`[text] ${raw}`);
    }
  }
  for (const attr of snapshot.attrs) {
    const stripped = stripWhitelisted(attr.value, whitelist);
    CJK_RE.lastIndex = 0;
    if (CJK_RE.test(stripped)) {
      cjkLeaks.push(`[${attr.kind}] ${attr.value}`);
    }
  }

  const joined = snapshot.visibleTexts.join(" ");
  const grammarLeaks: string[] = [];
  for (const re of GRAMMAR_REGRESSIONS) {
    const match = joined.match(re);
    if (match) grammarLeaks.push(match[0]);
  }

  expect(cjkLeaks, `${routeLabel} has non-whitelisted CJK leaks`).toEqual([]);
  expect(grammarLeaks, `${routeLabel} has English plural/grammar regressions`).toEqual([]);
  expect(
    snapshot.scrollWidth,
    `${routeLabel} horizontal overflow: scrollWidth=${snapshot.scrollWidth} > innerWidth=${snapshot.innerWidth}`,
  ).toBeLessThanOrEqual(snapshot.innerWidth);
}

async function navigateInApp(page: Page, pathName: string) {
  await page.evaluate((target) => {
    window.history.pushState({}, "", target);
    window.dispatchEvent(new PopStateEvent("popstate"));
  }, pathName);
}

async function waitForPageSettled(page: Page) {
  await page.waitForLoadState("networkidle");
  await page.evaluate(() => document.fonts.ready);
}

test.describe("F3-EN full-app English completion", () => {
  test("zero non-whitelisted CJK, grammar regressions, overflow, or console errors across 10 routes via in-app navigation", async ({
    page,
  }) => {
    const whitelist = buildUserContentWhitelist();
    const consoleErrors: string[] = [];

    await stubWorkspaceMedia(page);
    await page.setViewportSize({ width: 1440, height: 900 });
    await page.goto("/create");
    const loginLink = page.getByRole("link", { name: "使用 Sage 账号登录" });
    await expect(loginLink).toBeVisible();
    await loginLink.click();
    await expect(page.getByTestId("create-page")).toBeVisible();
    await expect(page.getByRole("heading", { level: 1, name: "开始一条商品短视频" })).toBeVisible();
    await expect(page.getByTestId("create-submit-btn")).toBeEnabled();

    // Start listening after initial unauthenticated session probe (expected 401 before login).
    page.on("console", (msg) => {
      if (msg.type() === "error") consoleErrors.push(msg.text());
    });
    page.on("pageerror", (err) => consoleErrors.push(err.message));

    await switchToEnglishViaMenu(page);
    // Dismiss focus/hover from menu trigger to avoid transient tooltip text.
    await page.mouse.move(10, 10);

    const captureDir = process.env.CAPTURE_EN_DIR
      ? path.resolve(process.env.CAPTURE_EN_DIR)
      : path.resolve(process.cwd(), "test-results/en-screenshots");
    const shouldCapture = process.env.CAPTURE_EN_SCREENSHOTS === "1";
    if (shouldCapture) {
      fs.mkdirSync(captureDir, { recursive: true });
    }

    const routes: Array<{
      name: string;
      urlPattern: RegExp;
      go: () => Promise<void>;
      ready: () => Promise<void>;
    }> = [
      {
        name: "create",
        urlPattern: /\/create$/,
        go: async () => {
          // Already on /create after login + language toggle.
        },
        ready: async () => {
          await expect(page.getByTestId("create-page")).toBeVisible();
          await expect(page.getByRole("heading", { level: 1, name: "Create a product video" })).toBeVisible();
          await expect(page.getByTestId("create-submit-btn")).toBeEnabled();
        },
      },
      {
        name: "projects",
        urlPattern: /\/projects$/,
        go: async () => {
          await page.getByRole("navigation", { name: "Primary navigation" }).getByRole("link", { name: /Projects/ }).click();
        },
        ready: async () => {
          await expect(page.getByTestId("project-list-page")).toBeVisible();
          await expect(page.getByRole("heading", { level: 1, name: "Projects" })).toBeVisible();
        },
      },
      {
        name: "products",
        urlPattern: /\/products$/,
        go: async () => {
          await page.getByRole("navigation", { name: "Primary navigation" }).getByRole("link", { name: /Products/ }).click();
        },
        ready: async () => {
          await expect(page.getByTestId("products-page")).toBeVisible();
          await expect(page.getByRole("heading", { level: 1, name: "Products & Selling Points" })).toBeVisible();
        },
      },
      {
        name: "product-detail",
        urlPattern: new RegExp(`/products/${PRODUCT_ID}$`),
        go: async () => {
          const productLink = page.locator(`a[href="/products/${PRODUCT_ID}"]`).first();
          await expect(productLink).toBeVisible();
          await productLink.click();
        },
        ready: async () => {
          await expect(page.getByTestId("product-detail-page")).toBeVisible();
          await expect(page.getByRole("heading", { level: 1 })).toBeVisible();
        },
      },
      {
        name: "workspace",
        urlPattern: new RegExp(`/projects/${PROJECT_ID}$`),
        go: async () => {
          await page.getByRole("navigation", { name: "Primary navigation" }).getByRole("link", { name: /Projects/ }).click();
          await expect(page.getByTestId("project-list-page")).toBeVisible();
          await expect(page.getByRole("heading", { level: 1, name: "Projects" })).toBeVisible();
          const projectLink = page.locator(`a[href="/projects/${PROJECT_ID}"]`).first();
          await expect(projectLink).toBeVisible();
          await projectLink.click();
        },
        ready: async () => {
          await expect(page.getByTestId("project-workspace-page")).toBeVisible();
          await expect(page.getByRole("heading", { level: 1 })).toBeVisible();
        },
      },
      {
        name: "assets",
        urlPattern: /\/assets$/,
        go: async () => {
          await page.getByRole("navigation", { name: "Primary navigation" }).getByRole("link", { name: /Assets/ }).click();
        },
        ready: async () => {
          await expect(page.getByRole("heading", { name: "Assets" })).toBeVisible();
          await expect(page.getByText("Northwind 随行杯 15秒成片", { exact: true })).toBeVisible();
        },
      },
      {
        name: "billing",
        urlPattern: /\/billing$/,
        go: async () => {
          await page.getByRole("navigation", { name: "Primary navigation" }).getByRole("link", { name: /Credits/ }).click();
        },
        ready: async () => {
          await expect(page.getByRole("heading", { name: "Credits & Usage" })).toBeVisible();
          await expect(page.getByText("2,480").first()).toBeVisible();
        },
      },
      {
        name: "account",
        urlPattern: /\/account$/,
        go: async () => {
          const menuTrigger = page.locator('button[aria-label*="Open account menu"]').first();
          await expect(menuTrigger).toBeVisible();
          await menuTrigger.click();
          const accountLink = page.getByRole("link", { name: "Account" });
          await expect(accountLink).toBeVisible();
          await accountLink.click();
        },
        ready: async () => {
          await expect(page.getByRole("heading", { level: 1, name: "Account" })).toBeVisible();
        },
      },
      {
        name: "account-about",
        urlPattern: /\/account\/about$/,
        go: async () => {
          const aboutLink = page.locator('a[href="/account/about"]').first();
          await expect(aboutLink).toBeVisible();
          await aboutLink.click();
        },
        ready: async () => {
          await expect(page.getByRole("heading", { level: 1, name: "About & Help" })).toBeVisible();
        },
      },
      {
        name: "not-found",
        urlPattern: /\/no-such-page$/,
        go: async () => {
          await navigateInApp(page, "/no-such-page");
        },
        ready: async () => {
          await expect(page.getByRole("heading", { name: /Page not found/i })).toBeVisible();
        },
      },
    ];

    for (const r of routes) {
      await page.setViewportSize({ width: 1440, height: 900 });
      await r.go();
      await expect(page).toHaveURL(r.urlPattern);
      await r.ready();
      await waitForPageSettled(page);
      await page.mouse.move(10, 10);
      await collectLeakReport(page, whitelist, `${r.name} (1440x900)`);
      if (shouldCapture) {
        await page.screenshot({
          path: path.join(captureDir, `${r.name}-en-1440x900.png`),
          fullPage: true,
        });
      }

      await page.setViewportSize({ width: 1024, height: 768 });
      await r.ready();
      await waitForPageSettled(page);
      await page.mouse.move(10, 10);
      await collectLeakReport(page, whitelist, `${r.name} (1024x768)`);
      if (shouldCapture) {
        await page.screenshot({
          path: path.join(captureDir, `${r.name}-en-1024x768.png`),
          fullPage: true,
        });
      }
    }

    expect(consoleErrors, "Unexpected console/page errors in English walkthrough").toEqual([]);
  });

  test("failed shot with Chinese latest_user_message renders English rate-limit copy and singular count", async ({
    page,
  }) => {
    const whitelist = buildUserContentWhitelist();
    await stubWorkspaceMedia(page);
    await page.route(`**/api/v1/video-projects/${PROJECT_ID}/shots`, async (route) => {
      await route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify({
          project_id: PROJECT_ID,
          total_duration_seconds: 15,
          is_legacy_single_clip: false,
          items: [
            {
              id: "55555555-5555-4555-8555-555555555501",
              position: 1,
              visual_prompt: "清晨办公桌上放置白色便携随行杯，自然光柔和",
              voiceover_text: "早起通勤，一杯热咖啡能撑多久？",
              caption_text: "早起通勤，一杯热咖啡能撑多久？",
              duration_seconds: 3,
              transition_type: "dissolve",
              bound_fact_ids: ["88888888-8888-4888-8888-888888888801"],
              bound_facts: [
                {
                  fact_id: "88888888-8888-4888-8888-888888888801",
                  claim: "6 小时保温",
                  status: "confirmed",
                },
              ],
              status: "succeeded",
              current_version: 1,
              keyframe_url: "/api/v1/media-assets/66666666-6666-4666-8666-666666666601/file",
              clip_url: "/api/v1/media-assets/66666666-6666-4666-8666-666666666611/file",
              credits_used: 100,
              invalidated_downstream: false,
              latest_error_code: null,
              latest_user_message: null,
              updated_at: "2026-12-27T08:01:05Z",
            },
            {
              id: "55555555-5555-4555-8555-555555555502",
              position: 2,
              visual_prompt: "户外登山包侧袋随行杯特写",
              voiceover_text: "双层真空结构，实测 6 小时保持温热。",
              caption_text: "6 小时恒温保温",
              duration_seconds: 3,
              transition_type: "fade",
              bound_fact_ids: ["88888888-8888-4888-8888-888888888801"],
              bound_facts: [
                {
                  fact_id: "88888888-8888-4888-8888-888888888801",
                  claim: "6 小时保温",
                  status: "confirmed",
                },
              ],
              status: "failed",
              current_version: 1,
              keyframe_url: null,
              clip_url: null,
              credits_used: 0,
              invalidated_downstream: false,
              latest_error_code: "VIDEO_PROVIDER_RATE_LIMITED",
              latest_user_message: "当前生成请求较多，已触发频次保护，请稍后重试。",
              updated_at: "2026-12-27T08:01:12Z",
            },
          ],
        }),
      });
    });

    await page.setViewportSize({ width: 1440, height: 900 });
    await page.goto("/create");
    const loginLink = page.getByRole("link", { name: "使用 Sage 账号登录" });
    await expect(loginLink).toBeVisible();
    await loginLink.click();
    await expect(page.getByTestId("create-page")).toBeVisible();
    await switchToEnglishViaMenu(page);

    await page.getByRole("navigation", { name: "Primary navigation" }).getByRole("link", { name: /Projects/ }).click();
    await expect(page.getByTestId("project-list-page")).toBeVisible();
    await expect(page.getByRole("heading", { level: 1, name: "Projects" })).toBeVisible();
    await page.locator(`a[href="/projects/${PROJECT_ID}"]`).first().click();
    await expect(page.getByTestId("project-workspace-page")).toBeVisible();
    await expect(page.getByRole("heading", { level: 1 })).toBeVisible();
    await waitForPageSettled(page);

    await expect(page.getByTestId("partial-failure-banner")).toContainText("1 shot failed");
    await expect(page.getByText(/Too many requests|rate|shortly/i).first()).toBeVisible();
    await collectLeakReport(page, whitelist, "workspace-failed-shot-en (1440x900)");
  });
});
