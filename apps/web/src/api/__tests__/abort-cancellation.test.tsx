import { QueryClientProvider } from "@tanstack/react-query";
import { render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter, Route, Routes, useNavigate } from "react-router-dom";
import { afterEach, describe, expect, it } from "vitest";

import {
  ApiResponseParseError,
  ApiTransportError,
  api,
  isAbortError,
} from "../client";
import { request } from "../http";
import { isUnknownOperationFailure } from "../../features/operationRecovery";
import { createAppQueryClient, shouldRetryQuery } from "../../queryClient";
import { ProductDetailPage } from "../../routes/ProductDetailPage";

const originalFetch = globalThis.fetch;

afterEach(() => {
  globalThis.fetch = originalFetch;
});

describe("AbortSignal cancellation", () => {
  it("forwards AbortSignal and rejects with AbortError instead of ApiTransportError", async () => {
    const controller = new AbortController();
    let seenSignal: AbortSignal | null = null;
    globalThis.fetch = async (_input, init) => {
      seenSignal = init?.signal ?? null;
      return new Promise<Response>((_resolve, reject) => {
        init?.signal?.addEventListener("abort", () => {
          reject(new DOMException("aborted", "AbortError"));
        });
      });
    };

    const promise = request<unknown>("/api/v1/products", { signal: controller.signal });
    controller.abort();
    let caught: unknown = null;
    try {
      await promise;
    } catch (err) {
      caught = err;
    }
    expect(seenSignal).toBe(controller.signal);
    expect(isAbortError(caught)).toBe(true);
    expect(caught).not.toBeInstanceOf(ApiTransportError);
    expect(caught).not.toBeInstanceOf(ApiResponseParseError);
    expect(shouldRetryQuery(0, caught)).toBe(false);
    expect(isUnknownOperationFailure(caught)).toBe(false);
  });

  it("aborts pending response.json() with AbortError rather than ApiResponseParseError", async () => {
    const controller = new AbortController();
    globalThis.fetch = async () =>
      new Response(
        new ReadableStream({
          start(streamController) {
            controller.abort();
            streamController.error(new DOMException("aborted", "AbortError"));
          },
        }),
        { status: 200, headers: { "Content-Type": "application/json" } },
      );

    let caught: unknown = null;
    try {
      await api.listProducts({ signal: controller.signal });
    } catch (err) {
      caught = err;
    }
    expect(isAbortError(caught)).toBe(true);
    expect(caught).not.toBeInstanceOf(ApiResponseParseError);
  });

  it("aborts in-flight query on route switch without retrying or showing unknown error", async () => {
    let requestCount = 0;
    let capturedSignal: AbortSignal | null = null;
    globalThis.fetch = async (_input, init) => {
      requestCount += 1;
      capturedSignal = init?.signal ?? null;
      return new Promise<Response>((_resolve, reject) => {
        init?.signal?.addEventListener("abort", () => {
          reject(new DOMException("aborted", "AbortError"));
        });
      });
    };

    const navRef: { go: (() => void) | null } = { go: null };
    function Switcher() {
      const navigate = useNavigate();
      navRef.go = () => {
        void navigate("/away");
      };
      return <ProductDetailPage />;
    }

    const queryClient = createAppQueryClient();
    const view = render(
      <QueryClientProvider client={queryClient}>
        <MemoryRouter initialEntries={["/products/p-abort-1"]}>
          <Routes>
            <Route path="/products/:id" element={<Switcher />} />
            <Route path="/away" element={<div>Away Page</div>} />
          </Routes>
        </MemoryRouter>
      </QueryClientProvider>,
    );

    await waitFor(() => {
      expect(requestCount).toBe(1);
    });
    expect(capturedSignal).not.toBeNull();
    expect(capturedSignal!.aborted).toBe(false);

    navRef.go?.();
    await waitFor(() => {
      expect(screen.getByText("Away Page")).toBeVisible();
    });
    await waitFor(() => {
      expect(capturedSignal!.aborted).toBe(true);
    });
    expect(requestCount).toBe(1);
    expect(screen.queryByText(/未知错误|请求状态未知/)).toBeNull();
    expect(screen.queryByRole("alert")).toBeNull();

    view.unmount();
  });

  it("aborts in-flight query on component unmount without retry", async () => {
    let requestCount = 0;
    let capturedSignal: AbortSignal | null = null;
    globalThis.fetch = async (_input, init) => {
      requestCount += 1;
      capturedSignal = init?.signal ?? null;
      return new Promise<Response>((_resolve, reject) => {
        init?.signal?.addEventListener("abort", () => {
          reject(new DOMException("aborted", "AbortError"));
        });
      });
    };

    const queryClient = createAppQueryClient();
    const view = render(
      <QueryClientProvider client={queryClient}>
        <MemoryRouter initialEntries={["/products/p-unmount-1"]}>
          <Routes>
            <Route path="/products/:id" element={<ProductDetailPage />} />
          </Routes>
        </MemoryRouter>
      </QueryClientProvider>,
    );

    await waitFor(() => {
      expect(requestCount).toBe(1);
    });
    view.unmount();
    await waitFor(() => {
      expect(capturedSignal!.aborted).toBe(true);
    });
    expect(requestCount).toBe(1);
  });
});
