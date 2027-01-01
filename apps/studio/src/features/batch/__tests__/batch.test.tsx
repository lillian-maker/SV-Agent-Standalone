import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { afterEach, describe, expect, it, vi } from "vitest";

import { I18nProvider } from "../../../i18n/I18nContext";
import { BatchDetailPage } from "../BatchDetailPage";
import { CreateBatchPanel } from "../components/CreateBatchPanel";
import { getBatchMessages } from "../messages";
import { resolveBatchStatus, resolveVariantStatus } from "../statusMap";

const mockGetMetadata = vi.fn();
const mockGetBatch = vi.fn();
const mockResumeBatch = vi.fn();
const mockCancelBatch = vi.fn();
const mockEstimateBatch = vi.fn();
const mockListProducts = vi.fn();
const mockGetProduct = vi.fn();
const mockOpenStream = vi.fn();

vi.mock("../../../api/studio", () => ({
  studioApi: {
    getMetadata: (...args: unknown[]) => mockGetMetadata(...args),
  },
}));

vi.mock("../../../api/products", () => ({
  productsApi: {
    listStudioProducts: (...args: unknown[]) => mockListProducts(...args),
    getStudioProduct: (...args: unknown[]) => mockGetProduct(...args),
  },
}));

vi.mock("../../../api/batchStream", () => ({
  openBatchEventStream: (...args: unknown[]) => mockOpenStream(...args),
}));

vi.mock("../api", async () => {
  const actual = await vi.importActual<typeof import("../api")>("../api");
  return {
    ...actual,
    batchApi: {
      ...actual.batchApi,
      get: (...args: unknown[]) => mockGetBatch(...args),
      resume: (...args: unknown[]) => mockResumeBatch(...args),
      cancel: (...args: unknown[]) => mockCancelBatch(...args),
      estimate: (...args: unknown[]) => mockEstimateBatch(...args),
    },
  };
});

function renderBatch(ui: React.ReactElement, path = "/batches/b-1") {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={qc}>
      <I18nProvider>
        <MemoryRouter initialEntries={[path]}>
          <Routes>
            <Route path="/batches/:batchId" element={ui} />
            <Route path="/create" element={ui} />
          </Routes>
        </MemoryRouter>
      </I18nProvider>
    </QueryClientProvider>,
  );
}

