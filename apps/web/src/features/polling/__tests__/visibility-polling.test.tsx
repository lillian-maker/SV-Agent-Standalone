import { act, renderHook } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import {
  DEFAULT_MAX_BACKOFF_MS,
  pollingIntervalWithBackoff,
  useDocumentHidden,
  useRefetchOnVisible,
} from "../useVisibilityPolling";

function setDocumentHidden(hidden: boolean) {
  Object.defineProperty(document, "hidden", {
    configurable: true,
    value: hidden,
  });
  act(() => {
    document.dispatchEvent(new Event("visibilitychange"));
  });
}

describe("useVisibilityPolling helpers", () => {
  afterEach(() => {
    setDocumentHidden(false);
  });

  it("stops polling when inactive or hidden", () => {
    expect(
      pollingIntervalWithBackoff({
        active: false,
        hidden: false,
        baseMs: 2000,
        failureCount: 0,
      }),
    ).toBe(false);
    expect(
      pollingIntervalWithBackoff({
        active: true,
        hidden: true,
        baseMs: 2000,
        failureCount: 0,
      }),
    ).toBe(false);
  });

  it("applies exponential backoff with a finite cap", () => {
    expect(
      pollingIntervalWithBackoff({
        active: true,
        hidden: false,
        baseMs: 2000,
        failureCount: 0,
      }),
    ).toBe(2000);
    expect(
      pollingIntervalWithBackoff({
        active: true,
        hidden: false,
        baseMs: 2000,
        failureCount: 1,
      }),
    ).toBe(4000);
    expect(
      pollingIntervalWithBackoff({
        active: true,
        hidden: false,
        baseMs: 3000,
        failureCount: 2,
      }),
    ).toBe(12000);
    expect(
      pollingIntervalWithBackoff({
        active: true,
        hidden: false,
        baseMs: 3000,
        failureCount: 10,
      }),
    ).toBe(DEFAULT_MAX_BACKOFF_MS);
  });

  it("tracks document visibility changes", () => {
    setDocumentHidden(false);
    const { result } = renderHook(() => useDocumentHidden());
    expect(result.current).toBe(false);

    setDocumentHidden(true);
    expect(result.current).toBe(true);

    setDocumentHidden(false);
    expect(result.current).toBe(false);
  });

  it("calls onVisible once only when transitioning hidden -> visible while active", () => {
    const onVisible = vi.fn();
    const { rerender } = renderHook(
      ({ hidden, active }) => useRefetchOnVisible(hidden, active, onVisible),
      { initialProps: { hidden: false, active: true } },
    );
    expect(onVisible).not.toHaveBeenCalled();

    rerender({ hidden: true, active: true });
    expect(onVisible).not.toHaveBeenCalled();

    rerender({ hidden: false, active: true });
    expect(onVisible).toHaveBeenCalledTimes(1);

    // Staying visible does not re-trigger.
    rerender({ hidden: false, active: true });
    expect(onVisible).toHaveBeenCalledTimes(1);

    // Transitioning back to visible while inactive does not trigger.
    rerender({ hidden: true, active: false });
    rerender({ hidden: false, active: false });
    expect(onVisible).toHaveBeenCalledTimes(1);
  });
});
