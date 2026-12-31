import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, renderHook, waitFor } from "@testing-library/react";
import { http, HttpResponse } from "msw";
import type { ReactNode } from "react";
import { describe, expect, it, vi } from "vitest";

import { registerUnauthorizedHandler } from "../../../api/http";
import { getMockEventSequence } from "../../../mocks/dataset";
import { server } from "../../../mocks/server";
import { useProjectEventStream } from "../useProjectEventStream";

function createWrapper(client: QueryClient) {
  return function Wrapper({ children }: { children: ReactNode }) {
    return <QueryClientProvider client={client}>{children}</QueryClientProvider>;
  };
}

function encodeFrames(events: ReturnType<typeof getMockEventSequence>["events"]): string {
  return events
    .map(
      (evt) =>
        `id: ${evt.sequence}\nevent: ${evt.event_type}\nretry: 5\ndata: ${JSON.stringify(evt)}\n\n`,
    )
    .join("");
}

describe("useProjectEventStream", () => {
  it("reconnects with Last-Event-ID and after_sequence without dropping or duplicating W0-2 lifecycle events", async () => {
    const seq = getMockEventSequence();
    const seenLastEventIds: Array<string | null> = [];
    const seenAfterParams: Array<string | null> = [];
    let callCount = 0;

    server.use(
      http.get("/api/v1/video-projects/:projectId/events/stream", ({ request }) => {
        callCount += 1;
        const url = new URL(request.url);
        seenAfterParams.push(url.searchParams.get("after_sequence"));
        seenLastEventIds.push(request.headers.get("Last-Event-ID"));

        if (callCount === 1) {
          // Deliver events 1..10 then drop the stream.
          return new HttpResponse(encodeFrames(seq.events.slice(0, 10)), {
            status: 200,
            headers: { "Content-Type": "text/event-stream; charset=utf-8" },
          });
        }
        // Replay overlapping events 9..19 to verify deduplication.
        return new HttpResponse(encodeFrames(seq.events.slice(8)), {
          status: 200,
          headers: { "Content-Type": "text/event-stream; charset=utf-8" },
        });
      }),
    );

    const queryClient = new QueryClient();
    const { result } = renderHook(
      () =>
        useProjectEventStream({
          projectId: seq.project_id,
          baseReconnectMs: 5,
          maxReconnectMs: 20,
        }),
      { wrapper: createWrapper(queryClient) },
    );

    await waitFor(
      () => {
        expect(result.current.status).toBe("closed");
      },
      { timeout: 3000 },
    );

    expect(callCount).toBe(2);
    expect(seenAfterParams).toEqual(["0", "10"]);
    expect(seenLastEventIds).toEqual([null, "10"]);
    expect(result.current.events.map((e) => e.sequence)).toEqual(
      seq.events.map((e) => e.sequence),
    );
    expect(result.current.lastSequence).toBe(seq.events[seq.events.length - 1].sequence);
  });

  it("pauses when document is hidden and reconnects on visible with Last-Event-ID", async () => {
    const seq = getMockEventSequence();
    const seenLastIds: Array<string | null> = [];
    let callCount = 0;
    let hiddenValue = false;

    const origHidden = Object.getOwnPropertyDescriptor(document, "hidden");
    Object.defineProperty(document, "hidden", {
      configurable: true,
      get: () => hiddenValue,
    });

    server.use(
      http.get("/api/v1/video-projects/:projectId/events/stream", ({ request }) => {
        callCount += 1;
        seenLastIds.push(request.headers.get("Last-Event-ID"));
        if (callCount === 1) {
          const stream = new ReadableStream({
            start(controller) {
              controller.enqueue(new TextEncoder().encode(encodeFrames(seq.events.slice(0, 3))));
            },
          });
          return new HttpResponse(stream, {
            status: 200,
            headers: { "Content-Type": "text/event-stream; charset=utf-8" },
          });
        }
        return new HttpResponse(encodeFrames(seq.events.slice(3)), {
          status: 200,
          headers: { "Content-Type": "text/event-stream; charset=utf-8" },
        });
      }),
    );

    try {
      const queryClient = new QueryClient();
      const { result } = renderHook(
        () => useProjectEventStream({ projectId: seq.project_id, baseReconnectMs: 5 }),
        { wrapper: createWrapper(queryClient) },
      );

      await waitFor(() => expect(result.current.lastSequence).toBe(3));

      act(() => {
        hiddenValue = true;
        document.dispatchEvent(new Event("visibilitychange"));
      });
      await waitFor(() => expect(result.current.status).toBe("paused_hidden"));

      act(() => {
        hiddenValue = false;
        document.dispatchEvent(new Event("visibilitychange"));
      });
      await waitFor(() => expect(result.current.status).toBe("closed"));

      expect(seenLastIds).toEqual([null, "3"]);
      expect(result.current.events).toHaveLength(seq.events.length);
    } finally {
      if (origHidden) {
        Object.defineProperty(document, "hidden", origHidden);
      }
    }
  });

  it("stops reconnecting and triggers auth callback on 401", async () => {
    const onUnauthorized = vi.fn();
    registerUnauthorizedHandler(onUnauthorized);
    let callCount = 0;

    server.use(
      http.get("/api/v1/video-projects/:projectId/events/stream", () => {
        callCount += 1;
        return HttpResponse.json(
          {
            type: "/problems/web-session-expired",
            title: "Session expired",
            status: 401,
            detail: "Expired",
            code: "WEB_SESSION_EXPIRED",
            request_id: "req-sse-401",
          },
          { status: 401 },
        );
      }),
    );

    const queryClient = new QueryClient();
    const { result } = renderHook(
      () => useProjectEventStream({ projectId: "proj-1", baseReconnectMs: 5 }),
      { wrapper: createWrapper(queryClient) },
    );

    await waitFor(() => expect(result.current.status).toBe("error"));
    expect(result.current.errorCode).toBe("WEB_SESSION_EXPIRED");
    expect(callCount).toBe(1);
    expect(onUnauthorized).toHaveBeenCalledTimes(1);
  });

  it("opens exactly 1 connection when initialSequence advances on every received event (F-ACC-007)", async () => {
    const seq = getMockEventSequence();
    const totalEvents = seq.events.slice(0, 8);
    let callCount = 0;
    let streamController: ReadableStreamDefaultController<Uint8Array> | null = null;
    const seenLastEventIds: Array<string | null> = [];

    server.use(
      http.get("/api/v1/video-projects/:projectId/events/stream", ({ request }) => {
        callCount += 1;
        seenLastEventIds.push(request.headers.get("Last-Event-ID"));
        if (callCount === 1) {
          const stream = new ReadableStream<Uint8Array>({
            start(controller) {
              streamController = controller;
            },
          });
          return new HttpResponse(stream, {
            status: 200,
            headers: { "Content-Type": "text/event-stream; charset=utf-8" },
          });
        }
        return HttpResponse.json(
          {
            type: "/problems/rate-limited",
            title: "Too many active streams",
            status: 429,
            detail: "Maximum concurrent progress streams (5) reached.",
            code: "RATE_LIMITED",
            request_id: "req-429",
          },
          { status: 429 },
        );
      }),
    );

    const queryClient = new QueryClient();
    const { result, rerender } = renderHook(
      ({ initialSequence }: { initialSequence: number }) =>
        useProjectEventStream({
          projectId: seq.project_id,
          initialSequence,
          baseReconnectMs: 5,
          maxReconnectMs: 20,
        }),
      {
        initialProps: { initialSequence: 0 },
        wrapper: createWrapper(queryClient),
      },
    );

    await waitFor(() => expect(result.current.status).toBe("connected"));

    for (const evt of totalEvents) {
      act(() => {
        streamController?.enqueue(new TextEncoder().encode(encodeFrames([evt])));
      });
      await waitFor(() => expect(result.current.lastSequence).toBe(evt.sequence));
      // Simulate React Query refetching project detail with bumped latest_event_sequence.
      rerender({ initialSequence: evt.sequence });
    }

    expect(callCount).toBe(1);
    expect(seenLastEventIds).toEqual([null]);
    expect(result.current.events).toHaveLength(totalEvents.length);
  });
});
