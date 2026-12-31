import { createRequire } from "node:module";
import { expect, test, type Page } from "./fixtures";

const require = createRequire(import.meta.url);
const axeSource: string = require("axe-core").source;

const PROJECT_ID = "22222222-2222-4222-8222-222222222201";
const PRODUCT_ID = "33333333-3333-4333-8333-333333333301";
const FACT_ID = "88888888-8888-4888-8888-888888888801";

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

async function assertRedlines(page: Page) {
  const metrics = await page.evaluate(() => ({
    overflow: document.documentElement.scrollWidth > window.innerWidth,
    scrollWidth: document.documentElement.scrollWidth,
    innerWidth: window.innerWidth,
    nativeControls: document.querySelectorAll('select, input[type="checkbox"], input[type="radio"]')
      .length,
    reservedText: /敬请期待|Coming Soon|爆款复刻|批量任务|Reference Remake|Batch Runs/i.test(
      document.body.innerText,
    ),
  }));
  expect(
    metrics.overflow,
    `horizontal overflow: ${metrics.scrollWidth} > ${metrics.innerWidth}`,
  ).toBe(false);
  expect(metrics.nativeControls).toBe(0);
  expect(metrics.reservedText).toBe(false);
  await assertZeroAxeViolations(page);
}

async function assertCleanBrowserStorage(page: Page) {
  const findings = await page.evaluate(async () => {
    const tokenKeyRe = /token|bearer|jwt|secret|session|cookie|auth|csrf/i;
    const issues: string[] = [];
    for (let i = 0; i < window.localStorage.length; i += 1) {
      const k = window.localStorage.key(i) ?? "";
      const v = window.localStorage.getItem(k) ?? "";
      if (tokenKeyRe.test(k) || tokenKeyRe.test(v)) issues.push(`localStorage:${k}`);
    }
    for (let i = 0; i < window.sessionStorage.length; i += 1) {
      const k = window.sessionStorage.key(i) ?? "";
      const v = window.sessionStorage.getItem(k) ?? "";
      if (tokenKeyRe.test(k) || tokenKeyRe.test(v)) issues.push(`sessionStorage:${k}`);
    }
    if (document.cookie.trim().length > 0) issues.push(`cookie:${document.cookie}`);
    return issues;
  });
  expect(findings).toEqual([]);
}

function makeShot(i: number, status = "pending", creditsUsed = 0) {
  const pos = i + 1;
  return {
    id: `55555555-5555-4555-8555-55555555${String(pos).padStart(4, "0")}`,
    position: pos,
    visual_prompt: `镜头 ${pos} 画面描述`,
    voiceover_text: `镜头 ${pos} 口播文案`,
    caption_text: `镜头 ${pos} 字幕`,
    duration_seconds: 3,
    transition_type: "dissolve",
    bound_fact_ids: [FACT_ID],
    bound_facts: [{ fact_id: FACT_ID, claim: "6 小时保温", status: "confirmed" }],
    status,
    current_version: 1,
    keyframe_url: null,
    clip_url: null,
    credits_used: creditsUsed,
    invalidated_downstream: false,
    latest_error_code: null as string | null,
    latest_user_message: null as string | null,
    updated_at: "2026-12-27T08:00:05Z",
  };
}

