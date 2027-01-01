import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import axe from "axe-core";
import { http, HttpResponse } from "msw";
import { useState } from "react";
import { MemoryRouter, Route, Routes, useNavigate } from "react-router-dom";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { GlobalTaskProvider } from "../../../../app/GlobalTaskContext";
import { GlobalTaskBar } from "../../../../components/ui/GlobalTaskBar";
import { useGlobalTasks } from "../../../../app/useGlobalTasks";
import { I18nProvider } from "../../../../i18n/I18nContext";
import { server } from "../../../../mocks/server";
import { resetStudioMockState } from "../../../../mocks/handlers";
import { resetStorageDegradedForTests } from "../../../operationRecovery";
import * as statusMap from "../../shared/statusMap";
import type { ShotListOutput, ShotOutput, StudioProjectDetailOutput } from "../../shared/types";
import { AuthorizedWorkspacePlayer } from "../components/AuthorizedWorkspacePlayer";
import { ProjectWorkspacePage } from "../ProjectWorkspacePage";
import { StoryboardCard } from "../components/StoryboardCard";
import { writeWorkspaceInflight } from "../workspaceStateStorage";

const PROJECT_ID = "22222222-2222-4222-8222-222222222201";
const PRODUCT_ID = "33333333-3333-4333-8333-333333333301";
const FACT_ID = "88888888-8888-4888-8888-888888888801";
const FACT_UNCONFIRMED_ID = "88888888-8888-4888-8888-888888888899";

function makeShot(index: number, overrides: Partial<ShotOutput> = {}): ShotOutput {
  const num = index + 1;
  return {
    id: `55555555-5555-4555-8555-55555555550${num}`,
    position: num,
    visual_prompt: `镜头 ${num} 画面描述`,
    voiceover_text: `镜头 ${num} 口播文案`,
    caption_text: `镜头 ${num} 字幕`,
    duration_seconds: 3,
    transition_type: "dissolve",
    bound_fact_ids: [FACT_ID],
    bound_facts: [{ fact_id: FACT_ID, claim: "6 小时保温", status: "confirmed" }],
    status: "succeeded",
    current_version: 1,
    keyframe_url: null,
    clip_url: null,
    credits_used: 100,
    invalidated_downstream: false,
    latest_error_code: null,
    latest_user_message: null,
    updated_at: "2026-12-27T08:01:00Z",
    ...overrides,
  };
}

function makeProject(overrides: Partial<StudioProjectDetailOutput> = {}): StudioProjectDetailOutput {
  return {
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
    ...overrides,
  };
}

function makeEmptySse() {
  return http.get("/api/v1/video-projects/:projectId/events/stream", () => {
    const stream = new ReadableStream({ start() {} });
    return new HttpResponse(stream, {
      status: 200,
      headers: { "Content-Type": "text/event-stream; charset=utf-8" },
    });
  });
}

function GlobalTaskBarHost() {
  const { tasks, dismissTask } = useGlobalTasks();
  return <GlobalTaskBar tasks={tasks} onDismiss={dismissTask} />;
}

function renderWorkspace(initialPath = `/projects/${PROJECT_ID}`, locale: "zh-CN" | "en-US" = "zh-CN") {
  const queryClient = new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
  });
  return render(
    <QueryClientProvider client={queryClient}>
      <I18nProvider initialLocale={locale}>
        <GlobalTaskProvider>
          <MemoryRouter initialEntries={[initialPath]}>
            <Routes>
              <Route path="/projects/:projectId" element={<ProjectWorkspacePage />} />
              <Route path="/assets" element={<div data-testid="assets-stub">Assets</div>} />
              <Route path="/products/:productId" element={<div data-testid="product-stub">Product</div>} />
              <Route path="/projects" element={<div data-testid="projects-stub">Projects</div>} />
            </Routes>
            <GlobalTaskBarHost />
          </MemoryRouter>
        </GlobalTaskProvider>
      </I18nProvider>
    </QueryClientProvider>,
  );
}

