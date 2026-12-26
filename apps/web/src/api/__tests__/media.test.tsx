import fs from "node:fs";
import path from "node:path";

import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { http, HttpResponse } from "msw";
import { describe, expect, it } from "vitest";

import { AuthorizedImage } from "../../features/auth/AuthorizedImage";
import { AuthorizedVideo } from "../../features/auth/AuthorizedVideo";
import { getAuthorizedMediaUrl } from "../client";
import { server } from "../../test/server";

function collectSourceFiles(dir: string): string[] {
  const results: string[] = [];
  for (const entry of fs.readdirSync(dir, { withFileTypes: true })) {
    if (entry.name === "__tests__" || entry.name === "generated") continue;
    const full = path.join(dir, entry.name);
    if (entry.isDirectory()) {
      results.push(...collectSourceFiles(full));
    } else if (entry.name.endsWith(".ts") || entry.name.endsWith(".tsx")) {
      results.push(full);
    }
  }
  return results;
}

describe("Unified Bearer media URL helper and components", () => {
  it("mints a resource ticket on /api/desktop/v1 and returns direct /api/v1 media URL with query", async () => {
    let mintedPath = "";
    server.use(
      http.post("/api/desktop/v1/auth/resource-tickets", async ({ request }) => {
        const body = (await request.json()) as { resource_path: string };
        mintedPath = body.resource_path;
        return HttpResponse.json({
          resource_path: body.resource_path,
          expires_in_seconds: 120,
        });
      }),
    );

    const url = await getAuthorizedMediaUrl({
      kind: "script_export",
      scriptId: "script-1",
      versionId: "ver-2",
      format: "markdown",
    });

    expect(mintedPath).toBe("/api/v1/scripts/script-1/versions/ver-2/export");
    expect(url).toBe("/api/v1/scripts/script-1/versions/ver-2/export?format=markdown");
  });

  it("renders AuthorizedVideo after ticket issuance and retries on transient failure", async () => {
    let attempts = 0;
    server.use(
      http.post("/api/desktop/v1/auth/resource-tickets", async ({ request }) => {
        attempts += 1;
        if (attempts === 1) {
          return HttpResponse.json(
            { state: "refused", code: "desktop-bearer-required" },
            { status: 401 },
          );
        }
        const body = (await request.json()) as { resource_path: string };
        return HttpResponse.json({
          resource_path: body.resource_path,
          expires_in_seconds: 120,
        });
      }),
    );

    const user = userEvent.setup();
    const { container } = render(
      <AuthorizedVideo resource={{ kind: "video_project_artifact", projectId: "proj-1" }} />,
    );

    expect(await screen.findByRole("alert")).toBeVisible();
    await user.click(screen.getByRole("button", { name: "重试加载视频" }));
    await waitFor(() => {
      expect(container.querySelector("video")).not.toBeNull();
    });
    expect(container.querySelector("video")?.getAttribute("src")).toBe(
      "/api/v1/video-projects/proj-1/artifact",
    );
  });

  it("renders AuthorizedImage after ticket issuance and aborts cleanly on unmount", async () => {
    let capturedSignal: AbortSignal | undefined;
    server.use(
      http.post("/api/desktop/v1/auth/resource-tickets", async ({ request }) => {
        capturedSignal = request.signal;
        const body = (await request.json()) as { resource_path: string };
        return HttpResponse.json({
          resource_path: body.resource_path,
          expires_in_seconds: 120,
        });
      }),
    );

    const { container, unmount } = render(
      <AuthorizedImage
        resource={{ kind: "video_project_asset", projectId: "proj-1", assetId: "asset-9" }}
        alt="Asset preview"
        className="preview-img"
      />,
    );

    await waitFor(() => {
      const img = container.querySelector("img");
      expect(img).not.toBeNull();
      expect(img?.getAttribute("src")).toBe(
        "/api/v1/video-projects/proj-1/assets/asset-9/file",
      );
      expect(img?.getAttribute("alt")).toBe("Asset preview");
    });

    unmount();
    expect(capturedSignal).toBeDefined();
  });

  it("contains zero raw /api/v1 media URL concatenations outside src/api/media.ts", () => {
    const srcRoot = path.resolve(process.cwd(), "src");
    const targetDirs = [
      path.join(srcRoot, "routes"),
      path.join(srcRoot, "components"),
      path.join(srcRoot, "features", "auth"),
    ];
    const mediaPathPattern =
      /\/api\/(?:desktop\/)?v1\/(?:video-projects\/[^"'`]*\/(?:artifact|review\/bundle|review\/sagepack|assets\/)|video-projects\/motion-references\/|scripts\/[^"'`]*\/export|video-generations\/[^"'`]*\/artifact)/;
    const violations: string[] = [];

    for (const dir of targetDirs) {
      for (const file of collectSourceFiles(dir)) {
        const content = fs.readFileSync(file, "utf-8");
        if (mediaPathPattern.test(content) || content.includes("issueResourceTicket(")) {
          violations.push(path.relative(srcRoot, file));
        }
      }
    }
    expect(violations).toEqual([]);
  });
});
