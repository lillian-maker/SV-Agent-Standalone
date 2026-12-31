import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, renderHook } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import {
  BATCH_STREAM_INVALIDATE_DELAY_MS,
  useBatchEventStream,
} from "../hooks/useBatchEventStream";

const mockOpenBatchEventStream = vi.fn();

vi.mock("../../../api/batchStream", () => ({
  openBatchEventStream: (...args: unknown[]) => mockOpenBatchEventStream(...args),
}));

function makeSseController() {
  let controllerRef!: ReadableStreamDefaultController<Uint8Array>;
  const encoder = new TextEncoder();
  const stream = new ReadableStream<Uint8Array>({
    start(controller) {
      controllerRef = controller;
    },
  });
  return {
    response: new Response(stream, {
      status: 200,
      headers: { "Content-Type": "text/event-stream" },
    }),
    emit(eventType: string, sequence: number) {
      const payload = `id: ${sequence}\nevent: ${eventType}\ndata: ${JSON.stringify({
        event_type: eventType,
        sequence,
      })}\n\n`;
      controllerRef.enqueue(encoder.encode(payload));
    },
    close() {
      controllerRef.close();
    },
  };
}

describe("useBatchEventStream trailing invalidation throttle", () => {
  beforeEach(() => {
    vi.useFakeTimers();
    vi.clearAllMocks();
  });

  afterEach(() => {
    vi.useRealTimers();
  });

  it("coalesces a burst of non-terminal frames into a single trailing invalidateQueries call", async () => {
    const sse = makeSseController();
    mockOpenBatchEventStream.mockResolvedValue(sse.response);

    const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    const invalidateSpy = vi.spyOn(qc, "invalidateQueries");
    const wrapper = ({ children }: { children: React.ReactNode }) => (
      <QueryClientProvider client={qc}>{children}</QueryClientProvider>
    );

    const { result, unmount } = renderHook(
      () => useBatchEventStream({ batchId: "batch-burst", initialSequence: 0, enabled: true }),
      { wrapper },
    );

    await act(async () => {
      await Promise.resolve();
      await Promise.resolve();
    });
    expect(result.current.status).toBe("connected");

    await act(async () => {
      for (let i = 1; i <= 20; i += 1) {
        sse.emit("batch.variant_progress", i);
      }
      await Promise.resolve();
      await Promise.resolve();
    });

    expect(result.current.lastSequence).toBe(20);
    expect(invalidateSpy).toHaveBeenCalledTimes(0);

    await act(async () => {
      await vi.advanceTimersByTimeAsync(BATCH_STREAM_INVALIDATE_DELAY_MS - 1);
    });
    expect(invalidateSpy).toHaveBeenCalledTimes(0);

    await act(async () => {
      await vi.advanceTimersByTimeAsync(1);
    });
    expect(invalidateSpy).toHaveBeenCalledTimes(1);
    expect(invalidateSpy).toHaveBeenCalledWith({ queryKey: ["studio", "batch", "batch-burst"] });

    unmount();
  });

  it("flushes immediately on terminal event without double-firing the trailing timer", async () => {
    const sse = makeSseController();
    mockOpenBatchEventStream.mockResolvedValue(sse.response);

    const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    const invalidateSpy = vi.spyOn(qc, "invalidateQueries");
    const wrapper = ({ children }: { children: React.ReactNode }) => (
      <QueryClientProvider client={qc}>{children}</QueryClientProvider>
    );

    const { result } = renderHook(
      () => useBatchEventStream({ batchId: "batch-term", initialSequence: 0, enabled: true }),
      { wrapper },
    );

    await act(async () => {
      await Promise.resolve();
      await Promise.resolve();
    });

    await act(async () => {
      sse.emit("batch.variant_progress", 1);
      sse.emit("batch.variant_progress", 2);
      await Promise.resolve();
      await Promise.resolve();
    });
    expect(invalidateSpy).toHaveBeenCalledTimes(0);

    await act(async () => {
      sse.emit("batch.completed", 3);
      await Promise.resolve();
      await Promise.resolve();
    });

    expect(result.current.status).toBe("closed");
    expect(result.current.lastSequence).toBe(3);
    expect(invalidateSpy).toHaveBeenCalledTimes(1);

    await act(async () => {
      await vi.advanceTimersByTimeAsync(2000);
    });
    expect(invalidateSpy).toHaveBeenCalledTimes(1);
  });

  it("cancels pending trailing invalidation timer on unmount", async () => {
    const sse = makeSseController();
    mockOpenBatchEventStream.mockResolvedValue(sse.response);

    const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    const invalidateSpy = vi.spyOn(qc, "invalidateQueries");
    const wrapper = ({ children }: { children: React.ReactNode }) => (
      <QueryClientProvider client={qc}>{children}</QueryClientProvider>
    );

    const { unmount } = renderHook(
      () => useBatchEventStream({ batchId: "batch-unmount", initialSequence: 0, enabled: true }),
      { wrapper },
    );

    await act(async () => {
      await Promise.resolve();
      await Promise.resolve();
      sse.emit("batch.variant_progress", 1);
      await Promise.resolve();
      await Promise.resolve();
    });
    expect(invalidateSpy).toHaveBeenCalledTimes(0);

    unmount();

    await act(async () => {
      await vi.advanceTimersByTimeAsync(2000);
    });
    expect(invalidateSpy).toHaveBeenCalledTimes(0);
  });
});
