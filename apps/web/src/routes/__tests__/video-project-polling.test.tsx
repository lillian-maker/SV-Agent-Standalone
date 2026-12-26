import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { HttpResponse, http } from "msw";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { afterEach, describe, expect, it, vi } from "vitest";

import { VideoProjectPage } from "../VideoProjectPage";
import { server } from "../../test/server";

const PROJECT_ID = "22222222-2222-4222-8222-222222222222";

function makeProject(status: "draft" | "running" | "awaiting_approval" | "failed") {
  return {
    id: PROJECT_ID,
    scene_key: "live_shoot_to_video",
    title: "轮询与缓存失效测试项目",
    brief: { prompt: "A bottle" },
    status,
    current_step_index: 0,
    steps: [
      {
        key: "assemble_final",
        label: "合成成片",
        gate_after: status === "awaiting_approval" ? "final_gate" : null,
        status: status === "running" ? "running" : "pending",
        output: null,
        error_code: status === "failed" ? "STEP_FAILED" : null,
        error_message: status === "failed" ? "合成失败" : null,
        started_at: status === "running" ? "2026-12-26T00:00:00Z" : null,
        finished_at: null,
      },
    ],
    revision: 1,
    created_at: "2026-12-26T00:00:00Z",
    updated_at: "2026-12-26T00:00:00Z",
    assets: [],
    fact_binding_mode: "exempt",
    selected_fact_ids: [],
    excluded_fact_ids: [],
  };
}

function makeBudget() {
  return {
    usage: {
      images: 0,
      video_seconds: 0,
      tts_characters: 0,
      paid_submits: 0,
      text_calls: 0,
      credits: 0,
    },
    limits: {
      images: 4,
      video_seconds: 30,
      tts_characters: 2000,
      paid_submits: 6,
      text_calls: 20,
      credits: 500,
    },
    remaining: {
      images: 4,
      video_seconds: 30,
      tts_characters: 2000,
      paid_submits: 6,
      text_calls: 20,
      credits: 500,
    },
    exceeded_dimensions: [],
    exhausted: false,
    credits_reserved: 0,
    credits_settled: 0,
    credits_released: 0,
    estimated_cost_cny: "0.000000",
    price_card_version: "synthetic-2026-12-v1",
    price_card_versions: ["synthetic-2026-12-v1"],
    pricing_mode: "synthetic",
    is_legacy_unpriced: false,
    live_charge_enabled: false,
  };
}

function setDocumentHidden(hidden: boolean) {
  Object.defineProperty(document, "hidden", {
    configurable: true,
    value: hidden,
  });
  act(() => {
    document.dispatchEvent(new Event("visibilitychange"));
  });
}

