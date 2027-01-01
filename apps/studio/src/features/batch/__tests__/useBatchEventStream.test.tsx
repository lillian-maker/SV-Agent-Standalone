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

  it("resyncs batch snapshot immediately on 429 cooldown and again on successful reconnect (W5-FIX5)", async () => {
    const sse = makeSseController();
    let calls = 0;
    mockOpenBatchEventStream.mockImplementation(() => {
      calls += 1;
      if (calls === 1) {
        return Promise.resolve(
          new Response(
            JSON.stringify({
              type: "/problems/rate-limited",
              title: "Too many active streams",
              status: 429,
              detail: "Maximum concurrent progress streams (5) reached.",
              code: "RATE_LIMITED",
              request_id: "req-batch-429",
              retry_after_seconds: 5,
            }),
            {
              status: 429,
              headers: {
                "Content-Type": "application/problem+json",
                "Retry-After": "5",
              },
            },
          ),
        );
      }
      return Promise.resolve(sse.response);
    });

    const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    const invalidateSpy = vi.spyOn(qc, "invalidateQueries");
    const wrapper = ({ children }: { children: React.ReactNode }) => (
      <QueryClientProvider client={qc}>{children}</QueryClientProvider>
    );

    const { result, unmount } = renderHook(
      () => useBatchEventStream({ batchId: "batch-429", initialSequence: 2, enabled: true }),
      { wrapper },
    );

    await act(async () => {
      await Promise.resolve();
      await Promise.resolve();
      await Promise.resolve();
      await Promise.resolve();
    });

    expect(calls).toBe(1);
    expect(result.current.status).toBe("reconnecting");
    expect((result.current as { errorCode?: string | null }).errorCode).toBe("RATE_LIMITED");
    expect(invalidateSpy).toHaveBeenCalledTimes(1);
    expect(invalidateSpy).toHaveBeenCalledWith({ queryKey: ["studio", "batch", "batch-429"] });

    await act(async () => {
      await vi.advanceTimersByTimeAsync(5000);
      await Promise.resolve();
      await Promise.resolve();
    });

    expect(calls).toBe(2);
    expect(result.current.status).toBe("connected");
    expect((result.current as { errorCode?: string | null }).errorCode).toBeNull();
    expect(invalidateSpy).toHaveBeenCalledTimes(2);

    unmount();
  });

  it("resyncs batch snapshot immediately on 503 and after mid-stream disconnect reconnect (W5-FIX5)", async () => {
    const sseFirst = makeSseController();
    const sseSecond = makeSseController();
    let calls = 0;
    mockOpenBatchEventStream.mockImplementation(() => {
      calls += 1;
      if (calls === 1) {
        return Promise.resolve(
          new Response(
            JSON.stringify({
              type: "/problems/service-unavailable",
              title: "Temporarily unavailable",
              status: 503,
              detail: "Retry shortly.",
              code: "SERVICE_UNAVAILABLE",
              request_id: "req-batch-503",
              retry_after_seconds: 2,
            }),
            {
              status: 503,
              headers: {
                "Content-Type": "application/problem+json",
                "Retry-After": "2",
              },
            },
          ),
        );
      }
      if (calls === 2) return Promise.resolve(sseFirst.response);
      return Promise.resolve(sseSecond.response);
    });

    const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    const invalidateSpy = vi.spyOn(qc, "invalidateQueries");
    const wrapper = ({ children }: { children: React.ReactNode }) => (
      <QueryClientProvider client={qc}>{children}</QueryClientProvider>
    );

    const { result, unmount } = renderHook(
      () => useBatchEventStream({ batchId: "batch-503", initialSequence: 0, enabled: true }),
      { wrapper },
    );

    await act(async () => {
      await Promise.resolve();
      await Promise.resolve();
      await Promise.resolve();
      await Promise.resolve();
    });

    expect(calls).toBe(1);
    expect(result.current.status).toBe("reconnecting");
    expect(invalidateSpy).toHaveBeenCalledTimes(1);

    await act(async () => {
      await vi.advanceTimersByTimeAsync(2000);
      await Promise.resolve();
      await Promise.resolve();
    });
    expect(calls).toBe(2);
    expect(result.current.status).toBe("connected");
    expect(invalidateSpy).toHaveBeenCalledTimes(2);

    // Mid-stream clean close must transition to reconnecting (never connecting) and resync on reconnect.
    await act(async () => {
      sseFirst.close();
      await Promise.resolve();
      await Promise.resolve();
    });
    expect(result.current.status).toBe("reconnecting");

    await act(async () => {
      await vi.advanceTimersByTimeAsync(1000);
      await Promise.resolve();
      await Promise.resolve();
    });
    expect(calls).toBe(3);
    expect(result.current.status).toBe("connected");
    expect(invalidateSpy).toHaveBeenCalledTimes(3);

    unmount();
  });
});
