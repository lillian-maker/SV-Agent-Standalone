import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { HttpResponse, http } from "msw";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { describe, expect, it } from "vitest";
import { VideoProjectPage } from "../VideoProjectPage";
import { server } from "../../test/server";

const PROJECT_ID = "11111111-1111-4111-8111-111111111111";

function baseProject() {
  return {
    id: PROJECT_ID,
    scene_key: "fast_mode",
    title: "预算测试项目",
    brief: { prompt: "A bottle" },
    status: "draft",
    current_step_index: 0,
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
    revision: 1,
    created_at: "2026-12-26T00:00:00Z",
    updated_at: "2026-12-26T00:00:00Z",
    assets: [],
    fact_binding_mode: "exempt",
    selected_fact_ids: [],
    excluded_fact_ids: [],
  };
}

function renderPage() {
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

describe("VideoProjectPage budget exhaustion and attribution (M3-1)", () => {
  it("highlights exceeded dimensions, shows 0 as forbidden, and disables run button", async () => {
    server.use(
      http.get(`/api/desktop/v1/video-projects/${PROJECT_ID}`, () =>
        HttpResponse.json(baseProject()),
      ),
      http.get(`/api/desktop/v1/video-projects/${PROJECT_ID}/receipts`, () =>
        HttpResponse.json([]),
      ),
      http.get(`/api/desktop/v1/video-projects/${PROJECT_ID}/reconciliations`, () =>
        HttpResponse.json({ project_id: PROJECT_ID, pending: [], records: [] }),
      ),
      http.get(`/api/desktop/v1/video-projects/${PROJECT_ID}/budget`, () =>
        HttpResponse.json({
          usage: {
            images: 4,
            video_seconds: 0,
            tts_characters: 0,
            paid_submits: 0,
            text_calls: 1,
            credits: 500,
          },
          limits: {
            images: 4,
            video_seconds: 30,
            tts_characters: 2000,
            paid_submits: 0,
            text_calls: 20,
            credits: 500,
          },
          remaining: {
            images: 0,
            video_seconds: 30,
            tts_characters: 2000,
            paid_submits: 0,
            text_calls: 19,
            credits: 0,
          },
          exceeded_dimensions: ["images", "paid_submits", "credits"],
          exhausted: true,
          credits_reserved: 0,
          credits_settled: 500,
          credits_released: 0,
          estimated_cost_cny: "10.000000",
          price_card_version: "synthetic-2026-12-v1",
          price_card_versions: ["synthetic-2026-12-v1"],
          pricing_mode: "synthetic",
          is_legacy_unpriced: false,
          live_charge_enabled: false,
        }),
      ),
    );

    renderPage();

    const panel = await screen.findByTestId("project-budget-panel");
    expect(panel.querySelector('[data-dimension="images"]')).toHaveAttribute(
      "data-exceeded",
      "true",
    );
    expect(panel.querySelector('[data-dimension="paid_submits"]')).toHaveAttribute(
      "data-exceeded",
      "true",
    );
    expect(panel.querySelector('[data-dimension="credits"]')).toHaveAttribute(
      "data-exceeded",
      "true",
    );
    expect(panel.querySelector('[data-dimension="video_seconds"]')).toHaveAttribute(
      "data-exceeded",
      "false",
    );
    expect(screen.getByText(/0（已禁止）/)).toBeInTheDocument();
    expect(screen.getByText(/价卡 synthetic-2026-12-v1/)).toBeInTheDocument();
    expect(screen.getByText(/超限项：图像、付费提交、点数/)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "运行下一步" })).toBeDisabled();
    expect(
      screen.getByRole("button", { name: "连续运行至下一个 Gate" }),
    ).toBeDisabled();
  });

  it("displays legacy unpriced badge and stops autoAdvance once exhausted", async () => {
    let budgetExhausted = false;
    server.use(
      http.get(`/api/desktop/v1/video-projects/${PROJECT_ID}`, () =>
        HttpResponse.json(baseProject()),
      ),
      http.get(`/api/desktop/v1/video-projects/${PROJECT_ID}/receipts`, () =>
        HttpResponse.json([]),
      ),
      http.get(`/api/desktop/v1/video-projects/${PROJECT_ID}/reconciliations`, () =>
        HttpResponse.json({ project_id: PROJECT_ID, pending: [], records: [] }),
      ),
      http.get(`/api/desktop/v1/video-projects/${PROJECT_ID}/budget`, () =>
        HttpResponse.json({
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
          exceeded_dimensions: budgetExhausted ? ["credits"] : [],
          exhausted: budgetExhausted,
          credits_reserved: 0,
          credits_settled: 0,
          credits_released: 0,
          estimated_cost_cny: null,
          price_card_version: null,
          price_card_versions: [],
          pricing_mode: "legacy_unpriced",
          is_legacy_unpriced: true,
          live_charge_enabled: false,
        }),
      ),
      http.post(`/api/desktop/v1/video-projects/${PROJECT_ID}/run-next`, () => {
        budgetExhausted = true;
        return HttpResponse.json({ ...baseProject(), status: "draft" }, { status: 202 });
      }),
    );

    const user = userEvent.setup();
    renderPage();
    expect(await screen.findByText("历史未计价")).toBeInTheDocument();

    await user.click(screen.getByRole("button", { name: "连续运行至下一个 Gate" }));
    await waitFor(() => {
      expect(screen.getByRole("button", { name: "运行下一步" })).toBeDisabled();
    });
    expect(screen.getByText(/自动推进已停止/)).toBeInTheDocument();
  });
});
