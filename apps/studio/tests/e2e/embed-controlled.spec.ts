import axe from "axe-core";

import { createFakeHostServer } from "../embed/fake-host-server.mjs";
import { expect, test } from "./fixtures";

const TENANT_ID = "11111111-1111-4111-8111-111111111101";
const CTX = {
  tenant_id: TENANT_ID,
  scope_id: "scope-e2e-demo",
  matter_id: "MAT-E2E-2026-01",
  case_id: "CASE-E2E-01",
  metric_version: "v1.4",
};

test.describe("Controlled embed mode (F5 / AD-9)", () => {
  test("launches from allowlisted fake host, creates project with 5 pointers, and returns immutable deliverable", async ({
    page,
    baseURL,
  }) => {
    const host = await createFakeHostServer({ port: 0, host: "127.0.0.1" });
    const consoleMessages: string[] = [];
    const pageErrors: string[] = [];
    const requests: Array<{ method: string; url: string }> = [];
    let mintedTicket = "";
    let createdProjectId = "";

    page.on("console", (msg) => consoleMessages.push(msg.text()));
    page.on("pageerror", (err) => pageErrors.push(err.message));
    page.on("request", (req) => requests.push({ method: req.method(), url: req.url() }));

    try {
      const studioOrigin = new URL(baseURL ?? "http://127.0.0.1:15175").origin;

      await page.route("**/__test__/mint-ticket", async (route) => {
        const resp = await route.fetch();
        const json = (await resp.json()) as { ticket: string };
        mintedTicket = json.ticket;
        await route.fulfill({ response: resp, json });
      });

      await page.route("**/embed-config.json", async (route) => {
        await route.fulfill({
          status: 200,
          contentType: "application/json",
          body: JSON.stringify({ allowed_frame_ancestors: [host.origin] }),
        });
      });

      await page.route("**/api/v1/studio/video-projects", async (route) => {
        if (route.request().method() === "POST") {
          const resp = await route.fetch();
          const body = (await resp.json()) as { id: string };
          createdProjectId = body.id;
          // Mark mock delivery envelope ready so the handback button becomes active in E2E.
          await route.fulfill({
            status: resp.status(),
            contentType: "application/json",
            body: JSON.stringify({
              ...body,
              status: "completed",
              delivery_envelope_ready: true,
            }),
          });
          return;
        }
        await route.fallback();
      });

      await page.route("**/api/v1/video-projects/*/delivery-envelope", async (route) => {
        await route.fulfill({
          status: 200,
          contentType: "application/json",
          body: JSON.stringify({
            artifact_id: "env-e2e-v1",
            source_project_id: createdProjectId,
            case_id: CTX.case_id,
            stage_id: "STG-05",
            producer_role_label: "视觉视频与素材生产",
            schema_ver: "video-delivery-envelope.v1",
            version: 1,
            supersedes_artifact_id: null,
            content_hash: "c".repeat(64),
            evidence_refs: ["ev-e2e-01"],
            known_unknowns: [],
            acceptance_status: "accepted",
            context_pointers: CTX,
            created_at: "2026-12-31T00:00:00Z",
          }),
        });
      });

      await page.setViewportSize({ width: 1440, height: 900 });
      const hostUrl =
        `${host.url}/?target_origin=${encodeURIComponent(studioOrigin)}` +
        `&embed_path=/embed-studio&autolaunch=1` +
        `&tenant_id=${encodeURIComponent(CTX.tenant_id)}` +
        `&scope_id=${encodeURIComponent(CTX.scope_id)}` +
        `&matter_id=${encodeURIComponent(CTX.matter_id)}` +
        `&case_id=${encodeURIComponent(CTX.case_id)}` +
        `&metric_version=${encodeURIComponent(CTX.metric_version)}`;

      await page.goto(hostUrl);

      const frame = page.frameLocator("#studio-frame");
      await expect(frame.getByTestId("embed-onboarding-card")).toBeVisible();
      await expect(frame.getByTestId("embed-source-summary")).toContainText(CTX.matter_id);
      await expect(frame.getByTestId("embed-source-summary")).not.toContainText(TENANT_ID);

      // Invalid message from host is silently ignored.
      await page.getByRole("button", { name: "发送非法消息" }).click();
      await expect(frame.getByTestId("embed-onboarding-card")).toBeVisible();

      // View read-only source context dialog.
      await frame.getByTestId("embed-view-context-btn").click();
      await expect(frame.getByRole("dialog")).toContainText("嵌入模式仅支持只读查看，不修改工单状态");
      await page.keyboard.press("Escape");
      await expect(frame.getByRole("dialog")).toBeHidden();

      // Verify zero overflow, zero native controls, and zero axe violations inside embedded frame at 1440x900 & 1024x768.
      for (const vp of [
        { width: 1440, height: 900 },
        { width: 1024, height: 768 },
      ]) {
        await page.setViewportSize(vp);
        const childFrame = page.frame({ url: /\/embed-studio/ });
        expect(childFrame).not.toBeNull();
        const checks = await childFrame!.evaluate(async (axeSource) => {
          if (!(window as unknown as { axe?: typeof axe }).axe) {
            new Function(axeSource)();
          }
          const runAxe = (window as unknown as { axe: typeof axe }).axe;
          const res = await runAxe.run(document.body);
          return {
            overflow: document.documentElement.scrollWidth - document.documentElement.clientWidth,
            nativeSelect: document.querySelectorAll("select").length,
            nativeCheckbox: document.querySelectorAll('input[type="checkbox"]').length,
            nativeRadio: document.querySelectorAll('input[type="radio"]').length,
            axeViolations: res.violations.map((v) => v.id),
          };
        }, axe.source);
        expect(checks.overflow).toBe(0);
        expect(checks.nativeSelect).toBe(0);
        expect(checks.nativeCheckbox).toBe(0);
        expect(checks.nativeRadio).toBe(0);
        expect(checks.axeViolations).toEqual([]);
      }

      // Create project with the five context pointers.
      await page.setViewportSize({ width: 1440, height: 900 });
      await frame.getByLabel("项目标题").fill("F5 Embed E2E Video");
      await frame.getByTestId("embed-create-project-btn").click();
      await expect(frame.getByTestId("embed-project-card")).toBeVisible();
      await expect(frame.getByTestId("embed-card-return-btn")).toBeEnabled();

      // Return immutable deliverable reference to host.
      await frame.getByTestId("embed-card-return-btn").click();
      await expect(frame.getByTestId("embed-return-success")).toBeVisible();
      await expect(page.locator("#handshake-status")).toHaveText("已收到不可变交付物");

      const deliverableText = (await page.locator("#deliverable-output").textContent()) ?? "";
      const deliverable = JSON.parse(deliverableText);
      expect(deliverable.artifact_id).toBe("env-e2e-v1");
      expect(deliverable.source_project_id).toBe(createdProjectId);
      expect(deliverable.context_pointers).toEqual(CTX);
      expect(deliverableText).not.toContain("delivery_envelope_url");
      expect(deliverableText).not.toContain("delivery_bundle_url");
      expect(deliverableText).not.toContain(mintedTicket);

      // Assert zero ticket-status mutations and zero forbidden API prefixes.
      for (const req of requests) {
        expect(req.url).not.toContain("/api/desktop/v1");
        expect(req.url).not.toContain("/mcp/v1");
        expect(req.url).not.toMatch(/\/matters?\/|\/tickets?\//);
      }

      // Assert zero token leakage in storage, cookies, or console messages.
      const childFrame = page.frame({ url: /\/embed-studio/ });
      const hygiene = await childFrame!.evaluate(() => ({
        localKeys: Object.keys(window.localStorage),
        sessionKeys: Object.keys(window.sessionStorage),
        cookies: document.cookie,
        href: window.location.href,
      }));
      expect(JSON.stringify(hygiene)).not.toContain(mintedTicket);
      expect(hygiene.localKeys).toEqual([]);
      expect(hygiene.sessionKeys).toEqual([]);
      expect(consoleMessages.join("\n")).not.toContain(mintedTicket);
      expect(pageErrors).toEqual([]);
    } finally {
      await host.close();
    }
  });

  test("rejects non-allowlisted host, URL credential params, and ticket replay without redirecting to /login", async ({
    page,
    baseURL,
  }) => {
    const allowedHost = await createFakeHostServer({ port: 0, host: "127.0.0.1" });
    const evilHost = await createFakeHostServer({ port: 0, host: "127.0.0.1" });

    try {
      const studioOrigin = new URL(baseURL ?? "http://127.0.0.1:15175").origin;

      // 1. URL carrying forbidden credential param is sanitized immediately and blocked.
      await page.goto(`${studioOrigin}/embed-studio?token=ephemeral-leak-check`);
      await expect(page.getByRole("alert")).toContainText("检测到地址包含禁止参数，已中止加载");
      expect(page.url()).not.toContain("ephemeral-leak-check");
      expect(page.url()).not.toContain("?");

      // 2. Non-allowlisted host origin is blocked.
      await page.route("**/embed-config.json", async (route) => {
        await route.fulfill({
          status: 200,
          contentType: "application/json",
          body: JSON.stringify({ allowed_frame_ancestors: [allowedHost.origin] }),
        });
      });

      await page.goto(
        `${evilHost.url}/?target_origin=${encodeURIComponent(studioOrigin)}&embed_path=/embed-studio&autolaunch=1`,
      );
      const evilFrame = page.frameLocator("#studio-frame");
      await expect(evilFrame.getByRole("alert")).toContainText("当前宿主来源未获授权");

      // 3. Ticket replay returns expired card and does NOT redirect to /login.
      let callCount = 0;
      await page.route("**/api/v1/auth/exchange", async (route) => {
        callCount += 1;
        await route.fulfill({
          status: 401,
          contentType: "application/problem+json",
          body: JSON.stringify({
            type: "/problems/ticket-already-used",
            title: "Launch ticket already used",
            status: 401,
            detail: "Already redeemed.",
            code: "TICKET_ALREADY_USED",
            request_id: "req-e2e-replay",
          }),
        });
      });

      // Verify postMessage never uses wildcard targetOrigin '*'.
      const wildcardCalls: string[] = [];
      await page.addInitScript(() => {
        const origPost = Window.prototype.postMessage;
        const wrappedPost = function (this: Window, ...args: unknown[]) {
          const [message, targetOriginOrOptions] = args;
          if (targetOriginOrOptions === "*") {
            (window as unknown as { __wildcardPost?: string[] }).__wildcardPost = [
              ...((window as unknown as { __wildcardPost?: string[] }).__wildcardPost ?? []),
              JSON.stringify(message),
            ];
          }
          return origPost.apply(this, args as Parameters<typeof origPost>);
        };
        Window.prototype.postMessage = wrappedPost as typeof Window.prototype.postMessage;
      });

      await page.goto(
        `${allowedHost.url}/?target_origin=${encodeURIComponent(studioOrigin)}&embed_path=/embed-studio&autolaunch=1&replay=1`,
      );
      const okFrame = page.frameLocator("#studio-frame");
      await expect(okFrame.getByRole("alert")).toContainText("嵌入凭证已失效，请从宿主重新打开");
      expect(callCount).toBeGreaterThanOrEqual(1);
      expect(page.frame({ url: /\/embed-studio/ })?.url()).not.toContain("/login");

      const recordedWildcards = await page
        .frame({ url: /\/embed-studio/ })
        ?.evaluate(() => (window as unknown as { __wildcardPost?: string[] }).__wildcardPost ?? []);
      expect(recordedWildcards ?? wildcardCalls).toEqual([]);
    } finally {
      await allowedHost.close();
      await evilHost.close();
    }
  });
});
