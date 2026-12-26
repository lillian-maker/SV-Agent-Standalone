import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { HttpResponse, http } from "msw";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { describe, expect, it } from "vitest";

import type { MediaAssetDetailOutput, MediaAssetItemOutput } from "../../api/client";
import { MediaAssetsPage } from "../MediaAssetsPage";
import { server } from "../../test/server";

const SAMPLE_ASSET: MediaAssetItemOutput = {
  id: "asset-1",
  asset_kind: "keyframe_image",
  source_project_id: "proj-1",
  product_id: "prod-1",
  fact_snapshot_id: "snap-1",
  scene_key: "product_direct",
  step_key: "keyframe_images",
  step_revision: 3,
  artifact_index: 0,
  provider: "fake",
  model: "img-1",
  sha256: "a".repeat(64),
  size_bytes: 2048,
  mime_type: "image/png",
  duration_seconds: null,
  width: 720,
  height: 1280,
  has_audio: null,
  storage_status: "available",
  content_duplicate_of_id: null,
  source_asset_id: null,
  title: "主推商品关键帧",
  tags: ["hero", "winter"],
  review_verdict: "passed",
  technical_verdict: "pass",
  human_review_decision: "pass",
  reviewed_by: "reviewer-1",
  reviewed_at: "2026-12-26T08:00:00Z",
  rights_status: "unverified",
  effective_rights_status: "unverified",
  rights_expires_at: null,
  rights_note: null,
  archived_at: null,
  archived_by: null,
  downloadable: false,
  download_block_reason: "MEDIA_ASSET_RIGHTS_BLOCKED",
  reusable: false,
  reuse_block_reason: "MEDIA_ASSET_RIGHTS_BLOCKED",
  default_reuse_role: "keyframe_reference",
  created_by_user_id: "user-1",
  created_at: "2026-12-26T08:00:00Z",
  updated_at: "2026-12-26T08:00:00Z",
};

const SAMPLE_DETAIL: MediaAssetDetailOutput = {
  ...SAMPLE_ASSET,
  renditions: [],
  events: [
    {
      sequence: 1,
      event_type: "registered",
      actor_id: "user-1",
      payload: {},
      created_at: "2026-12-26T08:00:00Z",
    },
  ],
};

function renderAssetsPage() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={client}>
      <MemoryRouter initialEntries={["/assets"]}>
        <Routes>
          <Route path="/assets" element={<MediaAssetsPage />} />
        </Routes>
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

describe("MediaAssetsPage", () => {
  it("renders empty state when library has no assets", async () => {
    server.use(
      http.get("/api/desktop/v1/media-assets/products", () => HttpResponse.json([])),
      http.get("/api/desktop/v1/media-assets", () =>
        HttpResponse.json({ items: [], next_cursor: null, has_more: false }),
      ),
    );
    renderAssetsPage();
    expect(await screen.findByText("资产库暂时为空")).toBeVisible();
  });

  it("renders error card with retry action on failure", async () => {
    let calls = 0;
    server.use(
      http.get("/api/desktop/v1/media-assets/products", () => HttpResponse.json([])),
      http.get("/api/desktop/v1/media-assets", () => {
        calls += 1;
        if (calls === 1) {
          return HttpResponse.json({ error: { code: "DATABASE_UNAVAILABLE", message: "db down" } }, { status: 503 });
        }
        return HttpResponse.json({ items: [SAMPLE_ASSET], next_cursor: null, has_more: false });
      }),
    );
    renderAssetsPage();
    expect(await screen.findByText("资产库读取失败")).toBeVisible();
    fireEvent.click(screen.getByRole("button", { name: /重试/ }));
    expect(await screen.findByText("主推商品关键帧")).toBeVisible();
  });

  it("shows locked download state, governance 403 message, and confirm dialog for soft archive", async () => {
    server.use(
      http.get("/api/desktop/v1/media-assets/products", () =>
        HttpResponse.json([{ product_id: "prod-1", title: "测试商品" }]),
      ),
      http.get("/api/desktop/v1/media-assets", () =>
        HttpResponse.json({ items: [SAMPLE_ASSET], next_cursor: null, has_more: false }),
      ),
      http.get("/api/desktop/v1/media-assets/asset-1", () => HttpResponse.json(SAMPLE_DETAIL)),
      http.patch("/api/desktop/v1/media-assets/asset-1", () =>
        HttpResponse.json(
          { state: "refused", code: "desktop-token-scope-denied" },
          { status: 403 },
        ),
      ),
      http.post("/api/desktop/v1/media-assets/asset-1/archive", () =>
        HttpResponse.json({ ...SAMPLE_DETAIL, archived_at: "2026-12-26T09:00:00Z" }),
      ),
    );
    renderAssetsPage();
    const card = await screen.findByRole("button", { name: /主推商品关键帧/ });
    fireEvent.click(card);
    expect(await screen.findByRole("button", { name: "下载资产" })).toBeDisabled();

    fireEvent.change(screen.getByLabelText("编辑版权状态"), { target: { value: "authorized" } });
    fireEvent.click(screen.getByRole("button", { name: "保存修改" }));
    expect(await screen.findByText(/desktop\.governance\.write/)).toBeVisible();

    fireEvent.click(screen.getByRole("button", { name: "软归档" }));
    const dialog = await screen.findByRole("dialog");
    expect(dialog).toBeVisible();
    fireEvent.click(screen.getByRole("button", { name: "确认归档" }));
    await waitFor(() => {
      expect(screen.getByText("资产已软归档。")).toBeVisible();
    });
  });
});
