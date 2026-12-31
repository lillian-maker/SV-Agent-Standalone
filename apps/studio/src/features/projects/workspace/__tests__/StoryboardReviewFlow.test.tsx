import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { http, HttpResponse } from "msw";
import { MemoryRouter, Route, Routes, useParams } from "react-router-dom";
import { afterEach, beforeEach, describe, expect, it } from "vitest";

import { GlobalTaskProvider } from "../../../../app/GlobalTaskContext";
import { I18nProvider } from "../../../../i18n/I18nContext";
import { resetStudioMockState } from "../../../../mocks/handlers";
import { server } from "../../../../mocks/server";
import { ProductDetailPage } from "../../../products/ProductDetailPage";
import type {
  StudioProjectDetailOutput,
  StudioStoryboardGenerationDetailOutput,
} from "../../shared/types";
import { ProjectWorkspacePage } from "../ProjectWorkspacePage";

const DRAFT_ID = "91111111-1111-4111-8111-111111111101";
const PROMOTED_ID = "92222222-2222-4222-8222-222222222202";
const PRODUCT_ID = "93333333-3333-4333-8333-333333333303";
const JOB_ID = "94444444-4444-4444-8444-444444444404";
const SB_ID = "95555555-5555-4555-8555-555555555505";
const FACT_ID = "96666666-6666-4666-8666-666666666606";

function makeDraftProject(
  overrides: Partial<StudioProjectDetailOutput> = {},
): StudioProjectDetailOutput {
  return {
    id: DRAFT_ID,
    title: "保温杯草稿项目",
    status: "draft",
    target_duration_seconds: 15,
    aspect_ratio: "9:16",
    storyboard_id: null,
    product_id: PRODUCT_ID,
    product_title: "Northwind 随行保温杯",
    fast_mode: false,
    is_archived: false,
    is_legacy_single_clip: false,
    latest_event_sequence: 0,
    credits_reserved: 0,
    credits_settled: 0,
    credits_released: 0,
    provisional: true,
    gates: [
      { gate_key: "script", status: "pending", updated_at: null },
      { gate_key: "keyframes", status: "pending", updated_at: null },
      { gate_key: "clips", status: "pending", updated_at: null },
      { gate_key: "final", status: "pending", updated_at: null },
    ],
    final_video_url: null,
    delivery_envelope_ready: false,
    context_pointers: {
      tenant_id: "11111111-1111-4111-8111-111111111111",
      scope_id: "scope-test",
      matter_id: "matter-test",
      case_id: "case-test",
      metric_version: "v1",
    },
    error_code: null,
    latest_storyboard_job_id: JOB_ID,
    latest_storyboard_id: SB_ID,
    promoted_to_project_id: null,
    created_at: "2026-12-31T08:00:00Z",
    updated_at: "2026-12-31T08:00:00Z",
    ...overrides,
  };
}

function makeJobDetail(
  overrides: Partial<StudioStoryboardGenerationDetailOutput> = {},
): StudioStoryboardGenerationDetailOutput {
  return {
    job_id: JOB_ID,
    project_id: DRAFT_ID,
    product_id: PRODUCT_ID,
    state: "succeeded",
    storyboard_id: SB_ID,
    credits_charged: 0,
    provisional: true,
    error_code: null,
    error_message: null,
    storyboard: {
      id: SB_ID,
      product_id: PRODUCT_ID,
      language: "zh-CN",
      target_duration_seconds: 15,
      titles: ["保温杯展示"],
      approval_status: "unreviewed",
      stale_fact_ids: [],
      shots: [
        {
          position: 1,
          phase_key: "hook",
          duration_seconds: 3,
          visual_prompt: "桌边展示保温杯特写",
          voiceover_text: "6 小时持久保温",
          caption_text: "6 小时保温",
          bound_facts: [{ fact_id: FACT_ID, claim: "6 小时持久保温", status: "confirmed" }],
        },
        {
          position: 2,
          phase_key: "proof",
          duration_seconds: 12,
          visual_prompt: "倒水测试与防漏展示",
          voiceover_text: "轻巧防漏随行",
          caption_text: "轻巧防漏",
          bound_facts: [{ fact_id: FACT_ID, claim: "6 小时持久保温", status: "confirmed" }],
        },
      ],
      created_at: "2026-12-31T08:00:00Z",
    },
    created_at: "2026-12-31T08:00:00Z",
    updated_at: "2026-12-31T08:00:05Z",
    ...overrides,
  };
}

function ProjectProbe() {
  const { projectId } = useParams();
  return <div data-testid="navigated-project">{projectId}</div>;
}

function renderWithProviders(initialPath: string, routePath: string, element: React.ReactNode) {
  const client = new QueryClient({
    defaultOptions: {
      queries: { retry: false },
      mutations: { retry: false },
    },
  });
  return render(
    <QueryClientProvider client={client}>
      <I18nProvider>
        <GlobalTaskProvider>
          <MemoryRouter initialEntries={[initialPath]}>
            <Routes>
              <Route path={routePath} element={element} />
              <Route path="/projects/:projectId" element={<ProjectProbe />} />
              <Route path="/products/:productId" element={<ProductDetailPage />} />
            </Routes>
          </MemoryRouter>
        </GlobalTaskProvider>
      </I18nProvider>
    </QueryClientProvider>,
  );
}

