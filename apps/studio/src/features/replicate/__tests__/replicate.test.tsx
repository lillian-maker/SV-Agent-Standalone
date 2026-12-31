import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { afterEach, describe, expect, it, vi } from "vitest";

import { ApiProblem } from "../../../api/http";
import { I18nProvider } from "../../../i18n/I18nContext";
import { ReplicateDetailPage } from "../ReplicateDetailPage";
import { replicateApi } from "../api";
import { CreateReferencePanel } from "../components/CreateReferencePanel";
import { StoryboardReviewCard } from "../components/StoryboardReviewCard";
import { getReplicateMessages } from "../messages";
import { resolveReplicationStatus } from "../statusMap";

const mockGetMetadata = vi.fn();
const mockGetJob = vi.fn();
const mockDecompose = vi.fn();
const mockGetStoryboard = vi.fn();
const mockGetApproval = vi.fn();
const mockSubmitApproval = vi.fn();
const mockProbe = vi.fn();

vi.mock("../../../api/studio", () => ({
  studioApi: {
    getMetadata: (...args: unknown[]) => mockGetMetadata(...args),
    createDirectUpload: vi.fn(),
    completeDirectUpload: vi.fn(),
  },
}));

vi.mock("../../../api/http", async () => {
  const actual = await vi.importActual<typeof import("../../../api/http")>("../../../api/http");
  return {
    ...actual,
    probeAuthorizedResource: (...args: unknown[]) => mockProbe(...args),
  };
});

vi.mock("../api", async () => {
  const actual = await vi.importActual<typeof import("../api")>("../api");
  return {
    ...actual,
    replicateApi: {
      ...actual.replicateApi,
      get: (...args: unknown[]) => mockGetJob(...args),
      decompose: (...args: unknown[]) => mockDecompose(...args),
      getStoryboard: (...args: unknown[]) => mockGetStoryboard(...args),
      getStoryboardApproval: (...args: unknown[]) => mockGetApproval(...args),
      submitStoryboardApproval: (...args: unknown[]) => mockSubmitApproval(...args),
    },
  };
});

function renderWithClient(ui: React.ReactElement, initialEntry = "/replications/job-1") {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={qc}>
      <I18nProvider>
        <MemoryRouter initialEntries={[initialEntry]}>
          <Routes>
            <Route path="/replications/:jobId" element={ui} />
            <Route path="/create" element={ui} />
          </Routes>
        </MemoryRouter>
      </I18nProvider>
    </QueryClientProvider>,
  );
}