describe("ProjectWorkspacePage", () => {
  beforeEach(() => {
    resetStudioMockState({ signedIn: true });
    resetStorageDegradedForTests();
    window.sessionStorage.clear();
  });

  afterEach(() => {
    vi.useRealTimers();
    vi.restoreAllMocks();
  });

  it("renders loading, empty, error, 403, 404, fast mode, and legacy single-clip states (AC #12)", async () => {
    // 403 forbidden
    server.use(
      makeEmptySse(),
      http.get("/api/v1/studio/video-projects/:id", () =>
        HttpResponse.json({ code: "FORBIDDEN", detail: "No access", status: 403 }, { status: 403 }),
      ),
    );
    const { unmount: u1 } = renderWorkspace();
    expect(screen.getByTestId("workspace-loading")).toBeInTheDocument();
    await waitFor(() => expect(screen.getByTestId("workspace-forbidden")).toBeInTheDocument());
    u1();

    // 404 not found
    server.use(
      http.get("/api/v1/studio/video-projects/:id", () =>
        HttpResponse.json({ code: "VIDEO_PROJECT_NOT_FOUND", detail: "Missing", status: 404 }, { status: 404 }),
      ),
    );
    const { unmount: u2 } = renderWorkspace();
    await waitFor(() => expect(screen.getByTestId("workspace-not-found")).toBeInTheDocument());
    u2();

    // 500 error
    server.use(
      http.get("/api/v1/studio/video-projects/:id", () =>
        HttpResponse.json({ code: "INTERNAL_ERROR", detail: "Boom", status: 500 }, { status: 500 }),
      ),
    );
    const { unmount: u3 } = renderWorkspace();
    await waitFor(() => expect(screen.getByTestId("workspace-error")).toBeInTheDocument());
    u3();

    // empty shots + fast mode + legacy notice
    server.use(
      http.get("/api/v1/studio/video-projects/:id", () =>
        HttpResponse.json(makeProject({ fast_mode: true, is_legacy_single_clip: true })),
      ),
      http.get("/api/v1/video-projects/:id/shots", () =>
        HttpResponse.json({
          project_id: PROJECT_ID,
          total_duration_seconds: 0,
          is_legacy_single_clip: true,
          items: [],
        }),
      ),
    );
    renderWorkspace();
    await waitFor(() => expect(screen.getByTestId("fast-mode-badge")).toBeInTheDocument());
    expect(screen.getByTestId("fast-mode-badge")).toHaveTextContent("快速模式生成 · 未经分镜人工确认");
    expect(screen.getByText(/历史单片段项目/)).toBeInTheDocument();
    expect(screen.getByText("还没有分镜镜头")).toBeInTheDocument();
  });

  it("handles SSE disconnect/reconnect with overlapping events and sequence gaps consistently (AC #2)", async () => {
    let callCount = 0;
    const serverShots: ShotListOutput = {
      project_id: PROJECT_ID,
      total_duration_seconds: 15,
      is_legacy_single_clip: false,
      items: [0, 1, 2, 3, 4].map((i) => makeShot(i, { status: "pending", credits_used: 0 })),
    };

    const makeEvt = (seq: number, type: string, payload: Record<string, unknown>) =>
      `id: ${seq}\nevent: ${type}\nretry: 5\ndata: ${JSON.stringify({
        sequence: seq,
        event_type: type,
        project_id: PROJECT_ID,
        occurred_at: "2026-12-27T08:01:00Z",
        payload,
      })}\n\n`;

    server.use(
      http.get("/api/v1/studio/video-projects/:id", () =>
        HttpResponse.json(makeProject({ status: "running", latest_event_sequence: 3 })),
      ),
      http.get("/api/v1/video-projects/:id/shots", () => HttpResponse.json(serverShots)),
      http.get("/api/v1/video-projects/:id/events/stream", () => {
        callCount += 1;
        if (callCount === 1) {
          // Real backend persists state before/when streaming events so snapshot stays authoritative.
          serverShots.items[0] = { ...serverShots.items[0], status: "succeeded", credits_used: 100 };
          return new HttpResponse(
            makeEvt(4, "shot.generation_started", { shot_id: serverShots.items[0].id, version: 1, credits_reserved: 100 }) +
              makeEvt(5, "shot.succeeded", { shot_id: serverShots.items[0].id, version: 1, duration_seconds: 3, credits_settled: 100 }),
            { status: 200, headers: { "Content-Type": "text/event-stream; charset=utf-8" } },
          );
        }
        // Replay duplicate seq 5 + seq 6 failure.
        serverShots.items[2] = {
          ...serverShots.items[2],
          status: "failed",
          credits_used: 0,
          latest_error_code: "SHOT_GENERATION_FAILED",
          latest_user_message: "画面生成未成功",
        };
        return new HttpResponse(
          makeEvt(5, "shot.succeeded", { shot_id: serverShots.items[0].id, version: 1, duration_seconds: 3, credits_settled: 100 }) +
            makeEvt(6, "shot.failed", {
              shot_id: serverShots.items[2].id,
              version: 1,
              error_code: "SHOT_GENERATION_FAILED",
              user_message: "画面生成未成功",
              credits_released: 100,
              retryable: true,
            }),
          { status: 200, headers: { "Content-Type": "text/event-stream; charset=utf-8" } },
        );
      }),
    );

    renderWorkspace();
    await waitFor(() => {
      expect(screen.getByTestId(`shot-card-${serverShots.items[0].id}`)).toHaveAttribute(
        "data-shot-status",
        "succeeded",
      );
      expect(screen.getByTestId(`shot-card-${serverShots.items[2].id}`)).toHaveAttribute(
        "data-shot-status",
        "failed",
      );
    });
    expect(callCount).toBeGreaterThanOrEqual(2);
    expect(screen.getByTestId("partial-failure-banner")).toBeInTheDocument();
  });

  it("does not re-render sibling StoryboardCards when regenerating one shot (AC #3)", async () => {
    const initialShots = [0, 1, 2].map((i) => makeShot(i));
    const noop = () => undefined;
    const variantSpy = vi.spyOn(statusMap, "getShotStatusVariant");

    function Harness() {
      const [shots, setShots] = useState(initialShots);
      return (
        <I18nProvider initialLocale="zh-CN">
          <button
            type="button"
            onClick={() =>
              setShots((prev) => [
                prev[0],
                { ...prev[1], status: "generating", current_version: 2 },
                prev[2],
              ])
            }
          >
            update-middle
          </button>
          {shots.map((s, idx) => (
            <StoryboardCard
              key={s.id}
              shot={s}
              index={idx}
              total={shots.length}
              selected={false}
              isDrawerActive={false}
              isLegacyReadOnly={false}
              isSubmitting={false}
              onToggleSelect={noop}
              onOpenDetail={noop}
              onGenerate={noop}
              onRegenerate={noop}
              onCancelShot={noop}
              onMove={noop}
              onDragStart={noop}
              onDropOn={noop}
            />
          ))}
        </I18nProvider>
      );
    }

    render(<Harness />);
    variantSpy.mockClear();

    fireEvent.click(screen.getByRole("button", { name: "update-middle" }));
    // Only the mutated middle shot ("generating") should re-render and invoke getShotStatusVariant.
    expect(variantSpy.mock.calls).toEqual([["generating"]]);
  });

  it("cancels project with confirmation and shows three shot buckets + reconciliation explanation (AC #4)", async () => {
    const shots = [
      makeShot(0, { status: "succeeded" }),
      makeShot(1, { status: "cancelled", credits_used: 0 }),
      makeShot(2, { status: "reconciling", credits_used: 0 }),
    ];

    server.use(
      makeEmptySse(),
      http.get("/api/v1/studio/video-projects/:id", () =>
        HttpResponse.json(makeProject({ status: "running" })),
      ),
      http.get("/api/v1/video-projects/:id/shots", () =>
        HttpResponse.json({
          project_id: PROJECT_ID,
          total_duration_seconds: 9,
          is_legacy_single_clip: false,
          items: shots,
        }),
      ),
      http.post("/api/v1/video-projects/:id/cancel", () =>
        HttpResponse.json({
          project_id: PROJECT_ID,
          status: "cancelled",
          completed_shot_ids: [shots[0].id],
          cancelled_shot_ids: [shots[1].id],
          reconciling_shot_ids: [shots[2].id],
          credits_released_total: 100,
        }),
      ),
    );

    renderWorkspace();
    await waitFor(() => expect(screen.getByTestId("btn-cancel-project")).toBeInTheDocument());
    expect(screen.getByTestId("reconciling-banner")).toHaveTextContent("核实前对应点数先冻结");
    expect(screen.getByTestId(`shot-card-${shots[2].id}`)).toHaveTextContent(
      "这一步的结果还在核实，核实前相应点数先冻结",
    );

    fireEvent.click(screen.getByTestId("btn-cancel-project"));
    const dialog = await screen.findByRole("dialog");
    fireEvent.click(within(dialog).getByRole("button", { name: "确认取消项目" }));

    await waitFor(() =>
      expect(screen.getByTestId("cancelled-summary-banner")).toHaveTextContent(
        "1 个已完成保留 · 1 个已取消（退回 100 点） · 1 个等待对账",
      ),
    );
  });

  it("warns on unconfirmed selling points before submit and handles 422 rejection with product link (AC #5)", async () => {
    const shotWithUnconfirmed = makeShot(0, {
      bound_fact_ids: [FACT_UNCONFIRMED_ID],
      bound_facts: [{ fact_id: FACT_UNCONFIRMED_ID, claim: "未经核实宣称", status: "proposed" }],
    });

    server.use(
      makeEmptySse(),
      http.get("/api/v1/studio/video-projects/:id", () => HttpResponse.json(makeProject())),
      http.get("/api/v1/video-projects/:id/shots", () =>
        HttpResponse.json({
          project_id: PROJECT_ID,
          total_duration_seconds: 3,
          is_legacy_single_clip: false,
          items: [shotWithUnconfirmed],
        }),
      ),
      http.patch("/api/v1/video-projects/:id/shots/:shotId", () =>
        HttpResponse.json(
          {
            code: "FACT_NOT_CONFIRMED",
            detail: "Confirm the selling point before using it.",
            status: 422,
          },
          { status: 422 },
        ),
      ),
    );

    renderWorkspace();
    await waitFor(() =>
      expect(screen.getByTestId(`shot-edit-${shotWithUnconfirmed.id}`)).toBeInTheDocument(),
    );
    fireEvent.click(screen.getByTestId(`shot-edit-${shotWithUnconfirmed.id}`));

    const warning = await screen.findByTestId("drawer-unconfirmed-fact-warning");
    expect(warning).toHaveTextContent("待确认");
    expect(screen.getByTestId(`fact-jump-${FACT_UNCONFIRMED_ID}`)).toHaveAttribute(
      "href",
      `/products/${PRODUCT_ID}#fact-${FACT_UNCONFIRMED_ID}`,
    );

    fireEvent.click(screen.getByTestId("drawer-save-btn"));
    await waitFor(() => expect(screen.getByTestId("drawer-save-error")).toBeInTheDocument());
  });

  it("deduplicates rapid generate clicks and surfaces recovered inflight request on reload (AC #6)", async () => {
    let generateCalls = 0;
    const seenKeys: string[] = [];
    const shots = [makeShot(0, { status: "pending", credits_used: 0 })];

    writeWorkspaceInflight(PROJECT_ID, {
      action: "generate_all",
      idempotencyKey: "idem-recovered-1",
      startedAt: new Date().toISOString(),
    });

    server.use(
      makeEmptySse(),
      http.get("/api/v1/studio/video-projects/:id", () =>
        HttpResponse.json(makeProject({ status: "awaiting_gate" })),
      ),
      http.get("/api/v1/video-projects/:id/shots", () =>
        HttpResponse.json({
          project_id: PROJECT_ID,
          total_duration_seconds: 3,
          is_legacy_single_clip: false,
          items: shots,
        }),
      ),
      http.post("/api/v1/video-projects/:id/shots/generate-all", async ({ request }) => {
        generateCalls += 1;
        seenKeys.push(request.headers.get("Idempotency-Key") ?? "");
        await new Promise((r) => setTimeout(r, 80));
        return HttpResponse.json(
          {
            project_id: PROJECT_ID,
            dispatched: [],
            total_credits_reserved: 100,
            provisional: true,
          },
          { status: 202 },
        );
      }),
    );

    renderWorkspace();
    await waitFor(() => expect(screen.getByTestId("inflight-recover-banner")).toBeInTheDocument());

    const genBtn = screen.getByTestId("btn-generate-all");
    fireEvent.click(genBtn);
    fireEvent.click(genBtn);

    await waitFor(() => expect(generateCalls).toBe(1));
    expect(seenKeys[0].length).toBeGreaterThan(0);
  });

  it("supports approving and requesting changes on all four review gates (AC #8)", async () => {
    const decided: Array<{ gate: string; decision: string; rationale: string | null }> = [];
    const gateKeys = ["script", "keyframes", "clips", "final"] as const;

    for (const gateKey of gateKeys) {
      server.use(
        makeEmptySse(),
        http.get("/api/v1/studio/video-projects/:id", () =>
          HttpResponse.json(
            makeProject({
              gates: gateKeys.map((k) => ({
                gate_key: k,
                status: k === gateKey ? "awaiting_decision" : "pending",
                updated_at: null,
              })),
            }),
          ),
        ),
        http.get("/api/v1/video-projects/:id/shots", () =>
          HttpResponse.json({
            project_id: PROJECT_ID,
            total_duration_seconds: 3,
            is_legacy_single_clip: false,
            items: [makeShot(0)],
          }),
        ),
        http.post("/api/v1/video-projects/:id/gates/:gateKey", async ({ params, request }) => {
          const body = (await request.json()) as { decision: string; rationale?: string | null };
          decided.push({
            gate: String(params.gateKey),
            decision: body.decision,
            rationale: body.rationale ?? null,
          });
          return HttpResponse.json(
            makeProject({
              gates: gateKeys.map((k) => ({
                gate_key: k,
                status: k === gateKey ? (body.decision as "approved" | "revise") : "pending",
                updated_at: "2026-12-27T08:02:00Z",
              })),
            }),
          );
        }),
      );

      const { unmount } = renderWorkspace();
      await waitFor(() => expect(screen.getByTestId(`gate-approve-${gateKey}`)).toBeInTheDocument());
      // Semantic <ol> check (coordinator instruction).
      expect(screen.getByRole("list", { name: "四道人工闸门进度" }).tagName).toBe("OL");

      fireEvent.click(screen.getByTestId(`gate-revise-${gateKey}`));
      const dialog = await screen.findByRole("dialog");
      fireEvent.change(within(dialog).getByLabelText("修改意见"), {
        target: { value: "调整节奏" },
      });
      fireEvent.click(within(dialog).getByRole("button", { name: "确认退回" }));
      await waitFor(() =>
        expect(decided.some((d) => d.gate === gateKey && d.decision === "revise")).toBe(true),
      );
      unmount();
    }

    expect(decided).toHaveLength(4);
  });

  it("auto-renews expired media tickets in AuthorizedWorkspacePlayer and toggles captions (AC #9)", async () => {
    let ticketCalls = 0;
    server.use(
      http.post("/api/v1/auth/resource-tickets", () => {
        ticketCalls += 1;
        return HttpResponse.json({
          resource_path: `/api/v1/video-projects/${PROJECT_ID}/artifact`,
          expires_in_seconds: 1,
        });
      }),
    );

    render(
      <QueryClientProvider client={new QueryClient()}>
        <I18nProvider initialLocale="zh-CN">
          <AuthorizedWorkspacePlayer
            resourcePath={`/api/v1/video-projects/${PROJECT_ID}/artifact`}
            aspectRatio="9:16"
            durationSeconds={15}
            captionText="6 小时恒温保温"
          />
        </I18nProvider>
      </QueryClientProvider>,
    );

    await waitFor(() => expect(screen.getByTestId("authorized-workspace-player")).toBeInTheDocument());
    expect(ticketCalls).toBe(1);
    expect(screen.getByText("6 小时恒温保温")).toBeInTheDocument();

    // Caption toggle
    fireEvent.click(screen.getByRole("button", { name: "关闭字幕" }));
    expect(screen.queryByText("6 小时恒温保温")).not.toBeInTheDocument();

    // Proactive renewal fires before short 1s expiry.
    await waitFor(() => expect(ticketCalls).toBeGreaterThanOrEqual(2), { timeout: 2500 });

    // Error-triggered renewal increments ticket generation.
    const videoEl = screen.getByTestId("authorized-workspace-player").querySelector("video")!;
    fireEvent.error(videoEl);
    await waitFor(() =>
      expect(screen.getByTestId("authorized-workspace-player")).toHaveAttribute(
        "data-ticket-generation",
        "2",
      ),
    );
  });

  it("renders auto-saved Assets badge without a Save button, no Set-as-Current version button, zero axe violations, and proper focus return (AC #12, #13)", async () => {
    const shot = makeShot(0, { status: "succeeded" });
    server.use(
      makeEmptySse(),
      http.get("/api/v1/studio/video-projects/:id", () =>
        HttpResponse.json(
          makeProject({
            status: "completed",
            final_video_url: `/api/v1/video-projects/${PROJECT_ID}/artifact`,
            delivery_envelope_ready: true,
          }),
        ),
      ),
      http.get("/api/v1/video-projects/:id/shots", () =>
        HttpResponse.json({
          project_id: PROJECT_ID,
          total_duration_seconds: 3,
          is_legacy_single_clip: false,
          items: [shot],
        }),
      ),
      http.get("/api/v1/video-projects/:id/review", () =>
        HttpResponse.json({
          project_id: PROJECT_ID,
          verdict: "pass",
          checks: [
            {
              key: "duration_tolerance",
              label: "成片时长达标",
              status: "pass",
              detail: "实际时长 15 秒",
              observed: 15,
              threshold: 15,
            },
          ],
          artifact_present: true,
          subtitle_present: true,
          created_at: "2026-12-27T08:03:00Z",
        }),
      ),
    );

    const { container } = renderWorkspace();
    await waitFor(() => expect(screen.getByTestId("final-delivery-section")).toBeInTheDocument());
    expect(screen.getByTestId("auto-saved-assets-badge")).toHaveTextContent("已自动存入资产库");
    expect(screen.queryByRole("button", { name: /存入资产库/ })).not.toBeInTheDocument();

    // Open drawer, check focus moved to heading, close via Escape and check focus returns.
    const editBtn = screen.getByTestId(`shot-edit-${shot.id}`);
    editBtn.focus();
    fireEvent.click(editBtn);
    const drawer = await screen.findByTestId("shot-detail-drawer");
    await waitFor(() => expect(document.activeElement).toBe(within(drawer).getByRole("heading", { level: 2 })));
    expect(screen.queryByRole("button", { name: /设为当前版本/ })).not.toBeInTheDocument();

    fireEvent.keyDown(document, { key: "Escape" });
    await waitFor(() => expect(screen.queryByTestId("shot-detail-drawer")).not.toBeInTheDocument());
    await waitFor(() => expect(document.activeElement).toBe(editBtn));

    // Axe accessibility audit.
    const results = await axe.run(container);
    expect(results.violations).toEqual([]);
  });

  it("handles 30 shots cleanly without off-screen media loads (AC #10)", async () => {
    const thirtyShots = Array.from({ length: 30 }, (_, i) =>
      makeShot(i, {
        id: `55555555-5555-4555-8555-55555555${String(i + 1).padStart(4, "0")}`,
        keyframe_url: `/api/v1/media-assets/kf-${i + 1}/file`,
        clip_url: `/api/v1/media-assets/clip-${i + 1}/file`,
      }),
    );

    // Mock IntersectionObserver to mark only first 4 cards visible.
    const origIO = globalThis.IntersectionObserver;
    globalThis.IntersectionObserver = class {
      private cb: IntersectionObserverCallback;
      private idx = 0;
      constructor(cb: IntersectionObserverCallback) {
        this.cb = cb;
      }
      observe(el: Element) {
        const isVisible = this.idx < 4;
        this.idx += 1;
        this.cb(
          [{ isIntersecting: isVisible, target: el } as IntersectionObserverEntry],
          this as unknown as IntersectionObserver,
        );
      }
      disconnect() {}
      unobserve() {}
      takeRecords() {
        return [];
      }
      root = null;
      rootMargin = "";
      thresholds = [];
    } as unknown as typeof IntersectionObserver;

    try {
      server.use(
        makeEmptySse(),
        http.get("/api/v1/studio/video-projects/:id", () => HttpResponse.json(makeProject())),
        http.get("/api/v1/video-projects/:id/shots", () =>
          HttpResponse.json({
            project_id: PROJECT_ID,
            total_duration_seconds: 90,
            is_legacy_single_clip: false,
            items: thirtyShots,
          }),
        ),
      );

      const start = performance.now();
      const { container } = renderWorkspace();
      await waitFor(() =>
        expect(screen.getAllByTestId(/^shot-card-/)).toHaveLength(30),
      );
      const elapsed = performance.now() - start;
      expect(elapsed).toBeLessThan(5000);
      // Verify no video elements eagerly loaded off-screen.
      expect(container.querySelectorAll("video")).toHaveLength(0);
    } finally {
      globalThis.IntersectionObserver = origIO;
    }
  });

  it("sanitizes raw stack traces and vendor strings in shot cards and detail drawer (AC #7)", async () => {
    const leakyShot = makeShot(0, {
      status: "failed",
      credits_used: 0,
      latest_error_code: "SHOT_GENERATION_FAILED",
      latest_user_message:
        "Traceback (most recent call last): TokenHub PixVerse cfg=7.5 failed at worker.ts:91:3",
    });

    server.use(
      makeEmptySse(),
      http.get("/api/v1/studio/video-projects/:id", () =>
        HttpResponse.json(makeProject({ status: "failed" })),
      ),
      http.get("/api/v1/video-projects/:id/shots", () =>
        HttpResponse.json({
          project_id: PROJECT_ID,
          total_duration_seconds: 3,
          is_legacy_single_clip: false,
          items: [leakyShot],
        }),
      ),
    );

    renderWorkspace();
    await waitFor(() => expect(screen.getByTestId(`shot-card-${leakyShot.id}`)).toBeInTheDocument());
    expect(document.body.textContent).not.toMatch(/Traceback|TokenHub|PixVerse|worker\.ts/i);

    fireEvent.click(screen.getByTestId(`shot-edit-${leakyShot.id}`));
    const panel = await screen.findByTestId("drawer-failure-panel");
    expect(panel).toHaveTextContent("镜头画面生成未成功");
    expect(panel).toHaveTextContent("本次预扣点数已自动退回");
    expect(panel.textContent).not.toMatch(/Traceback|TokenHub|PixVerse|worker\.ts/i);
  });

  it("restores selected shot drawer and keeps GlobalTaskBar synced after leaving and returning (AC #11)", async () => {
    const shot = makeShot(0, { status: "generating", credits_used: 0 });
    server.use(
      makeEmptySse(),
      http.get("/api/v1/studio/video-projects/:id", () =>
        HttpResponse.json(makeProject({ status: "running" })),
      ),
      http.get("/api/v1/video-projects/:id/shots", () =>
        HttpResponse.json({
          project_id: PROJECT_ID,
          total_duration_seconds: 3,
          is_legacy_single_clip: false,
          items: [shot],
        }),
      ),
    );

    function NavControls() {
      const navigate = useNavigate();
      return (
        <div>
          <button type="button" onClick={() => navigate("/assets")}>
            leave-to-assets
          </button>
          <button type="button" onClick={() => navigate(`/projects/${PROJECT_ID}`)}>
            return-workspace
          </button>
        </div>
      );
    }

    const queryClient = new QueryClient({
      defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
    });
    render(
      <QueryClientProvider client={queryClient}>
        <I18nProvider initialLocale="zh-CN">
          <GlobalTaskProvider>
            <MemoryRouter initialEntries={[`/projects/${PROJECT_ID}`]}>
              <NavControls />
              <Routes>
                <Route path="/projects/:projectId" element={<ProjectWorkspacePage />} />
                <Route path="/assets" element={<div data-testid="assets-stub">Assets</div>} />
              </Routes>
              <GlobalTaskBarHost />
            </MemoryRouter>
          </GlobalTaskProvider>
        </I18nProvider>
      </QueryClientProvider>,
    );

    await waitFor(() => expect(screen.getByTestId(`shot-edit-${shot.id}`)).toBeInTheDocument());
    fireEvent.click(screen.getByTestId(`shot-edit-${shot.id}`));
    await screen.findByTestId("shot-detail-drawer");

    fireEvent.click(screen.getByRole("button", { name: "leave-to-assets" }));
    await waitFor(() => expect(screen.getByTestId("assets-stub")).toBeInTheDocument());
    const taskRegion = screen.getByRole("region", { name: "后台任务状态" });
    expect(taskRegion).toBeInTheDocument();
    expect(taskRegion).toHaveTextContent("正在生成，已完成 0/1 个镜头");
    expect(taskRegion.querySelector("p")?.textContent).not.toMatch(/^[\d/]+$/);

    fireEvent.click(screen.getByRole("button", { name: "return-workspace" }));
    await waitFor(() => expect(screen.getByTestId("shot-detail-drawer")).toBeInTheDocument());
  });

  it("renders a full localized failure sentence in GlobalTaskBar instead of a bare number", async () => {
    const failedShot = makeShot(0, { status: "failed", credits_used: 0 });
    server.use(
      makeEmptySse(),
      http.get("/api/v1/studio/video-projects/:id", () =>
        HttpResponse.json(makeProject({ status: "failed" })),
      ),
      http.get("/api/v1/video-projects/:id/shots", () =>
        HttpResponse.json({
          project_id: PROJECT_ID,
          total_duration_seconds: 3,
          is_legacy_single_clip: false,
          items: [failedShot],
        }),
      ),
    );

    const queryClient = new QueryClient({
      defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
    });
    render(
      <QueryClientProvider client={queryClient}>
        <I18nProvider initialLocale="zh-CN">
          <GlobalTaskProvider>
            <MemoryRouter initialEntries={[`/projects/${PROJECT_ID}`]}>
              <Routes>
                <Route path="/projects/:projectId" element={<ProjectWorkspacePage />} />
              </Routes>
              <GlobalTaskBarHost />
            </MemoryRouter>
          </GlobalTaskProvider>
        </I18nProvider>
      </QueryClientProvider>,
    );

    await waitFor(() => expect(screen.getByTestId(`shot-card-${failedShot.id}`)).toBeInTheDocument());
    const taskRegion = await screen.findByRole("region", { name: "后台任务状态" });
    expect(taskRegion).toHaveTextContent("1 个镜头生成失败，可在项目内单独重试");
    expect(taskRegion.querySelector("p")?.textContent).not.toMatch(/^[\d/]+$/);
  });

  it("opens 1 SSE stream for 3 completing shots and shows Assemble button without reload (F-ACC-007)", async () => {
    const serverShots: ShotListOutput = {
      project_id: PROJECT_ID,
      total_duration_seconds: 9,
      is_legacy_single_clip: false,
      items: [0, 1, 2].map((i) => makeShot(i, { status: "generating", credits_used: 0 })),
    };
    const serverProject = makeProject({
      status: "running",
      target_duration_seconds: 15,
      latest_event_sequence: 1,
    });
    let sseOpenCount = 0;
    let streamController: ReadableStreamDefaultController<Uint8Array> | null = null;
    const enc = new TextEncoder();
    const pushEvt = (seq: number, type: string, payload: Record<string, unknown>) => {
      serverProject.latest_event_sequence = seq;
      const frame = `id: ${seq}\nevent: ${type}\nretry: 5000\ndata: ${JSON.stringify({
        sequence: seq,
        event_type: type,
        project_id: PROJECT_ID,
        occurred_at: "2026-12-31T08:00:00Z",
        payload,
      })}\n\n`;
      streamController?.enqueue(enc.encode(frame));
    };

    server.use(
      http.get("/api/v1/studio/video-projects/:id", () => HttpResponse.json({ ...serverProject })),
      http.get("/api/v1/video-projects/:id/shots", () =>
        HttpResponse.json({ ...serverShots, items: serverShots.items.map((s) => ({ ...s })) }),
      ),
      http.get("/api/v1/video-projects/:id/events/stream", () => {
        sseOpenCount += 1;
        if (sseOpenCount > 1) {
          return HttpResponse.json(
            {
              type: "/problems/rate-limited",
              title: "Too many active streams",
              status: 429,
              detail: "Maximum concurrent progress streams (5) reached.",
              code: "RATE_LIMITED",
              request_id: "req-facc-007-429",
            },
            { status: 429 },
          );
        }
        const stream = new ReadableStream<Uint8Array>({
          start(controller) {
            streamController = controller;
          },
        });
        return new HttpResponse(stream, {
          status: 200,
          headers: { "Content-Type": "text/event-stream; charset=utf-8" },
        });
      }),
    );

    renderWorkspace();
    await waitFor(() => expect(screen.getByTestId(`shot-card-${serverShots.items[0].id}`)).toBeInTheDocument());
    await waitFor(() => expect(sseOpenCount).toBe(1));
    expect(screen.queryByTestId("btn-assemble-video")).not.toBeInTheDocument();

    let seq = 2;
    for (let i = 0; i < 3; i += 1) {
      const shot = serverShots.items[i];
      pushEvt(seq++, "shot.generation_started", { shot_id: shot.id, version: 1, credits_reserved: 100 });
      pushEvt(seq++, "shot.progress", { shot_id: shot.id, version: 1, stage: "video", progress_percent: 75 });
      serverShots.items[i] = { ...shot, status: "succeeded", credits_used: 100 };
      pushEvt(seq++, "shot.succeeded", {
        shot_id: shot.id,
        version: 1,
        duration_seconds: 3,
        credits_settled: 100,
      });
      await waitFor(() =>
        expect(screen.getByTestId(`shot-card-${shot.id}`)).toHaveAttribute("data-shot-status", "succeeded"),
      );
    }

    await waitFor(() => expect(screen.getByTestId("btn-assemble-video")).toBeVisible());
    expect(sseOpenCount).toBe(1);
  });

  it("hands off SSE between workspace and GlobalTaskProvider without overlapping connections (F-ACC-007)", async () => {
    const shot = makeShot(0, { status: "generating", credits_used: 0 });
    let activeConnections = 0;
    let maxConcurrent = 0;
    const seenAfterSeqs: Array<string | null> = [];

    server.use(
      http.get("/api/v1/studio/video-projects/:id", () =>
        HttpResponse.json(makeProject({ status: "running", latest_event_sequence: 5 })),
      ),
      http.get("/api/v1/video-projects/:id/shots", () =>
        HttpResponse.json({
          project_id: PROJECT_ID,
          total_duration_seconds: 3,
          is_legacy_single_clip: false,
          items: [shot],
        }),
      ),
      http.get("/api/v1/video-projects/:id/events/stream", ({ request }) => {
        activeConnections += 1;
        maxConcurrent = Math.max(maxConcurrent, activeConnections);
        seenAfterSeqs.push(new URL(request.url).searchParams.get("after_sequence"));
        const stream = new ReadableStream<Uint8Array>({
          start() {
            request.signal.addEventListener("abort", () => {
              activeConnections = Math.max(0, activeConnections - 1);
            });
          },
        });
        return new HttpResponse(stream, {
          status: 200,
          headers: { "Content-Type": "text/event-stream; charset=utf-8" },
        });
      }),
    );

    function NavControls() {
      const navigate = useNavigate();
      return (
        <div>
          <button type="button" onClick={() => navigate("/assets")}>leave</button>
          <button type="button" onClick={() => navigate(`/projects/${PROJECT_ID}`)}>enter</button>
        </div>
      );
    }

    const queryClient = new QueryClient({
      defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
    });
    render(
      <QueryClientProvider client={queryClient}>
        <I18nProvider initialLocale="zh-CN">
          <GlobalTaskProvider>
            <MemoryRouter initialEntries={[`/projects/${PROJECT_ID}`]}>
              <NavControls />
              <Routes>
                <Route path="/projects/:projectId" element={<ProjectWorkspacePage />} />
                <Route path="/assets" element={<div data-testid="assets-stub">Assets</div>} />
              </Routes>
              <GlobalTaskBarHost />
            </MemoryRouter>
          </GlobalTaskProvider>
        </I18nProvider>
      </QueryClientProvider>,
    );

    await waitFor(() => expect(seenAfterSeqs.length).toBeGreaterThanOrEqual(1));
    fireEvent.click(screen.getByRole("button", { name: "leave" }));
    await waitFor(() => expect(screen.getByTestId("assets-stub")).toBeInTheDocument());
    await waitFor(() => expect(seenAfterSeqs.length).toBeGreaterThanOrEqual(2));

    fireEvent.click(screen.getByRole("button", { name: "enter" }));
    await waitFor(() => expect(screen.getByTestId(`shot-card-${shot.id}`)).toBeInTheDocument());
    await waitFor(() => expect(seenAfterSeqs.length).toBeGreaterThanOrEqual(3));

    expect(maxConcurrent).toBe(1);
    expect(activeConnections).toBe(1);
    expect(seenAfterSeqs[1]).toBe("5");
  });

  it("disables download buttons on failed review and shows friendly notice on 409 waived artifact (F-ACC-013)", async () => {
    server.use(
      makeEmptySse(),
      http.get("/api/v1/studio/video-projects/:id", () =>
        HttpResponse.json(
          makeProject({
            status: "completed",
            final_video_url: `/api/v1/video-projects/${PROJECT_ID}/artifact`,
            delivery_envelope_ready: true,
          }),
        ),
      ),
      http.get("/api/v1/video-projects/:id/shots", () =>
        HttpResponse.json({
          project_id: PROJECT_ID,
          total_duration_seconds: 3,
          is_legacy_single_clip: false,
          items: [makeShot(0)],
        }),
      ),
      http.get("/api/v1/video-projects/:id/review", () =>
        HttpResponse.json({
          project_id: PROJECT_ID,
          scene_key: "product_direct",
          verdict: "fail",
          artifact_present: true,
          subtitle_present: true,
          created_at: "2026-12-31T08:00:00Z",
          checks: [
            {
              key: "duration_check",
              label: "Duration",
              status: "fail",
              detail: "Duration mismatch",
              value: null,
            },
          ],
          facts: { confirmed_count: 1, proposed_count: 0, locked_count: 0, rejected_count: 0 },
          fact_traceability: { bound_fact_ids: [FACT_ID], fact_snapshot_id: null, mode: "bound" },
          human_review: null,
        }),
      ),
      http.get("/api/v1/video-projects/:id/delivery-envelope", () =>
        HttpResponse.json({
          schema_ver: "1.0",
          artifact_id: "env-1",
          source_project_id: PROJECT_ID,
          stage_id: "final",
          version: 1,
          supersedes_artifact_id: null,
          producer_role_label: "Studio",
          content_hash: "a".repeat(64),
          evidence_refs: [],
          known_unknowns: [],
          acceptance_status: "pending_review",
          context_pointers: {
            tenant_id: "11111111-1111-4111-8111-111111111101",
            scope_id: null,
            matter_id: null,
            case_id: null,
            metric_version: null,
          },
          created_at: "2026-12-31T08:00:00Z",
        }),
      ),
    );

    const { unmount } = renderWorkspace();
    await waitFor(() => expect(screen.getByTestId("btn-download-video")).toBeDisabled());
    expect(screen.getByTestId("btn-download-bundle")).toBeDisabled();
    expect(screen.getByTestId("btn-download-video")).toHaveAttribute("aria-describedby");
    unmount();

    // Enabled download returns 409 ARTIFACT_WAIVED_NOT_DELIVERABLE on precheck
    const anchorClick = vi.spyOn(HTMLAnchorElement.prototype, "click").mockImplementation(() => {});
    server.use(
      http.get("/api/v1/video-projects/:id/review", () =>
        HttpResponse.json({
          project_id: PROJECT_ID,
          scene_key: "product_direct",
          verdict: "pass",
          artifact_present: true,
          subtitle_present: true,
          created_at: "2026-12-31T08:00:00Z",
          checks: [],
          facts: { confirmed_count: 1, proposed_count: 0, locked_count: 0, rejected_count: 0 },
          fact_traceability: { bound_fact_ids: [FACT_ID], fact_snapshot_id: null, mode: "bound" },
          human_review: null,
        }),
      ),
      http.post("/api/v1/auth/resource-tickets", async ({ request }) => {
        const body = (await request.json()) as { resource_path: string };
        return HttpResponse.json({ resource_path: body.resource_path, expires_in_seconds: 120 });
      }),
      http.get("/api/v1/video-projects/:id/artifact", () =>
        HttpResponse.json(
          {
            type: "/problems/artifact-waived",
            title: "Not deliverable",
            status: 409,
            detail: "Waived artifact cannot be downloaded.",
            code: "ARTIFACT_WAIVED_NOT_DELIVERABLE",
            request_id: "req-waived-409",
          },
          { status: 409, headers: { "Content-Type": "application/problem+json" } },
        ),
      ),
    );

    renderWorkspace();
    const downloadBtn = await screen.findByTestId("btn-download-video");
    await waitFor(() => expect(downloadBtn).not.toBeDisabled());
    fireEvent.click(downloadBtn);
    const notice = await screen.findByTestId("workspace-notice");
    expect(notice).toHaveTextContent(/免扣|冻结|不可下载/);
    expect(anchorClick).not.toHaveBeenCalled();
    anchorClick.mockRestore();
  });

  it("renders queued shots with bilingual labels, hides generate button, and allows cancel (F-ACC-R2-002)", async () => {
    const queuedShot = {
      id: "shot-queued-01",
      position: 4,
      visual_prompt: "Queued product shot",
      voiceover_text: "排队测试口播",
      caption_text: "排队测试字幕",
      duration_seconds: 3,
      transition_type: "none" as const,
      bound_fact_ids: [],
      bound_facts: [],
      status: "queued" as const,
      current_version: 0,
      keyframe_url: null,
      clip_url: null,
      credits_used: 0,
      invalidated_downstream: false,
      latest_error_code: null,
      latest_user_message: null,
      updated_at: "2026-12-31T08:00:00Z",
    };

    let cancelCalled = false;
    server.use(
      http.get("/api/v1/studio/video-projects/:id", () =>
        HttpResponse.json(makeProject({ status: "running" })),
      ),
      http.get("/api/v1/video-projects/:id/shots", () =>
        HttpResponse.json({
          project_id: PROJECT_ID,
          total_duration_seconds: 15,
          is_legacy_single_clip: false,
          items: [queuedShot],
        }),
      ),
      http.post("/api/v1/video-projects/:id/shots/:shotId/cancel", () => {
        cancelCalled = true;
        return HttpResponse.json({ ...queuedShot, status: "cancelled" });
      }),
    );

    const { unmount } = renderWorkspace(`/projects/${PROJECT_ID}`, "zh-CN");
    const cardZh = await screen.findByTestId("shot-card-shot-queued-01");
    expect(within(cardZh).getByText("排队中")).toBeInTheDocument();
    expect(within(cardZh).queryByTestId("shot-gen-shot-queued-01")).not.toBeInTheDocument();
    expect(within(cardZh).getByTestId("shot-cancel-shot-queued-01")).toBeInTheDocument();
    fireEvent.click(within(cardZh).getByTestId("shot-cancel-shot-queued-01"));
    await waitFor(() => expect(cancelCalled).toBe(true));
    unmount();

    renderWorkspace(`/projects/${PROJECT_ID}`, "en-US");
    const cardEn = await screen.findByTestId("shot-card-shot-queued-01");
    expect(within(cardEn).getByText("Queued")).toBeInTheDocument();
  });

  it("reveals Assemble button on a single SSE connection when project resolves before shots (W5-FIX4 F-ACC-007 race)", async () => {
    const serverProject = makeProject({
      status: "running",
      gates: [
        { gate_key: "script", status: "approved", updated_at: "2026-12-31T08:00:00Z" },
        { gate_key: "keyframes", status: "approved", updated_at: "2026-12-31T08:00:00Z" },
        { gate_key: "clips", status: "pending", updated_at: null },
        { gate_key: "final", status: "pending", updated_at: null },
      ],
      credits_reserved: 300,
      credits_settled: 0,
      credits_released: 0,
      latest_event_sequence: 1,
    });
    const serverShots: ShotListOutput = {
      project_id: PROJECT_ID,
      total_duration_seconds: 9,
      is_legacy_single_clip: false,
      items: [0, 1, 2].map((i) => makeShot(i, { status: "generating", credits_used: 0 })),
    };
    let sseOpenCount = 0;
    let shotsCallCount = 0;

    server.use(
      http.get("/api/v1/studio/video-projects/:id", () => HttpResponse.json({ ...serverProject })),
      http.get("/api/v1/video-projects/:id/shots", async () => {
        shotsCallCount += 1;
        const snapshot = serverShots.items.map((s) => ({ ...s }));
        if (shotsCallCount === 1) {
          // Delay initial shots response so project resolves first and SSE fires while shots is in-flight.
          await new Promise((resolve) => setTimeout(resolve, 60));
        }
        return HttpResponse.json({ ...serverShots, items: snapshot });
      }),
      http.get("/api/v1/video-projects/:id/events/stream", () => {
        sseOpenCount += 1;
        if (sseOpenCount > 1) {
          return HttpResponse.json(
            {
              type: "/problems/rate-limited",
              title: "Too many active streams",
              status: 429,
              detail: "Maximum concurrent progress streams (5) reached.",
              code: "RATE_LIMITED",
              request_id: "req-w5fix4-race-429",
            },
            { status: 429 },
          );
        }
        let seq = 2;
        const frames: string[] = [];
        for (const shot of serverShots.items) {
          const evts = [
            {
              sequence: seq++,
              event_type: "shot.generation_started",
              project_id: PROJECT_ID,
              occurred_at: "2026-12-31T08:00:01Z",
              payload: { shot_id: shot.id, version: 1 },
            },
            {
              sequence: seq++,
              event_type: "shot.progress",
              project_id: PROJECT_ID,
              occurred_at: "2026-12-31T08:00:02Z",
              payload: { shot_id: shot.id, version: 1, stage: "video", progress_percent: 75 },
            },
            {
              sequence: seq++,
              event_type: "shot.succeeded",
              project_id: PROJECT_ID,
              occurred_at: "2026-12-31T08:00:03Z",
              payload: { shot_id: shot.id, version: 1, duration_seconds: 3, credits_settled: 100 },
            },
          ];
          shot.status = "succeeded";
          shot.credits_used = 100;
          serverProject.latest_event_sequence = evts[2].sequence;
          for (const e of evts) {
            frames.push(`id: ${e.sequence}\nevent: ${e.event_type}\nretry: 5000\ndata: ${JSON.stringify(e)}\n\n`);
          }
        }
        return new HttpResponse(frames.join(""), {
          status: 200,
          headers: { "Content-Type": "text/event-stream; charset=utf-8" },
        });
      }),
    );

    renderWorkspace();
    await waitFor(
      () => expect(screen.getByTestId("btn-assemble-video")).toBeVisible(),
      { timeout: 2500 },
    );
    for (const shot of serverShots.items) {
      expect(screen.getByTestId(`shot-card-${shot.id}`)).toHaveAttribute("data-shot-status", "succeeded");
    }
    expect(sseOpenCount).toBe(1);
  });

  it("converges to server state via polling while SSE stays in 429 reconnecting cooldown (W5-FIX4)", async () => {
    const serverProject = makeProject({
      status: "running",
      gates: [
        { gate_key: "script", status: "approved", updated_at: "2026-12-31T08:00:00Z" },
        { gate_key: "keyframes", status: "approved", updated_at: "2026-12-31T08:00:00Z" },
        { gate_key: "clips", status: "pending", updated_at: null },
        { gate_key: "final", status: "pending", updated_at: null },
      ],
      credits_reserved: 300,
      credits_settled: 0,
      credits_released: 0,
      latest_event_sequence: 1,
    });
    const shots = [0, 1, 2].map((i) => makeShot(i, { status: "generating", credits_used: 0 }));
    let shotsCallCount = 0;

    server.use(
      http.get("/api/v1/studio/video-projects/:id", () => HttpResponse.json({ ...serverProject })),
      http.get("/api/v1/video-projects/:id/shots", () => {
        shotsCallCount += 1;
        // Call 1 = initial snapshot, Call 2 = immediate resync on 429 (still generating),
        // Call 3+ = periodic polling fallback during 429 cooldown (now succeeded).
        const items =
          shotsCallCount >= 3
            ? shots.map((s) => ({ ...s, status: "succeeded" as const, credits_used: 100 }))
            : shots.map((s) => ({ ...s }));
        return HttpResponse.json({
          project_id: PROJECT_ID,
          total_duration_seconds: 9,
          is_legacy_single_clip: false,
          items,
        });
      }),
      http.get("/api/v1/video-projects/:id/events/stream", () =>
        HttpResponse.json(
          {
            type: "/problems/rate-limited",
            title: "Too many active streams",
            status: 429,
            detail: "Maximum concurrent progress streams (5) reached.",
            code: "RATE_LIMITED",
            request_id: "req-w5fix4-429-poll",
          },
          { status: 429, headers: { "Retry-After": "60" } },
        ),
      ),
    );

    renderWorkspace();
    await waitFor(() =>
      expect(screen.getByTestId("stream-status-label")).toHaveTextContent(/连接短暂中断|Reconnecting/),
    );
    expect(screen.queryByTestId("btn-assemble-video")).not.toBeInTheDocument();

    await waitFor(
      () => expect(screen.getByTestId("btn-assemble-video")).toBeVisible(),
      { timeout: 6000 },
    );
    expect(shotsCallCount).toBeGreaterThanOrEqual(3);
  }, 10_000);
});