describe("batch feature", () => {
  afterEach(() => {
    vi.clearAllMocks();
  });

  it("maps unknown batch and variant statuses to neutral processing and warns", () => {
    const warn = vi.spyOn(console, "warn").mockImplementation(() => {});
    const m = getBatchMessages("zh-CN");
    expect(resolveBatchStatus("future_state", m).label).toBe("处理中");
    expect(resolveVariantStatus("future_variant", m).label).toBe("处理中");
    expect(warn).toHaveBeenCalledTimes(2);
    warn.mockRestore();
  });

  it("displays paused banner, resume action, and uses single batch SSE connection", async () => {
    const user = userEvent.setup();
    mockGetMetadata.mockResolvedValue({ feature_flags: { batch_variants: true } });
    mockGetBatch.mockResolvedValue({
      id: "b-1",
      product_id: "p-1",
      title: "Spring test batch",
      status: "paused_insufficient_credits",
      pause_reason: "INSUFFICIENT_CREDITS",
      variant_count: 2,
      estimated_credits: 800,
      credits_settled_total: 400,
      shared_artifact_count: 1,
      price_card_version: "sell-provisional-v2",
      provisional: true,
      latest_event_sequence: 3,
      variants: [
        { project_id: "v-1", label: "Hook A", status: "completed", aspect_ratio: "9:16", credits_settled: 400, credits_reserved: 0, delivery_envelope_ready: true },
        { project_id: "v-2", label: "Hook B", status: "draft", aspect_ratio: "1:1", credits_settled: 0, credits_reserved: 0, delivery_envelope_ready: false },
      ],
      created_at: "2026-12-30T00:00:00Z",
      updated_at: "2026-12-30T00:01:00Z",
    });
    mockResumeBatch.mockResolvedValue({ id: "b-1", status: "running" });
    mockOpenStream.mockReturnValue(new Promise(() => {}));

    renderBatch(<BatchDetailPage />);

    await waitFor(() => {
      expect(screen.getByTestId("batch-paused-banner")).toBeInTheDocument();
    });
    expect(mockOpenStream).toHaveBeenCalledTimes(1);
    expect(screen.queryByText("sell-provisional-v2")).not.toBeInTheDocument();

    await user.click(screen.getByTestId("batch-resume-btn"));
    await waitFor(() => {
      expect(mockResumeBatch).toHaveBeenCalledWith("b-1");
    });
  });

  it("shows avg reference copy and null balance notice in CreateBatchPanel (Q3)", async () => {
    const user = userEvent.setup();
    mockListProducts.mockResolvedValue({
      items: [
        {
          product_id: "p-1",
          title: "Demo Product",
          fact_counts: { confirmed: 1 },
          thumbnail_url: null,
          updated_at: "2026-12-30T00:00:00Z",
        },
      ],
    });
    mockGetProduct.mockResolvedValue({
      id: "p-1",
      facts: [{ id: "f-1", claim: "Fast cooling", status: "confirmed" }],
    });
    mockEstimateBatch.mockResolvedValue({
      variant_count: 2,
      estimated_credits: 850,
      gross_credits_without_sharing: 1000,
      shared_savings_credits: 150,
      price_card_version: "sell-provisional-v2",
      provisional: true,
      available_credits: null,
      sufficient_balance: null,
    });

    renderBatch(<CreateBatchPanel targetDuration={15} />, "/create");

    await user.click(screen.getByRole("combobox", { name: "选择商品" }));
    await user.click(await screen.findByRole("option", { name: "Demo Product" }));
    await user.type(screen.getByLabelText("开头文案（每行一条）"), "Hook 1\nHook 2");
    await user.click(await screen.findByRole("checkbox", { name: "Fast cooling" }));
    await user.click(screen.getByTestId("batch-estimate-btn"));

    await waitFor(() => {
      expect(screen.getByTestId("batch-estimate-summary")).toBeInTheDocument();
    });
    expect(screen.getByTestId("batch-estimate-summary")).toHaveTextContent("约 425 点/个（均摊参考）");
    expect(screen.getByTestId("batch-unknown-balance-notice")).toHaveTextContent("暂时无法获取余额");
  });

  it("renders 404 when batch_variants flag is disabled (Q7)", async () => {
    mockGetMetadata.mockResolvedValue({ feature_flags: { batch_variants: false } });
    renderBatch(<BatchDetailPage />);
    await waitFor(() => {
      expect(screen.getByRole("heading", { name: /404/ })).toBeInTheDocument();
    });
  });

  it("converges to server state via visibility-aware polling during 429 reconnecting cooldown and pauses when hidden (W5-FIX5)", async () => {
    const origHidden = Object.getOwnPropertyDescriptor(document, "hidden");
    let isHidden = false;
    Object.defineProperty(document, "hidden", {
      configurable: true,
      get: () => isHidden,
    });

    try {
      mockGetMetadata.mockResolvedValue({ feature_flags: { batch_variants: true } });
      let getCalls = 0;
      const baseBatch = {
        id: "b-429",
        product_id: "p-1",
        title: "Cooldown batch",
        status: "running",
        pause_reason: null,
        variant_count: 1,
        estimated_credits: 400,
        credits_settled_total: 0,
        shared_artifact_count: 0,
        price_card_version: "sell-provisional-v2",
        provisional: true,
        latest_event_sequence: 1,
        variants: [
          {
            project_id: "v-1",
            label: "Hook A",
            status: "running",
            aspect_ratio: "9:16",
            credits_settled: 0,
            credits_reserved: 400,
            delivery_envelope_ready: false,
          },
        ],
        created_at: "2026-12-30T00:00:00Z",
        updated_at: "2026-12-30T00:01:00Z",
      };
      mockGetBatch.mockImplementation(() => {
        getCalls += 1;
        // Call 1 = initial snapshot, Call 2 = immediate resync on 429,
        // Call 3 = refetch on visible, Call 4+ = periodic poll reaches completed.
        if (getCalls >= 4) {
          return Promise.resolve({
            ...baseBatch,
            status: "completed",
            credits_settled_total: 400,
            variants: [{ ...baseBatch.variants[0], status: "completed", credits_settled: 400, credits_reserved: 0 }],
          });
        }
        return Promise.resolve({ ...baseBatch });
      });
      mockOpenStream.mockResolvedValue(
        new Response(
          JSON.stringify({
            type: "/problems/rate-limited",
            title: "Too many active streams",
            status: 429,
            detail: "Maximum concurrent progress streams (5) reached.",
            code: "RATE_LIMITED",
            request_id: "req-batch-page-429",
            retry_after_seconds: 60,
          }),
          {
            status: 429,
            headers: {
              "Content-Type": "application/problem+json",
              "Retry-After": "60",
            },
          },
        ),
      );

      renderBatch(<BatchDetailPage />, "/batches/b-429");

      await waitFor(() => {
        expect(screen.getByTestId("batch-stream-badge")).toHaveTextContent("正在重新同步");
      });
      await waitFor(() => {
        expect(getCalls).toBe(2);
      });

      // Hide tab: periodic polling must pause.
      act(() => {
        isHidden = true;
        document.dispatchEvent(new Event("visibilitychange"));
      });
      await new Promise((r) => setTimeout(r, 150));
      expect(getCalls).toBe(2);

      // Return visible: triggers immediate refetch via useRefetchOnVisible, then periodic poll converges.
      act(() => {
        isHidden = false;
        document.dispatchEvent(new Event("visibilitychange"));
      });
      await waitFor(() => {
        expect(getCalls).toBe(3);
      });

      await waitFor(
        () => {
          expect(screen.getByTestId("batch-status-badge")).toHaveTextContent("已完成");
        },
        { timeout: 6000 },
      );
      expect(getCalls).toBeGreaterThanOrEqual(4);
      const settledCalls = getCalls;
      await new Promise((r) => setTimeout(r, 200));
      expect(getCalls).toBe(settledCalls);
    } finally {
      if (origHidden) {
        Object.defineProperty(document, "hidden", origHidden);
      } else {
        delete (document as { hidden?: boolean }).hidden;
      }
    }
  }, 10_000);

  it("polls batch snapshot while stream is in error state until terminal (W5-FIX5)", async () => {
    mockGetMetadata.mockResolvedValue({ feature_flags: { batch_variants: true } });
    let getCalls = 0;
    const baseBatch = {
      id: "b-err",
      product_id: "p-1",
      title: "Error stream batch",
      status: "running",
      pause_reason: null,
      variant_count: 1,
      estimated_credits: 400,
      credits_settled_total: 0,
      shared_artifact_count: 0,
      price_card_version: "sell-provisional-v2",
      provisional: true,
      latest_event_sequence: 1,
      variants: [
        {
          project_id: "v-1",
          label: "Hook A",
          status: "running",
          aspect_ratio: "9:16",
          credits_settled: 0,
          credits_reserved: 400,
          delivery_envelope_ready: false,
        },
      ],
      created_at: "2026-12-30T00:00:00Z",
      updated_at: "2026-12-30T00:01:00Z",
    };
    mockGetBatch.mockImplementation(() => {
      getCalls += 1;
      if (getCalls >= 2) {
        return Promise.resolve({
          ...baseBatch,
          status: "completed",
          credits_settled_total: 400,
          variants: [{ ...baseBatch.variants[0], status: "completed", credits_settled: 400, credits_reserved: 0 }],
        });
      }
      return Promise.resolve({ ...baseBatch });
    });
    mockOpenStream.mockResolvedValue(
      new Response(
        JSON.stringify({
          type: "/problems/not-found",
          title: "Not found",
          status: 404,
          detail: "Stream endpoint unavailable.",
          code: "BATCH_NOT_FOUND",
          request_id: "req-batch-404",
        }),
        { status: 404, headers: { "Content-Type": "application/problem+json" } },
      ),
    );

    renderBatch(<BatchDetailPage />, "/batches/b-err");

    await waitFor(() => {
      expect(screen.getByTestId("batch-stream-badge")).toHaveTextContent("实时流已结束");
    });
    await waitFor(
      () => {
        expect(screen.getByTestId("batch-status-badge")).toHaveTextContent("已完成");
      },
      { timeout: 6000 },
    );
    expect(getCalls).toBeGreaterThanOrEqual(2);
  }, 10_000);
});