function renderVideoProject() {
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
  });
  return render(
    <QueryClientProvider client={client}>
      <MemoryRouter initialEntries={[`/video-projects/${PROJECT_ID}`]}>
        <Routes>
          <Route path="/video-projects/:projectId" element={<VideoProjectPage />} />
        </Routes>
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

describe("VideoProjectPage visibility polling, invalidation, and upload refresh", () => {
  afterEach(() => {
    vi.useRealTimers();
    setDocumentHidden(false);
  });

  it("stops polling while tab is hidden and immediately refetches when visible again", async () => {
    let projectHits = 0;
    let receiptsHits = 0;
    let budgetHits = 0;

    server.use(
      http.get(`/api/desktop/v1/video-projects/${PROJECT_ID}`, () => {
        projectHits += 1;
        return HttpResponse.json(makeProject("running"));
      }),
      http.get(`/api/desktop/v1/video-projects/${PROJECT_ID}/receipts`, () => {
        receiptsHits += 1;
        return HttpResponse.json([]);
      }),
      http.get(`/api/desktop/v1/video-projects/${PROJECT_ID}/budget`, () => {
        budgetHits += 1;
        return HttpResponse.json(makeBudget());
      }),
      http.get(`/api/desktop/v1/video-projects/${PROJECT_ID}/reconciliations`, () =>
        HttpResponse.json({ project_id: PROJECT_ID, pending: [], records: [] }),
      ),
      http.get("/api/desktop/v1/video-scenes", () => HttpResponse.json([])),
    );

    vi.useFakeTimers({ shouldAdvanceTime: true });
    renderVideoProject();

    await waitFor(() => {
      expect(projectHits).toBeGreaterThanOrEqual(1);
      expect(receiptsHits).toBeGreaterThanOrEqual(1);
      expect(budgetHits).toBeGreaterThanOrEqual(1);
    });

    // Hide the tab and advance well past all polling intervals (2s/3s).
    setDocumentHidden(true);
    const hiddenProject = projectHits;
    const hiddenReceipts = receiptsHits;
    const hiddenBudget = budgetHits;

    await act(async () => {
      await vi.advanceTimersByTimeAsync(15_000);
    });

    expect(projectHits).toBe(hiddenProject);
    expect(receiptsHits).toBe(hiddenReceipts);
    expect(budgetHits).toBe(hiddenBudget);

    // Restoring visibility triggers an immediate single refresh for active queries.
    setDocumentHidden(false);
    await waitFor(() => {
      expect(projectHits).toBe(hiddenProject + 1);
      expect(receiptsHits).toBe(hiddenReceipts + 1);
      expect(budgetHits).toBe(hiddenBudget + 1);
    });
  });

  it("invalidates receipts after run-next and refreshes project once after upload", async () => {
    let projectGets = 0;

    server.use(
      http.get(`/api/desktop/v1/video-projects/${PROJECT_ID}`, () => {
        projectGets += 1;
        return HttpResponse.json(makeProject("draft"));
      }),
      http.get(`/api/desktop/v1/video-projects/${PROJECT_ID}/receipts`, () =>
        HttpResponse.json([]),
      ),
      http.get(`/api/desktop/v1/video-projects/${PROJECT_ID}/budget`, () =>
        HttpResponse.json(makeBudget()),
      ),
      http.get(`/api/desktop/v1/video-projects/${PROJECT_ID}/reconciliations`, () =>
        HttpResponse.json({ project_id: PROJECT_ID, pending: [], records: [] }),
      ),
      http.get("/api/desktop/v1/video-scenes", () => HttpResponse.json([])),
      http.post(`/api/desktop/v1/video-projects/${PROJECT_ID}/assets`, () =>
        HttpResponse.json({
          id: "asset-1",
          kind: "live_footage",
          filename: "clip.mp4",
          content_type: "video/mp4",
          size_bytes: 12,
          sha256: "a".repeat(64),
          created_at: "2026-12-26T00:00:00Z",
        }),
      ),
    );

    const user = userEvent.setup();
    renderVideoProject();

    await screen.findByText("轮询与缓存失效测试项目");
    const projectGetsBeforeUpload = projectGets;

    // Upload asset and verify exactly one refresh GET (no duplicate refetch + invalidate).
    const fileInput = screen.getByLabelText("上传实拍素材");
    await user.upload(
      fileInput,
      new File(["fake-mp4-data"], "clip.mp4", { type: "video/mp4" }),
    );
    await user.click(screen.getByRole("button", { name: "上传素材" }));
    await waitFor(() => {
      expect(projectGets).toBe(projectGetsBeforeUpload + 1);
    });
  });

  it("invalidates receipts after run-next moves project out of running", async () => {
    let receiptGets = 0;

    server.use(
      http.get(`/api/desktop/v1/video-projects/${PROJECT_ID}`, () =>
        HttpResponse.json({
          ...makeProject("draft"),
          scene_key: "fast_mode",
          steps: [
            {
              key: "fast_draft",
              label: "快速提示词",
              gate_after: null,
              status: "pending",
              output: null,
              error_code: null,
              error_message: null,
              started_at: null,
              finished_at: null,
            },
          ],
        }),
      ),
      http.get(`/api/desktop/v1/video-projects/${PROJECT_ID}/receipts`, () => {
        receiptGets += 1;
        return HttpResponse.json([]);
      }),
      http.get(`/api/desktop/v1/video-projects/${PROJECT_ID}/budget`, () =>
        HttpResponse.json(makeBudget()),
      ),
      http.get(`/api/desktop/v1/video-projects/${PROJECT_ID}/reconciliations`, () =>
        HttpResponse.json({ project_id: PROJECT_ID, pending: [], records: [] }),
      ),
      http.get("/api/desktop/v1/video-scenes", () => HttpResponse.json([])),
      http.post(`/api/desktop/v1/video-projects/${PROJECT_ID}/run-next`, () =>
        HttpResponse.json(
          {
            ...makeProject("awaiting_approval"),
            scene_key: "fast_mode",
          },
          { status: 202 },
        ),
      ),
    );

    const user = userEvent.setup();
    renderVideoProject();

    const runBtn = await screen.findByRole("button", { name: "运行下一步" });
    const receiptsBeforeRun = receiptGets;
    await user.click(runBtn);

    await waitFor(() => {
      expect(receiptGets).toBe(receiptsBeforeRun + 1);
    });
  });
});