describe("FACC-FIX-P Storyboard Review & Product CTA Flow", () => {
  beforeEach(() => {
    resetStudioMockState({ signedIn: true });
    server.use(
      http.get("/api/v1/studio/metadata", () =>
        HttpResponse.json({
          durations: [15, 30],
          aspect_ratios: ["9:16", "16:9", "1:1"],
          transitions: [{ key: "none", label: "无" }],
          voices: [],
          upload_limits: {
            image_max_bytes: 10_000_000,
            image_mime_types: ["image/jpeg"],
            video_max_bytes: 50_000_000,
            video_mime_types: ["video/mp4"],
          },
          max_shots_per_project: 12,
          default_price_spec_version: "sell-provisional-v1",
        }),
      ),
      http.get("/api/v1/credits/balance", () =>
        HttpResponse.json({
          available_credits: 1000,
          reserved_credits: 0,
          settled_credits: 0,
          provisional: true,
        }),
      ),
    );
  });

  afterEach(() => {
    server.resetHandlers();
  });

  it("renders generating skeleton with 0-credit notice", async () => {
    server.use(
      http.get(`/api/v1/studio/video-projects/${DRAFT_ID}`, () =>
        HttpResponse.json(makeDraftProject()),
      ),
      http.get(`/api/v1/video-projects/${DRAFT_ID}/shots`, () =>
        HttpResponse.json({ project_id: DRAFT_ID, total_duration_seconds: 0, items: [] }),
      ),
      http.get(`/api/v1/studio/storyboard-generations/${JOB_ID}`, () =>
        HttpResponse.json(
          makeJobDetail({ state: "generating", storyboard_id: null, storyboard: null }),
        ),
      ),
    );

    renderWithProviders(`/projects/${DRAFT_ID}`, "/projects/:projectId", <ProjectWorkspacePage />);

    const genSection = await screen.findByTestId("storyboard-review-generating");
    expect(genSection).toHaveTextContent("0 点");
    expect(genSection).toHaveTextContent("生成中");
  });

  it("maps failed state strictly by error_code and NEVER renders raw backend error_message", async () => {
    server.use(
      http.get(`/api/v1/studio/video-projects/${DRAFT_ID}`, () =>
        HttpResponse.json(makeDraftProject()),
      ),
      http.get(`/api/v1/video-projects/${DRAFT_ID}/shots`, () =>
        HttpResponse.json({ project_id: DRAFT_ID, total_duration_seconds: 0, items: [] }),
      ),
      http.get(`/api/v1/studio/storyboard-generations/${JOB_ID}`, () =>
        HttpResponse.json(
          makeJobDetail({
            state: "failed",
            storyboard_id: null,
            storyboard: null,
            error_code: "COST_CAP_EXCEEDED",
            error_message: "RAW_SECRET_INTERNAL_STACKTRACE_DO_NOT_SHOW",
          }),
        ),
      ),
    );

    renderWithProviders(`/projects/${DRAFT_ID}`, "/projects/:projectId", <ProjectWorkspacePage />);

    const errText = await screen.findByTestId("storyboard-review-error-text");
    expect(errText).toHaveTextContent("已达上限");
    expect(document.body.textContent).not.toContain("RAW_SECRET_INTERNAL_STACKTRACE_DO_NOT_SHOW");
  });

  it("opens read-only drawer with #fact- jump link and disables approve when stale", async () => {
    server.use(
      http.get(`/api/v1/studio/video-projects/${DRAFT_ID}`, () =>
        HttpResponse.json(makeDraftProject()),
      ),
      http.get(`/api/v1/video-projects/${DRAFT_ID}/shots`, () =>
        HttpResponse.json({ project_id: DRAFT_ID, total_duration_seconds: 0, items: [] }),
      ),
      http.get(`/api/v1/studio/storyboard-generations/${JOB_ID}`, () =>
        HttpResponse.json(
          makeJobDetail({
            storyboard: {
              ...makeJobDetail().storyboard!,
              approval_status: "stale",
              stale_fact_ids: [FACT_ID],
            },
          }),
        ),
      ),
    );

    renderWithProviders(`/projects/${DRAFT_ID}`, "/projects/:projectId", <ProjectWorkspacePage />);

    expect(await screen.findByTestId("storyboard-stale-banner")).toBeInTheDocument();
    expect(screen.getByTestId("btn-approve-storyboard")).toBeDisabled();

    fireEvent.click(screen.getByTestId("btn-open-preview-shot-1"));
    const drawer = await screen.findByTestId("storyboard-preview-drawer");
    expect(drawer).toHaveTextContent("6 小时持久保温");
    const link = screen.getByTestId(`fact-jump-link-${FACT_ID}`);
    expect(link).toHaveAttribute("href", `/products/${PRODUCT_ID}#fact-${FACT_ID}`);
  });

  it("redirects with replace on 409 DRAFT_PROJECT_ALREADY_PROMOTED during approve-and-promote", async () => {
    server.use(
      http.get(`/api/v1/studio/video-projects/${DRAFT_ID}`, () =>
        HttpResponse.json(makeDraftProject()),
      ),
      http.get(`/api/v1/video-projects/${DRAFT_ID}/shots`, () =>
        HttpResponse.json({ project_id: DRAFT_ID, total_duration_seconds: 0, items: [] }),
      ),
      http.get(`/api/v1/studio/storyboard-generations/${JOB_ID}`, () =>
        HttpResponse.json(makeJobDetail()),
      ),
      http.post(`/api/v1/storyboards/${SB_ID}/approval-events`, () =>
        HttpResponse.json(
          { id: "appr-1", storyboard_id: SB_ID, decision: "approved" },
          { status: 201 },
        ),
      ),
      http.post("/api/v1/studio/video-projects", () =>
        HttpResponse.json(
          {
            type: "/problems/draft-already-promoted",
            title: "Already promoted",
            status: 409,
            detail: "Already promoted",
            code: "DRAFT_PROJECT_ALREADY_PROMOTED",
            request_id: "req-1",
            promoted_to_project_id: PROMOTED_ID,
          },
          { status: 409, headers: { "Content-Type": "application/problem+json" } },
        ),
      ),
      http.get(`/api/v1/studio/video-projects/${PROMOTED_ID}`, () =>
        HttpResponse.json(
          makeDraftProject({
            id: PROMOTED_ID,
            storyboard_id: SB_ID,
            latest_storyboard_job_id: null,
            promoted_to_project_id: null,
          }),
        ),
      ),
      http.get(`/api/v1/video-projects/${PROMOTED_ID}/shots`, () =>
        HttpResponse.json({ project_id: PROMOTED_ID, total_duration_seconds: 0, items: [] }),
      ),
    );

    renderWithProviders(`/projects/${DRAFT_ID}`, "/projects/:projectId", <ProjectWorkspacePage />);

    const approveBtn = await screen.findByTestId("btn-approve-storyboard");
    fireEvent.click(approveBtn);

    await waitFor(() => {
      expect(screen.queryByTestId("btn-approve-storyboard")).toBeNull();
    });
  });

  it("disables Generate CTA on ProductDetailPage when 0 confirmed non-promotion facts exist and opens modal when ready", async () => {
    server.use(
      http.get(`/api/v1/studio/products/${PRODUCT_ID}`, () =>
        HttpResponse.json({
          product_id: PRODUCT_ID,
          title: "测试商品",
          description: "描述",
          images: [],
          facts: [
            {
              id: "f-promo",
              claim_type: "promotion",
              claim: "限时立减",
              evidence_excerpt: "活动",
              source: "user_input",
              status: "confirmed",
              referenced_projects: [],
              referenced_project_count: 0,
            },
            {
              id: "f-prop",
              claim_type: "feature",
              claim: "防漏杯盖",
              evidence_excerpt: "说明书",
              source: "user_input",
              status: "proposed",
              referenced_projects: [],
              referenced_project_count: 0,
            },
          ],
          updated_at: "2026-12-31T08:00:00Z",
        }),
      ),
    );

    renderWithProviders(`/products/${PRODUCT_ID}`, "/products/:productId", <ProductDetailPage />);

    const genBtn = await screen.findByTestId("btn-generate-storyboard");
    expect(genBtn).toBeDisabled();
    expect(screen.getByTestId("generate-storyboard-disabled-hint")).toBeInTheDocument();
  });

  it("opens config dialog and navigates to draft project after submit", async () => {
    server.use(
      http.get(`/api/v1/studio/products/${PRODUCT_ID}`, () =>
        HttpResponse.json({
          product_id: PRODUCT_ID,
          title: "测试商品",
          description: "描述",
          images: [],
          facts: [
            {
              id: FACT_ID,
              claim_type: "feature",
              claim: "6 小时持久保温",
              evidence_excerpt: "检测报告",
              source: "user_input",
              status: "confirmed",
              referenced_projects: [],
              referenced_project_count: 0,
            },
          ],
          updated_at: "2026-12-31T08:00:00Z",
        }),
      ),
      http.post("/api/v1/studio/storyboard-generations", () =>
        HttpResponse.json(
          {
            job_id: JOB_ID,
            project_id: DRAFT_ID,
            product_id: PRODUCT_ID,
            state: "queued",
            storyboard_id: null,
            credits_charged: 0,
            provisional: true,
            error_code: null,
            error_message: null,
            created_at: "2026-12-31T08:00:00Z",
            updated_at: "2026-12-31T08:00:00Z",
          },
          { status: 202 },
        ),
      ),
    );

    renderWithProviders(`/products/${PRODUCT_ID}`, "/products/:productId", <ProductDetailPage />);

    const genBtn = await screen.findByTestId("btn-generate-storyboard");
    expect(genBtn).toBeEnabled();
    fireEvent.click(genBtn);
    expect(await screen.findByRole("dialog")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "开始生成" }));

    expect(await screen.findByTestId("navigated-project")).toHaveTextContent(DRAFT_ID);
  });
});