test("full workspace lifecycle: edit shot, approve gate, generate all, partial fail, regen, assemble, review, preview, leave/return, dual-viewport redlines", async ({
  page,
}) => {
  const consoleErrors: string[] = [];
  const pageErrors: string[] = [];
  const forbiddenRequests: string[] = [];
  const authHeaderRequests: string[] = [];
  let expectAuthProbes = true;

  page.on("request", (req) => {
    const url = req.url();
    if (url.includes("/api/desktop/v1") || url.includes("/mcp/v1")) forbiddenRequests.push(url);
    if ("authorization" in req.headers()) authHeaderRequests.push(url);
  });
  page.on("console", (msg) => {
    if (msg.type() !== "error") return;
    const text = msg.text();
    if (expectAuthProbes && text.includes("401 (Unauthorized)")) return;
    if (text.includes("ERR_CONTENT_LENGTH_MISMATCH") || text.includes("NotSupportedError")) return;
    consoleErrors.push(text);
  });
  page.on("pageerror", (err) => pageErrors.push(String(err)));

  // Stateful mock backend scoped strictly to this test.
  const project = {
    id: PROJECT_ID,
    title: "Northwind 便携恒温随行杯 15秒竖版",
    status: "awaiting_gate",
    target_duration_seconds: 15,
    aspect_ratio: "9:16",
    storyboard_id: "44444444-4444-4444-8444-444444444401",
    product_id: PRODUCT_ID,
    product_title: "Northwind 便携恒温随行杯",
    fast_mode: false,
    is_archived: false,
    is_legacy_single_clip: false,
    gates: [
      { gate_key: "script", status: "awaiting_decision", updated_at: "2026-12-27T08:00:05Z" },
      { gate_key: "keyframes", status: "pending", updated_at: null },
      { gate_key: "clips", status: "pending", updated_at: null },
      { gate_key: "final", status: "pending", updated_at: null },
    ],
    credits_reserved: 0,
    credits_settled: 0,
    credits_released: 0,
    provisional: true,
    latest_event_sequence: 2,
    final_video_url: null as string | null,
    delivery_envelope_ready: false,
    context_pointers: {
      tenant_id: "11111111-1111-4111-8111-111111111101",
      scope_id: null,
      matter_id: null,
      case_id: null,
      metric_version: null,
    },
    created_at: "2026-12-27T08:00:00Z",
    updated_at: "2026-12-27T08:00:05Z",
  };

  let shots = [0, 1, 2, 3, 4].map((i) => makeShot(i));
  let phase: "initial" | "partial_fail" | "assembled" = "initial";

  await page.route(`**/api/v1/studio/video-projects/${PROJECT_ID}`, async (route) => {
    await route.fulfill({ json: project });
  });

  await page.route(`**/api/v1/video-projects/${PROJECT_ID}/shots`, async (route) => {
    if (route.request().method() === "GET") {
      await route.fulfill({
        json: {
          project_id: PROJECT_ID,
          total_duration_seconds: shots.reduce((s, x) => s + x.duration_seconds, 0),
          is_legacy_single_clip: false,
          items: shots,
        },
      });
      return;
    }
    await route.continue();
  });

  await page.route(`**/api/v1/video-projects/${PROJECT_ID}/shots/*`, async (route) => {
    const req = route.request();
    const url = req.url();
    if (req.method() === "PATCH") {
      const id = url.split("/").pop() ?? "";
      const body = req.postDataJSON() as Record<string, unknown>;
      shots = shots.map((s) =>
        s.id === id
          ? {
              ...s,
              voiceover_text:
                typeof body.voiceover_text === "string" ? body.voiceover_text : s.voiceover_text,
              invalidated_downstream: true,
            }
          : s,
      );
      const updated = shots.find((s) => s.id === id);
      await route.fulfill({ json: updated });
      return;
    }
    await route.continue();
  });

  await page.route(`**/api/v1/video-projects/${PROJECT_ID}/shots/*/versions`, async (route) => {
    await route.fulfill({ json: { items: [], next_cursor: null, has_more: false } });
  });

  await page.route(`**/api/v1/video-projects/${PROJECT_ID}/gates/*`, async (route) => {
    const gateKey = route.request().url().split("/").pop() ?? "script";
    project.gates = project.gates.map((g) =>
      g.gate_key === gateKey
        ? { ...g, status: "approved", updated_at: "2026-12-27T08:00:30Z" }
        : g,
    );
    project.status = "awaiting_gate";
    project.latest_event_sequence += 1;
    await route.fulfill({ json: project });
  });

  await page.route(`**/api/v1/video-projects/${PROJECT_ID}/shots/generate-all`, async (route) => {
    phase = "partial_fail";
    shots = shots.map((s, idx) =>
      idx === 2
        ? {
            ...s,
            status: "failed",
            credits_used: 0,
            latest_error_code: "SHOT_GENERATION_FAILED",
            latest_user_message: "画面生成未成功，本次预扣点数已自动退回",
          }
        : { ...s, status: "succeeded", credits_used: 100 },
    );
    project.credits_settled = 400;
    project.credits_released = 100;
    project.credits_reserved = 0;
    project.status = "running";
    project.latest_event_sequence += 1;
    await route.fulfill({
      status: 202,
      json: { project_id: PROJECT_ID, dispatched: [], total_credits_reserved: 500, provisional: true },
    });
  });

  await page.route(`**/api/v1/video-projects/${PROJECT_ID}/shots/*/regenerate`, async (route) => {
    const id = route.request().url().split("/").slice(-2)[0];
    shots = shots.map((s) =>
      s.id === id
        ? {
            ...s,
            status: "succeeded",
            current_version: 2,
            credits_used: 100,
            latest_error_code: null,
            latest_user_message: null,
          }
        : s,
    );
    project.credits_settled = 500;
    project.status = "running";
    await route.fulfill({
      status: 202,
      json: { project_id: PROJECT_ID, shot_id: id, version: 2, status: "succeeded", credits_reserved: 100, provisional: true },
    });
  });

  await page.route(`**/api/v1/video-projects/${PROJECT_ID}/assemble`, async (route) => {
    phase = "assembled";
    project.status = "completed";
    project.credits_settled = 520;
    project.final_video_url = `/api/v1/video-projects/${PROJECT_ID}/artifact`;
    project.delivery_envelope_ready = true;
    project.gates = project.gates.map((g) => ({ ...g, status: "approved" }));
    await route.fulfill({
      status: 202,
      json: { project_id: PROJECT_ID, status: "completed", credits_reserved: 20, provisional: true },
    });
  });

  await page.route(`**/api/v1/video-projects/${PROJECT_ID}/review`, async (route) => {
    await route.fulfill({
      json: {
        project_id: PROJECT_ID,
        verdict: "pass",
        checks: [
          {
            key: "duration_tolerance",
            label: "成片时长达标",
            status: "pass",
            detail: "实际时长 15 秒，符合目标规格",
            observed: 15,
            threshold: 15,
          },
          {
            key: "fact_traceability",
            label: "卖点可追溯",
            status: "pass",
            detail: "全部口播与字幕均对应已确认卖点",
            observed: true,
            threshold: true,
          },
        ],
        artifact_present: true,
        subtitle_present: true,
        created_at: "2026-12-27T08:02:55Z",
      },
    });
  });

  await page.route(`**/api/v1/video-projects/${PROJECT_ID}/delivery-envelope`, async (route) => {
    await route.fulfill({
      json: {
        artifact_id: "env-demo-2222-v1",
        source_project_id: PROJECT_ID,
        case_id: "case-demo-01",
        stage_id: "STG-05",
        producer_role_label: "视觉视频与素材生产",
        schema_ver: "video-delivery-envelope.v1",
        version: 1,
        supersedes_artifact_id: null,
        content_hash: "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa",
        evidence_refs: ["review:demo"],
        known_unknowns: ["本样例为合成演示数据"],
        acceptance_status: "accepted",
        context_pointers: project.context_pointers,
        created_at: "2026-12-27T08:03:00Z",
      },
    });
  });

  const minimalMp4 = Buffer.from(
    "AAAAHGZ0eXBpc29tAAACAGlzb21pc28ybXA0MQAAAHRtb292AAAAbG12aGQAAAAAAAAAAAAAAAAAAAPoAAA6mAABAAABAAAAAAAAAAAAAAAAAQAAAAAAAAAAAAAAAAAAAAEAAAAAAAAAAAAAAAAAAEAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAC",
    "base64",
  );
  await page.route(`**/api/v1/video-projects/${PROJECT_ID}/artifact*`, async (route) => {
    await route.fulfill({ status: 200, contentType: "video/mp4", body: minimalMp4 });
  });

  await page.route(`**/api/v1/video-projects/${PROJECT_ID}/events/stream*`, async (route) => {
    await route.fulfill({
      status: 200,
      headers: { "Content-Type": "text/event-stream; charset=utf-8" },
      body: ": keep-alive\n\n",
    });
  });

  // 1. Login and land on workspace at 1440x900
  await page.setViewportSize({ width: 1440, height: 900 });
  await page.goto(`/projects/${PROJECT_ID}`);
  await page.getByRole("link", { name: "使用 Sage 账号登录" }).click();
  await expect(page).toHaveURL(new RegExp(`/projects/${PROJECT_ID}$`));
  expectAuthProbes = false;

  await expect(page.getByTestId("project-workspace-page")).toBeVisible();
  await expect(page.getByRole("list", { name: "四道人工闸门进度" })).toBeVisible();
  await assertRedlines(page);
  await assertCleanBrowserStorage(page);

  // 2. Edit shot 1 copy in drawer & check redlines at 1024x768 too
  await page.getByTestId(`shot-edit-${shots[0].id}`).click();
  await expect(page.getByTestId("shot-detail-drawer")).toBeVisible();
  await page.getByLabel("口播文案").fill("全新通勤保温体验");
  await assertRedlines(page);
  await page.setViewportSize({ width: 1024, height: 768 });
  await assertRedlines(page);
  await page.getByTestId("drawer-save-btn").click();
  await page.keyboard.press("Escape");
  await expect(page.getByTestId("shot-detail-drawer")).toHaveCount(0);
  await page.setViewportSize({ width: 1440, height: 900 });

  // 3. Approve script gate
  await page.getByTestId("gate-approve-script").click();
  await expect(page.locator('[data-gate-key="script"]')).toHaveAttribute(
    "data-gate-status",
    "approved",
  );

  // 4. Generate all -> partial fail on shot 3 (current project must NOT duplicate GlobalTaskBar card)
  await page.getByTestId("btn-generate-all").click();
  await expect(page.getByTestId("partial-failure-banner")).toBeVisible();
  await expect(page.getByRole("region", { name: "后台任务状态" })).toHaveCount(0);
  expect(phase).toBe("partial_fail");

  // 5. Leave to /assets while running (with 1 failed shot) -> collapsed pill with status word -> expand persists to /billing -> return
  await page.getByRole("navigation", { name: "主导航" }).getByRole("link", { name: /资产库/ }).click();
  await expect(page).toHaveURL(/\/assets$/);
  await expect(page.getByRole("heading", { level: 1, name: "资产库" })).toBeVisible();
  const taskBar = page.getByRole("region", { name: "后台任务状态" });
  await expect(taskBar).toBeVisible();
  const pill = taskBar.getByRole("button", { name: /生成中/ });
  await expect(pill).toHaveAttribute("aria-expanded", "false");
  await pill.click();
  await expect(taskBar.getByRole("button", { name: "收起" })).toHaveAttribute("aria-expanded", "true");

  // Navigate to /billing and verify expanded state persists across route change
  await page.getByRole("navigation", { name: "主导航" }).getByRole("link", { name: /用量与点数/ }).click();
  await expect(page).toHaveURL(/\/billing$/);
  await expect(page.getByRole("heading", { level: 1, name: "用量与点数" })).toBeVisible();
  await expect(taskBar.getByRole("button", { name: "收起" })).toHaveAttribute("aria-expanded", "true");

  await taskBar.getByRole("link", { name: "返回项目" }).click();
  await expect(page).toHaveURL(new RegExp(`/projects/${PROJECT_ID}$`));
  await expect(page.getByTestId("project-workspace-page")).toBeVisible();

  // 6. Regenerate shot 3 to v2 -> assemble -> quality review pass -> preview -> captions toggle -> delivery info
  await page.getByTestId(`shot-regen-${shots[2].id}`).click();
  await expect(page.getByTestId("btn-assemble-video")).toBeVisible();
  await page.getByTestId("btn-assemble-video").click();
  const assembleDialog = page.getByRole("dialog");
  await assembleDialog.getByRole("button", { name: "开始合成" }).click();

  await expect(page.getByTestId("final-delivery-section")).toBeVisible();
  expect(phase).toBe("assembled");
  await expect(page.getByTestId("auto-saved-assets-badge")).toHaveText(/已自动存入资产库/);
  await expect(page.getByRole("button", { name: /存入资产库/ })).toHaveCount(0);

  // Caption toggle on custom player
  await page.getByRole("button", { name: "关闭字幕" }).click();
  await expect(page.getByRole("button", { name: "开启字幕" })).toBeVisible();

  // Delivery info dialog
  await page.getByTestId("btn-open-delivery-info").click();
  await expect(page.getByTestId("delivery-info-content")).toBeVisible();
  await page.keyboard.press("Escape");

  // Dual viewport final redlines
  await assertRedlines(page);
  await page.setViewportSize({ width: 1024, height: 768 });
  await assertRedlines(page);

  await assertCleanBrowserStorage(page);
  expect(forbiddenRequests).toEqual([]);
  expect(authHeaderRequests).toEqual([]);
  expect(consoleErrors).toEqual([]);
  expect(pageErrors).toEqual([]);
});

