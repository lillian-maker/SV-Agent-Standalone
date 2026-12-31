import { useSyncExternalStore } from "react";

const SHOW_DELAY_MS = 180;

let inFlightCount = 0;
let isVisible = false;
let showTimer: ReturnType<typeof setTimeout> | null = null;
const listeners = new Set<() => void>();

function notify() {
  for (const listener of listeners) {
    listener();
  }
}

function subscribe(listener: () => void): () => void {
  listeners.add(listener);
  return () => {
    listeners.delete(listener);
  };
}

function getSnapshot(): boolean {
  return isVisible;
}

function beginNavigationLoad() {
  inFlightCount += 1;
  if (inFlightCount === 1 && !showTimer && !isVisible) {
    showTimer = setTimeout(() => {
      showTimer = null;
      if (inFlightCount > 0 && !isVisible) {
        isVisible = true;
        notify();
      }
    }, SHOW_DELAY_MS);
  }
}

function endNavigationLoad() {
  inFlightCount = Math.max(0, inFlightCount - 1);
  if (inFlightCount === 0) {
    if (showTimer) {
      clearTimeout(showTimer);
      showTimer = null;
    }
    if (isVisible) {
      isVisible = false;
      notify();
    }
  }
}

/**
 * Track a lazy chunk import promise. Delays visual indicator by 180ms to avoid
 * flashing on cached transitions while staying well within 300ms on slow networks.
 */
export function trackLazyLoad<T>(promise: Promise<T>): Promise<T> {
  beginNavigationLoad();
  return promise.finally(endNavigationLoad);
}

export function useNavigationProgress(): boolean {
  return useSyncExternalStore(subscribe, getSnapshot, () => false);
}

export function resetNavigationProgressForTests() {
  inFlightCount = 0;
  if (showTimer) {
    clearTimeout(showTimer);
    showTimer = null;
  }
  if (isVisible) {
    isVisible = false;
    notify();
  }
}
