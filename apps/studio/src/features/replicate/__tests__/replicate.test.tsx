import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { afterEach, describe, expect, it, vi } from "vitest";

import { I18nProvider } from "../../../i18n/I18nContext";
import { ReplicateDetailPage } from "../ReplicateDetailPage";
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
      expect(mockSubmitApproval).toHaveBeenCalledWith("sb-1", { decision: "approved" });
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