test("30-shot storyboard renders smoothly and never fetches off-screen videos", async ({
  page,
}) => {
  const offscreenMediaRequests: string[] = [];
  const thirtyShots = Array.from({ length: 30 }, (_, i) => ({
    ...makeShot(i, "succeeded", 100),
    keyframe_url: null,
    clip_url: `/api/v1/media-assets/clip-${i + 1}/file`,
  }));

  page.on("request", (req) => {
    if (req.url().includes("/api/v1/media-assets/clip-")) {
      offscreenMediaRequests.push(req.url());
    }
  });

  await page.route(`**/api/v1/studio/video-projects/${PROJECT_ID}`, async (route) => {
    await route.fulfill({
      json: {
        id: PROJECT_ID,
        title: "30镜头性能验证项目",
        status: "running",
        target_duration_seconds: 30,
        aspect_ratio: "9:16",
        storyboard_id: "44444444-4444-4444-8444-444444444401",
        product_id: PRODUCT_ID,
        product_title: "Northwind 便携恒温随行杯",
        fast_mode: false,
        is_archived: false,
        is_legacy_single_clip: false,
        gates: [
          { gate_key: "script", status: "approved", updated_at: "2026-12-27T08:00:05Z" },
          { gate_key: "keyframes", status: "approved", updated_at: "2026-12-27T08:00:05Z" },
          { gate_key: "clips", status: "awaiting_decision", updated_at: "2026-12-27T08:00:05Z" },
          { gate_key: "final", status: "pending", updated_at: null },
        ],
        credits_reserved: 0,
        credits_settled: 3000,
        credits_released: 0,
        provisional: true,
        latest_event_sequence: 5,
        final_video_url: null,
        delivery_envelope_ready: false,
        context_pointers: {
          tenant_id: "11111111-1111-4111-8111-111111111101",
          scope_id: null,
          matter_id: null,
          case_id: null,
          metric_version: null,
        },
        created_at: "2026-12-27T08:00:00Z",
        updated_at: "2026-12-27T08:00:05Z",
      },
    });
  });

  await page.route(`**/api/v1/video-projects/${PROJECT_ID}/shots`, async (route) => {
    await route.fulfill({
      json: {
        project_id: PROJECT_ID,
        total_duration_seconds: 90,
        is_legacy_single_clip: false,
        items: thirtyShots,
      },
    });
  });

  await page.route(`**/api/v1/video-projects/${PROJECT_ID}/shots/order`, async (route) => {
    const body = route.request().postDataJSON() as { shot_ids: string[] };
    const map = new Map(thirtyShots.map((s) => [s.id, s]));
    await route.fulfill({
      json: {
        project_id: PROJECT_ID,
        total_duration_seconds: 90,
        is_legacy_single_clip: false,
        items: body.shot_ids.map((id, idx) => ({ ...map.get(id)!, position: idx + 1 })),
      },
    });
  });

  await page.route(`**/api/v1/video-projects/${PROJECT_ID}/events/stream*`, async (route) => {
    await route.fulfill({
      status: 200,
      headers: { "Content-Type": "text/event-stream; charset=utf-8" },
      body: ": keep-alive\n\n",
    });
  });

  await page.setViewportSize({ width: 1440, height: 900 });
  const t0 = Date.now();
  await page.goto(`/projects/${PROJECT_ID}`);
  await page.getByRole("link", { name: "使用 Sage 账号登录" }).click();
  await expect(page).toHaveURL(new RegExp(`/projects/${PROJECT_ID}$`));
  await expect(page.getByTestId("project-workspace-page")).toBeVisible();
  await expect(page.getByTestId(/^shot-card-/)).toHaveCount(30);
  const renderMs = Date.now() - t0;

  // Scroll storyboard strip and measure
  const scrollStart = Date.now();
  const strip = page.getByTestId("storyboard-scroll-strip");
  await strip.evaluate((el) => {
    el.scrollLeft = el.scrollWidth;
  });
  await expect.poll(() => strip.evaluate((el) => el.scrollLeft)).toBeGreaterThan(0);
  const scrollMs = Date.now() - scrollStart;

  // Return to start and reorder shot 1 -> position 2 via keyboard icon button
  await page.getByTestId("storyboard-scroll-strip").evaluate((el) => {
    el.scrollLeft = 0;
  });
  const reorderStart = Date.now();
  await page.getByTestId(`shot-move-next-${thirtyShots[0].id}`).click();
  await expect(page.getByTestId(`shot-card-${thirtyShots[0].id}`)).toHaveAttribute(
    "data-shot-position",
    "2",
  );
  const reorderMs = Date.now() - reorderStart;

  console.log(
    `[PERF-30-SHOTS] renderMs=${renderMs} scrollMs=${scrollMs} reorderMs=${reorderMs} offscreenVideoRequests=${offscreenMediaRequests.length}`,
  );
  expect(offscreenMediaRequests).toEqual([]);
  expect(reorderMs).toBeLessThan(2000);
});