describe("replicate feature", () => {
  afterEach(() => {
    vi.clearAllMocks();
  });

  it("maps unknown job status to neutral processing and warns", () => {
    const warn = vi.spyOn(console, "warn").mockImplementation(() => {});
    const st = resolveReplicationStatus("mystery_state", getReplicateMessages("zh-CN"));
    expect(st.label).toBe("处理中");
    expect(st.variant).toBe("neutral");
    expect(warn).toHaveBeenCalled();
    warn.mockRestore();
  });

  it("keeps rights checkbox unchecked by default and disables submit with reason", () => {
    renderWithClient(
      <CreateReferencePanel targetDuration={15} aspectRatio="9:16" />,
      "/create",
    );
    const checkbox = screen.getByRole("checkbox");
    expect(checkbox).toHaveAttribute("aria-checked", "false");
    const submitBtn = screen.getByTestId("vr-create-submit-btn");
    expect(submitBtn).toBeDisabled();
    expect(screen.getByText("请先勾选权利声明后提交")).toBeInTheDocument();
    expect(screen.queryByText(/待法务定稿/)).not.toBeInTheDocument();
  });

  it("shows purged banner, unknown transcript, unsupported claims, and preview 403 degradation", async () => {
    mockGetMetadata.mockResolvedValue({
      feature_flags: { reference_video_intent: true, viral_replication: true },
    });
    mockGetJob.mockResolvedValue({
      job_id: "job-1",
      status: "decomposed",
      reference_upload_id: "up-1",
      reference_sha256: "a".repeat(64),
      reference_duration_seconds: 12,
      reference_purged: true,
      product_id: "prod-1",
      target_duration_seconds: 15,
      aspect_ratio: "9:16",
      language: "zh-CN",
      sell_price_card_version: "sell-provisional-v2",
      provisional: true,
      has_rights_declaration: true,
      decompose_credits: 60,
      adapt_credits: 120,
      decomposition_summary: {
        primary_mechanism: "proof-demonstration",
        cut_count: 3,
        cut_degraded: true,
        transcript_availability: "unavailable",
        timeline_segments: [
          { start_seconds: 0, end_seconds: 3, dimension: "hook", availability: "observed" },
          { start_seconds: 3, end_seconds: 6, dimension: "audio_cadence", availability: "unknown" },
        ],
        unknowns: ["bgm_tempo"],
      },
      pattern_hypothesis: {
        invariant_elements: ["先结果后细节"],
        replaceable_elements: ["商品画面"],
        prohibited_elements: ["原视频音频"],
      },
      fact_mapping_summary: {
        bound_count: 1,
        excluded_count: 0,
        unsupported_count: 1,
        unsupported_claims: ["夸大功效宣称"],
      },
      created_at: "2026-12-30T00:00:00Z",
      updated_at: "2026-12-30T00:00:00Z",
    });

    renderWithClient(<ReplicateDetailPage />);

    await waitFor(() => {
      expect(screen.getByTestId("vr-purged-banner")).toBeInTheDocument();
    });
    expect(screen.getByTestId("vr-transcript-availability")).toHaveTextContent("未知");
    expect(screen.getByTestId("vr-unsupported-claims-list")).toHaveTextContent(
      "无法支持，不会出现在成片里",
    );
    expect(screen.getByTestId("vr-go-add-facts-link")).toHaveAttribute(
      "href",
      "/products/prod-1",
    );
    expect(screen.queryByText("sell-provisional-v2")).not.toBeInTheDocument();
  });

  it("requires secondary confirmation before approving or rejecting storyboard (Q6)", async () => {
    const user = userEvent.setup();
    mockGetStoryboard.mockResolvedValue({
      shots: [
        {
          index: 1,
          start_seconds: 0,
          end_seconds: 3,
          visual: "Shot 1",
          voiceover: "",
          caption: "",
          action: "",
          phase_key: "hook",
          supported_fact_ids: [],
          acceptance_shot: "",
        },
      ],
    });
    mockGetApproval.mockResolvedValue({ status: "unreviewed" });
    mockSubmitApproval.mockResolvedValue({ id: "ev-1", decision: "approved" });

    renderWithClient(
      <StoryboardReviewCard
        storyboardId="sb-1"
        m={getReplicateMessages("zh-CN")}
        onApprovalChanged={vi.fn()}
        onCreateProject={vi.fn()}
        creatingProject={false}
        hasProject={false}
        onOpenProject={vi.fn()}
        onError={vi.fn()}
      />,
    );

    await user.click(screen.getByTestId("vr-storyboard-approve-btn"));
    expect(mockSubmitApproval).not.toHaveBeenCalled();
    expect(screen.getByRole("dialog")).toHaveTextContent("确认批准分镜草稿");

    await user.click(within(screen.getByRole("dialog")).getByRole("button", { name: "批准分镜" }));
    await waitFor(() => {
      expect(mockSubmitApproval).toHaveBeenCalledWith(
        "sb-1",
        { decision: "approved" },
        { idempotencyKey: expect.stringMatching(/\S+/) },
      );
    });
  });

  it("reuses idempotencyKey on approval retry, clears after success, and switches key on decision change", async () => {
    const user = userEvent.setup();
    const onError = vi.fn();
    mockGetStoryboard.mockResolvedValue({
      shots: [
        {
          index: 1,
          start_seconds: 0,
          end_seconds: 3,
          visual: "Shot 1",
          voiceover: "",
          caption: "",
          action: "",
          phase_key: "hook",
          supported_fact_ids: [],
          acceptance_shot: "",
        },
      ],
    });
    mockGetApproval.mockResolvedValue({ status: "unreviewed" });
    mockSubmitApproval
      .mockRejectedValueOnce(
        new ApiProblem({
          type: "about:blank",
          title: "Stale",
          status: 409,
          detail: "Stale storyboard",
          code: "STORYBOARD_APPROVAL_STALE",
          request_id: "r-stale",
        }),
      )
      .mockResolvedValueOnce({ id: "ev-1", decision: "approved" })
      .mockResolvedValueOnce({ id: "ev-2", decision: "rejected" });

    renderWithClient(
      <StoryboardReviewCard
        storyboardId="sb-retry"
        m={getReplicateMessages("zh-CN")}
        onApprovalChanged={vi.fn()}
        onCreateProject={vi.fn()}
        creatingProject={false}
        hasProject={false}
        onOpenProject={vi.fn()}
        onError={onError}
      />,
    );

    // First approve attempt fails -> surfaces STORYBOARD_APPROVAL_STALE
    await user.click(screen.getByTestId("vr-storyboard-approve-btn"));
    await user.click(within(screen.getByRole("dialog")).getByRole("button", { name: "批准分镜" }));
    await waitFor(() => {
      expect(onError).toHaveBeenCalledWith("STORYBOARD_APPROVAL_STALE", undefined);
    });
    const firstKey = mockSubmitApproval.mock.calls[0]?.[2]?.idempotencyKey;
    expect(firstKey).toBeTruthy();

    // Retry same decision -> MUST reuse exact same key
    await user.click(screen.getByTestId("vr-storyboard-approve-btn"));
    await user.click(within(screen.getByRole("dialog")).getByRole("button", { name: "批准分镜" }));
    await waitFor(() => {
      expect(mockSubmitApproval).toHaveBeenCalledTimes(2);
    });
    const retryKey = mockSubmitApproval.mock.calls[1]?.[2]?.idempotencyKey;
    expect(retryKey).toBe(firstKey);

    // Success cleared key -> switching decision generates a brand new key
    await user.click(screen.getByTestId("vr-storyboard-reject-btn"));
    await user.click(within(screen.getByRole("dialog")).getByRole("button", { name: "驳回分镜" }));
    await waitFor(() => {
      expect(mockSubmitApproval).toHaveBeenCalledTimes(3);
    });
    const rejectKey = mockSubmitApproval.mock.calls[2]?.[2]?.idempotencyKey;
    expect(rejectKey).toBeTruthy();
    expect(rejectKey).not.toBe(firstKey);
  });

  it("sends Idempotency-Key HTTP header in replicateApi.submitStoryboardApproval", async () => {
    const fetchSpy = vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
      const url = typeof input === "string" ? input : input instanceof URL ? input.toString() : input.url;
      if (url.includes("/csrf")) {
        return new Response(JSON.stringify({ csrf_token: "csrf-test-token" }), {
          status: 200,
          headers: { "Content-Type": "application/json" },
        });
      }
      return new Response(JSON.stringify({ id: "ev-http", storyboard_id: "sb-http", decision: "approved" }), {
        status: 201,
        headers: { "Content-Type": "application/json" },
      });
    });

    try {
      const actualMod = await vi.importActual<typeof import("../api")>("../api");
      await actualMod.replicateApi.submitStoryboardApproval(
        "sb-http",
        { decision: "approved" },
        { idempotencyKey: "idem-sb-123" },
      );
      const postCall = fetchSpy.mock.calls.find(([input, init]) => {
        const url = typeof input === "string" ? input : input instanceof URL ? input.toString() : input.url;
        return url.includes("/api/v1/storyboards/sb-http/approval-events") && init?.method === "POST";
      });
      expect(postCall).toBeTruthy();
      const headers = new Headers(postCall?.[1]?.headers);
      expect(headers.get("Idempotency-Key")).toBe("idem-sb-123");
      expect(replicateApi.submitStoryboardApproval).toBeDefined();
    } finally {
      fetchSpy.mockRestore();
    }
  });

  it("surfaces stale storyboard copy and quota alert in ReplicateDetailPage when approval fails", async () => {
    const user = userEvent.setup();
    mockGetMetadata.mockResolvedValue({
      feature_flags: { reference_video_intent: true, viral_replication: true },
    });
    mockGetJob.mockResolvedValue({
      job_id: "job-1",
      status: "adapted",
      reference_upload_id: "up-1",
      reference_sha256: "a".repeat(64),
      reference_duration_seconds: 12,
      reference_purged: false,
      product_id: "prod-1",
      target_duration_seconds: 15,
      aspect_ratio: "9:16",
      language: "zh-CN",
      sell_price_card_version: "sell-provisional-v2",
      provisional: true,
      has_rights_declaration: true,
      storyboard_version_id: "sb-err",
      video_project_id: null,
      decomposition_summary: null,
      pattern_hypothesis: null,
      fact_mapping_summary: null,
      originality_report: { passed: true },
      created_at: "2026-12-30T00:00:00Z",
      updated_at: "2026-12-30T00:05:00Z",
    });
    mockProbe.mockResolvedValue(undefined);
    mockGetStoryboard.mockResolvedValue({ shots: [] });
    mockGetApproval.mockResolvedValue({ status: "unreviewed" });
    mockSubmitApproval
      .mockRejectedValueOnce(
        new ApiProblem({
          type: "about:blank",
          title: "Stale",
          status: 409,
          detail: "stale",
          code: "STORYBOARD_APPROVAL_STALE",
          request_id: "r1",
        }),
      )
      .mockRejectedValueOnce(
        new ApiProblem({
          type: "about:blank",
          title: "Daily quota",
          status: 429,
          detail: "limit",
          code: "QUOTA_DAILY_CREDITS_EXCEEDED",
          request_id: "r2",
        }),
      );

    renderWithClient(<ReplicateDetailPage />);

    await waitFor(() => {
      expect(screen.getByTestId("vr-storyboard-approve-btn")).toBeInTheDocument();
    });
    await user.click(screen.getByTestId("vr-storyboard-approve-btn"));
    await user.click(within(screen.getByRole("dialog")).getByRole("button", { name: "批准分镜" }));
    await waitFor(() => {
      expect(screen.getByTestId("vr-action-error")).toHaveTextContent("当前审批已过期");
    });

    await user.click(screen.getByTestId("vr-storyboard-approve-btn"));
    await user.click(within(screen.getByRole("dialog")).getByRole("button", { name: "批准分镜" }));
    await waitFor(() => {
      expect(screen.getByTestId("quota-exceeded-alert")).toHaveTextContent("已达到今日点数上限");
    });
  });

  it("renders 404 when feature flags are disabled (Q7)", async () => {
    mockGetMetadata.mockResolvedValue({
      feature_flags: { reference_video_intent: false, viral_replication: true },
    });
    renderWithClient(<ReplicateDetailPage />);
    await waitFor(() => {
      expect(screen.getByRole("heading", { name: /404/ })).toBeInTheDocument();
    });
  });
});
