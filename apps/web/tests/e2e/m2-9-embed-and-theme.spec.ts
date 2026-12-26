import fs from "node:fs";
import http from "node:http";
import path from "node:path";

import { expect, test } from "@playwright/test";

import {
  E2E_BILLING_ACCOUNT_ID,
  getE2eAuthHeaders,
  mintE2eBearerToken,
} from "./auth";

const FIXTURE_HTML = fs.readFileSync(
  path.resolve(process.cwd(), "tests/e2e/fixtures/mock-sage-host.html"),
  "utf-8",
);

const ALLOWED_HOST_PORT = 15179;
const UNLISTED_HOST_PORT = 15180;

function startHostServer(port: number): Promise<http.Server> {
  return new Promise((resolve, reject) => {
    const server = http.createServer((_req, res) => {
      res.writeHead(200, { "Content-Type": "text/html; charset=utf-8" });
      res.end(FIXTURE_HTML);
    });
    server.on("error", reject);
    server.listen(port, "127.0.0.1", () => resolve(server));
  });
}

function stopServer(server: http.Server | null): Promise<void> {
  if (!server) return Promise.resolve();
  return new Promise((resolve) => server.close(() => resolve()));
}

test.describe("M2-9 controlled embedding & theme", () => {
  let allowedServer: http.Server | null = null;
  let unlistedServer: http.Server | null = null;

  test.beforeAll(async () => {
    allowedServer = await startHostServer(ALLOWED_HOST_PORT);
    unlistedServer = await startHostServer(UNLISTED_HOST_PORT);
  });

  test.afterAll(async () => {
    await stopServer(allowedServer);
    await stopServer(unlistedServer);
  });

  test("allowlisted host opens all 3 sub-workbenches via zero-credential matter_ref; unlisted host is blocked by CSP frame-ancestors", async ({
    page,
    request,
  }) => {
    const baseURL = process.env.E2E_BASE_URL ?? "http://127.0.0.1:5173";
    const targetOrigin = new URL(baseURL).origin;
    const authHeaders = await getE2eAuthHeaders();
    const bearerToken = await mintE2eBearerToken();
    const billingAccountId = E2E_BILLING_ACCOUNT_ID;

    const pageErrors: string[] = [];
    const consoleErrors: string[] = [];
    page.on("pageerror", (err) => pageErrors.push(String(err)));
    page.on("console", (msg) => {
      if (msg.type() === "error") consoleErrors.push(msg.text());
    });

    // Ensure embed fixture exists: create a video project.
    const projRes = await request.post("/api/desktop/v1/video-projects", {
      headers: authHeaders,
      data: {
        scene_key: "fast_mode",
        title: "M2-9 Embed Review Project",
        brief: { prompt: "M2-9 embed review video draft" },
      },
    });
    expect(projRes.ok(), `create video project failed: ${projRes.status()}`).toBe(true);
    const project = (await projRes.json()) as { id: string };

    // Helper to mint a fresh one-time matter_ref claim.
    async function mintClaim(payload: Record<string, unknown>) {
      const res = await request.post("/api/desktop/v1/embed/claims", {
        headers: authHeaders,
        data: payload,
      });
      expect(res.status()).toBe(201);
      return (await res.json()) as { matter_ref: string; embed_path: string };
    }

    // 1. Allowlisted host loads `review` sub-workbench.
    const reviewClaim = await mintClaim({ subworkbench: "review", project_id: project.id });
    expect(reviewClaim.embed_path).not.toMatch(/token|ticket|bearer/i);
    await page.goto(
      `http://127.0.0.1:${ALLOWED_HOST_PORT}/?` +
        new URLSearchParams({
          target_origin: targetOrigin,
          embed_path: reviewClaim.embed_path,
          token_for_post_message: bearerToken,
          billing_account_id: billingAccountId,
          theme: "light",
        }).toString(),
    );
    const reviewFrame = page.frameLocator("#embed-frame");
    await expect(reviewFrame.getByText("成片审片与质检")).toBeVisible({ timeout: 15_000 });
    await expect(reviewFrame.getByText("M2-9 Embed Review Project")).toBeVisible({ timeout: 15_000 });
    await expect(reviewFrame.locator("main")).toHaveCount(1);

    // 2. Allowlisted host loads `media-upload` sub-workbench with trim panel.
    const uploadClaim = await mintClaim({ subworkbench: "media-upload", project_id: project.id });
    await page.goto(
      `http://127.0.0.1:${ALLOWED_HOST_PORT}/?` +
        new URLSearchParams({
          target_origin: targetOrigin,
          embed_path: uploadClaim.embed_path,
          token_for_post_message: bearerToken,
          billing_account_id: billingAccountId,
          theme: "dark",
        }).toString(),
    );
    const uploadFrame = page.frameLocator("#embed-frame");
    await expect(uploadFrame.getByText("大文件素材上传与裁剪")).toBeVisible({ timeout: 15_000 });
    await expect(uploadFrame.getByText("素材裁剪范围")).toBeVisible({ timeout: 15_000 });
    await expect(uploadFrame.getByText("M2-9 Embed Review Project")).toBeVisible({ timeout: 15_000 });

    // Verify zero console/page errors across `review` and `media-upload` sub-workbenches.
    expect(pageErrors).toEqual([]);
    expect(consoleErrors).toEqual([]);

    // 3. Allowlisted host loads `timeline-diff` sub-workbench (gracefully renders even for synthetic refs).
    const diffClaim = await mintClaim({
      subworkbench: "timeline-diff",
      script_id: project.id,
      control_version_id: "11111111-1111-4111-8111-111111111111",
      variant_version_id: "22222222-2222-4222-8222-222222222222",
    });
    await page.goto(
      `http://127.0.0.1:${ALLOWED_HOST_PORT}/?` +
        new URLSearchParams({
          target_origin: targetOrigin,
          embed_path: diffClaim.embed_path,
          token_for_post_message: bearerToken,
          billing_account_id: billingAccountId,
          theme: "light",
        }).toString(),
    );
    const diffFrame = page.frameLocator("#embed-frame");
    await expect(diffFrame.getByText("分镜时间轴与版本对比")).toBeVisible({ timeout: 15_000 });
    expect(pageErrors).toEqual([]);
    expect(
      consoleErrors.filter((line) => !line.includes("404") && !line.includes("409")),
    ).toEqual([]);

    // 4. Storage-disabled sandboxed iframe works with zero white screen & zero SecurityError.
    const sandboxPageErrors: string[] = [];
    const sandboxCtx = await page.context().browser()!.newContext();
    await sandboxCtx.addInitScript(() => {
      const throwBlocked = () => {
        throw new DOMException("Storage disabled in sandbox", "SecurityError");
      };
      Object.defineProperty(window, "sessionStorage", { get: throwBlocked, configurable: true });
      Object.defineProperty(window, "localStorage", { get: throwBlocked, configurable: true });
    });
    const sandboxPage = await sandboxCtx.newPage();
    sandboxPage.on("pageerror", (err) => sandboxPageErrors.push(String(err)));
    const sandboxClaim = await mintClaim({ subworkbench: "review", project_id: project.id });
    await sandboxPage.goto(
      `http://127.0.0.1:${ALLOWED_HOST_PORT}/?` +
        new URLSearchParams({
          target_origin: targetOrigin,
          embed_path: sandboxClaim.embed_path,
          token_for_post_message: bearerToken,
          billing_account_id: billingAccountId,
          sandbox: "allow-scripts allow-same-origin",
        }).toString(),
    );
    const sandboxFrame = sandboxPage.frameLocator("#embed-frame");
    await expect(sandboxFrame.getByText("M2-9 Embed Review Project")).toBeVisible({ timeout: 15_000 });
    expect(sandboxPageErrors).toEqual([]);
    await sandboxCtx.close();

    // 5. Unlisted host (15180) is blocked by CSP frame-ancestors.
    const blockedClaim = await mintClaim({ subworkbench: "review", project_id: project.id });
    const cspErrors: string[] = [];
    const blockedPage = await page.context().newPage();
    blockedPage.on("console", (msg) => {
      const text = msg.text();
      if (text.toLowerCase().includes("frame-ancestors") || text.toLowerCase().includes("framing")) {
        cspErrors.push(text);
      }
    });
    await blockedPage.goto(
      `http://127.0.0.1:${UNLISTED_HOST_PORT}/?` +
        new URLSearchParams({
          target_origin: targetOrigin,
          embed_path: blockedClaim.embed_path,
        }).toString(),
    );
    await blockedPage.waitForTimeout(1000);
    expect(cspErrors.length).toBeGreaterThan(0);
    await blockedPage.close();
  });
});