test("F-ACC-007 single SSE connection completes 3 shots and reveals Assemble button without reload", async ({
  page,
}) => {
  const ssePid = "22222222-2222-4222-8222-222222222207";
  const shots = [0, 1, 2].map((i) => makeShot(i, "generating", 0));
  const project = {
    id: ssePid,
    title: "三镜头 SSE 合成验证",
    status: "running",
    target_duration_seconds: 15,
    aspect_ratio: "9:16",
    storyboard_id: "44444444-4444-4444-8444-444444444401",
    product_id: PRODUCT_ID,
    product_title: "Northwind 便携恒温随行杯",
    fast_mode: false,
    is_archived: false,
    is_legacy_single_clip: false,
    gates: [
      { gate_key: "script", status: "approved", updated_at: "2026-12-31T08:00:00Z" },
      { gate_key: "keyframes", status: "approved", updated_at: "2026-12-31T08:00:00Z" },
      { gate_key: "clips", status: "pending", updated_at: null },
      { gate_key: "final", status: "pending", updated_at: null },
    ],
    credits_reserved: 300,
    credits_settled: 0,
    credits_released: 0,
    provisional: true,
    latest_event_sequence: 1,
    final_video_url: null,
    delivery_envelope_ready: false,
    context_pointers: {
      tenant_id: "11111111-1111-4111-8111-111111111101",
      scope_id: null,
      matter_id: null,
      case_id: null,
      metric_version: null,
    },
    created_at: "2026-12-31T08:00:00Z",
    updated_at: "2026-12-31T08:00:00Z",
  };
  let sseOpenCount = 0;

  await page.route(`**/api/v1/studio/video-projects/${ssePid}`, async (route) => {
    await route.fulfill({ json: project });
  });
  await page.route(`**/api/v1/video-projects/${ssePid}/shots`, async (route) => {
    await route.fulfill({
      json: {
        project_id: ssePid,
        total_duration_seconds: 9,
        is_legacy_single_clip: false,
        items: shots,
      },
    });
  });
  await page.route(`**/api/v1/video-projects/${ssePid}/events/stream*`, async (route) => {
    sseOpenCount += 1;
    if (sseOpenCount > 1) {
      await route.fulfill({
        status: 429,
        contentType: "application/problem+json",
        body: JSON.stringify({
          type: "/problems/rate-limited",
          title: "Too many active streams",
          status: 429,
          detail: "Maximum concurrent progress streams (5) reached.",
          code: "RATE_LIMITED",
          request_id: "req-e2e-429",
        }),
      });
      return;
    }
    let seq = 2;
    const frames: string[] = [];
    for (const shot of shots) {
      const startEvt = {
        sequence: seq++,
        event_type: "shot.generation_started",
        project_id: ssePid,
        occurred_at: "2026-12-31T08:00:01Z",
        payload: { shot_id: shot.id, version: 1 },
      };
      const progEvt = {
        sequence: seq++,
        event_type: "shot.progress",
        project_id: ssePid,
        occurred_at: "2026-12-31T08:00:02Z",
        payload: { shot_id: shot.id, version: 1, stage: "video", progress_percent: 75 },
      };
      const okEvt = {
        sequence: seq++,
        event_type: "shot.succeeded",
        project_id: ssePid,
        occurred_at: "2026-12-31T08:00:03Z",
        payload: { shot_id: shot.id, version: 1, duration_seconds: 3, credits_settled: 100 },
      };
      shot.status = "succeeded";
      shot.credits_used = 100;
      project.latest_event_sequence = okEvt.sequence;
      for (const e of [startEvt, progEvt, okEvt]) {
        frames.push(`id: ${e.sequence}\nevent: ${e.event_type}\nretry: 5000\ndata: ${JSON.stringify(e)}\n\n`);
      }
    }
    await route.fulfill({
      status: 200,
      headers: { "Content-Type": "text/event-stream; charset=utf-8" },
      body: frames.join(""),
    });
  });

  const rawChunkDelayMs = Number(process.env.STUDIO_E2E_CHUNK_DELAY_MS ?? "0");
  const sseAssembleTimeoutMs =
    Number.isFinite(rawChunkDelayMs) && rawChunkDelayMs > 0
      ? Math.max(20_000, 10_000 + rawChunkDelayMs * 8)
      : 15_000;
  await page.setViewportSize({ width: 1440, height: 900 });
  await page.goto(`/projects/${ssePid}`);
  await page.getByRole("link", { name: "使用 Sage 账号登录" }).click();
  await expect(page.getByTestId("btn-assemble-video")).toBeVisible({ timeout: sseAssembleTimeoutMs });
  expect(sseOpenCount).toBe(1);
});

test("INFO-01 OfflineBanner appears within 1.5s when network drops and clears on reconnect", async ({
  page,
  context,
}) => {
  await page.setViewportSize({ width: 1440, height: 900 });
  await page.goto("/assets");
  await page.getByRole("link", { name: "使用 Sage 账号登录" }).click();
  await expect(page.getByRole("heading", { level: 1, name: "资产库" })).toBeVisible();
  await expect(page.getByTestId("offline-banner")).toHaveCount(0);

  await context.setOffline(true);
  await page.getByRole("button", { name: "刷新列表" }).click();
  await expect(page.getByTestId("offline-banner")).toBeVisible({ timeout: 1500 });

  await context.setOffline(false);
  await expect(page.getByTestId("offline-banner")).toHaveCount(0, { timeout: 5000 });
});
