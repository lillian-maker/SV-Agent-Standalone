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

    // 3. Allowlisted host loads `timeline-diff` sub-workbench with real tenant-owned script & versions (CF-05).
    const prodRes = await request.post("/api/desktop/v1/products", {
      headers: authHeaders,
      data: {
        title: "M2-9 Embed Diff Product",
        description: "Product fixture for tenant-owned timeline-diff embed claim",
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
    expect(prodRes.status()).toBe(201);
    const product = (await prodRes.json()) as {
      product_id: string;
      facts: Array<{ id: string }>;
    };
    for (const fact of product.facts) {
      const confirmed = await request.patch(
        `/api/desktop/v1/products/${product.product_id}/facts/${fact.id}`,
        { headers: authHeaders, data: { status: "confirmed" } },
      );
      expect(confirmed.status()).toBe(200);
      const locked = await request.patch(
        `/api/desktop/v1/products/${product.product_id}/facts/${fact.id}`,
        { headers: authHeaders, data: { status: "locked" } },
      );
      expect(locked.status()).toBe(200);
    }
    const genRes = await request.post(
      `/api/desktop/v1/products/${product.product_id}/script-generations`,
      {
        headers: {
          ...authHeaders,
          "Idempotency-Key": `e2e-m29-gen-${Date.now()}`,
        },
        data: {
          target_duration_seconds: 15,
          language: "en",
          audience: "general",
          creative_pattern_key: "problem_solution",
          selected_fact_ids: product.facts.map((f) => f.id),
          excluded_fact_ids: [],
        },
      },
    );
    expect(genRes.status()).toBe(202);
    const genJob = (await genRes.json()) as { id: string; result_id?: string | null };
    let scriptId = genJob.result_id ?? "";
    await expect
      .poll(
        async () => {
          const pollRes = await request.get(`/api/desktop/v1/jobs/${genJob.id}`, {
            headers: authHeaders,
          });
          expect(pollRes.status()).toBe(200);
          const polled = (await pollRes.json()) as {
            state: string;
            result_id?: string | null;
          };
          if (polled.result_id) scriptId = polled.result_id;
          expect(polled.state).not.toMatch(/failed/);
          return polled.state;
        },
        { timeout: 20_000, intervals: [300] },
      )
      .toBe("succeeded");
    expect(scriptId).not.toBe("");
    const scriptRes = await request.get(`/api/desktop/v1/scripts/${scriptId}`, {
      headers: authHeaders,
    });
    expect(scriptRes.status()).toBe(200);
    const scriptData = (await scriptRes.json()) as {
      versions: Array<{
        id: string;
        draft: { shots: Array<{ supported_fact_ids: string[] }> };
      }>;
    };
    const v1 = scriptData.versions[0];
    const factIds = product.facts.map((f) => f.id);
    const deriveRes = await request.post(
      `/api/desktop/v1/scripts/${scriptId}/versions/${v1.id}/derive`,
      {
        headers: {
          ...authHeaders,
          "Idempotency-Key": `e2e-m29-derive-${Date.now()}`,
        },
        data: {
          fact_bindings: v1.draft.shots.map((shot, idx) => ({
            shot_index: idx,
            fact_id:
              idx === 0
                ? factIds.find((id) => id !== shot.supported_fact_ids[0]) ??
                  shot.supported_fact_ids[0]
                : shot.supported_fact_ids[0],
          })),
        },
      },
    );
    expect(deriveRes.status()).toBe(201);
    const v2 = (await deriveRes.json()) as { id: string };

    const diffClaim = await mintClaim({
      subworkbench: "timeline-diff",
      script_id: scriptId,
      control_version_id: v1.id,
      variant_version_id: v2.id,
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
    await expect.poll(() => cspErrors.length, { timeout: 5_000 }).toBeGreaterThan(0);
    await blockedPage.close();
  });
});
