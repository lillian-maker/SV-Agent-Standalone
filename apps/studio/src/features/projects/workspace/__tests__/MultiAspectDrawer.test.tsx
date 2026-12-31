import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router-dom";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { ApiProblem } from "../../../../api/http";
import { I18nProvider } from "../../../../i18n/I18nContext";
import { readDerivedChildIds, writeDerivedChildIds } from "../aspectApi";
import { MultiAspectDrawer } from "../components/MultiAspectDrawer";

const mockGetBalance = vi.fn();
const mockEstimate = vi.fn();
const mockDerive = vi.fn();
const mockGetChild = vi.fn();

vi.mock("../../../../api/studio", () => ({
  studioApi: {
    getCreditsBalance: (...args: unknown[]) => mockGetBalance(...args),
    estimateCredits: (...args: unknown[]) => mockEstimate(...args),
  },
}));

vi.mock("../aspectApi", async () => {
  const actual = await vi.importActual<typeof import("../aspectApi")>("../aspectApi");
  return {
    ...actual,
    aspectApi: {
      derive: (...args: unknown[]) => mockDerive(...args),
      getChildDetail: (...args: unknown[]) => mockGetChild(...args),
    },
  };
});

const sourceProject = {
  id: "parent-1",
  title: "Parent Video",
  status: "completed",
  target_duration_seconds: 15,
  aspect_ratio: "9:16",
  gates: [],
  credits_reserved: 0,
  credits_settled: 500,
  credits_released: 0,
  provisional: true,
  latest_event_sequence: 1,
  final_video_url: "/api/v1/video-projects/parent-1/artifact",
  delivery_envelope_ready: true,
  created_at: "2026-12-30T00:00:00Z",
  updated_at: "2026-12-30T00:00:00Z",
};

function renderDrawer() {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={qc}>
      <I18nProvider>
        <MemoryRouter>
          <MultiAspectDrawer
            open
            onClose={vi.fn()}
            sourceProject={sourceProject as never}
            shotCount={3}
          />
        </MemoryRouter>
      </I18nProvider>
    </QueryClientProvider>,
  );
}

describe("MultiAspectDrawer", () => {
  beforeEach(() => {
    window.sessionStorage.clear();
  });

  afterEach(() => {
    vi.clearAllMocks();
  });

  it("opens confirmation dialog with balance before POST on crop_reframe (Q2)", async () => {
    const user = userEvent.setup();
    mockGetBalance.mockResolvedValue({ available_credits: 2480 });
    mockDerive.mockResolvedValue({
      source_project_id: "parent-1",
      derived: [{ project_id: "child-16x9", aspect_ratio: "16:9", mode: "crop_reframe", status: "running", estimated_credits: 20, width: 1280, height: 720 }],
      total_estimated_credits: 20,
      price_card_version: "sell-provisional-v2",
      provisional: true,
    });
    mockGetChild.mockResolvedValue({ ...sourceProject, id: "child-16x9", aspect_ratio: "16:9", status: "completed" });

    renderDrawer();

    await waitFor(() => {
      expect(screen.getByTestId("aspect-estimate-box")).toHaveTextContent("2,480");
    });
    await user.click(screen.getByTestId("aspect-derive-submit-btn"));
    expect(mockDerive).not.toHaveBeenCalled();
    expect(screen.getByRole("dialog", { name: "确认开始智能裁切派生" })).toHaveTextContent(
      "提交后立即开始派生，按服务端价格扣点，提交后显示精确点数",
    );

    await user.click(screen.getByRole("button", { name: "确认派生" }));
    await waitFor(() => {
      expect(mockDerive).toHaveBeenCalledTimes(1);
    });
    expect(screen.getByTestId("aspect-last-estimated")).toHaveTextContent("20");
    expect(readDerivedChildIds("parent-1")).toContain("child-16x9");
  });

  it("prunes child UUIDs returning 404/403 from sessionStorage (Q3)", async () => {
    writeDerivedChildIds("parent-1", ["gone-404", "keep-ok"]);
    mockGetBalance.mockResolvedValue({ available_credits: 1000 });
    mockGetChild.mockImplementation(async (id: string) => {
      if (id === "gone-404") {
        throw new ApiProblem({
          type: "about:blank",
          title: "Not found",
          status: 404,
          detail: "Not found",
          code: "NOT_FOUND",
          request_id: "r1",
        });
      }
      return { ...sourceProject, id, aspect_ratio: "1:1", status: "completed" };
    });

    renderDrawer();

    await waitFor(() => {
      expect(readDerivedChildIds("parent-1")).toEqual(["keep-ok"]);
    });
  });

  it("calls credits/estimate for regenerate mode", async () => {
    const user = userEvent.setup();
    mockGetBalance.mockResolvedValue({ available_credits: 3000 });
    mockEstimate.mockResolvedValue({ estimated_credits: 360, provisional: true });

    renderDrawer();

    await user.click(screen.getByRole("tab", { name: "重生成" }));
    await waitFor(() => {
      expect(mockEstimate).toHaveBeenCalledWith(
        expect.objectContaining({ include_voiceover: false, aspect_ratio: "16:9" }),
        expect.any(Object),
      );
    });
    expect(screen.getByTestId("aspect-estimate-box")).toHaveTextContent("360");
  });
});
