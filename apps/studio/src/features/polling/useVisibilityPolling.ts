import { useEffect, useRef, useState } from "react";

export const DEFAULT_MAX_BACKOFF_MS = 30_000;

export function useDocumentHidden(): boolean {
  const [hidden, setHidden] = useState(
    () => globalThis.document?.hidden ?? false,
  );
  useEffect(() => {
    const update = () => setHidden(globalThis.document.hidden);
    globalThis.document?.addEventListener("visibilitychange", update);
    return () =>
      globalThis.document?.removeEventListener("visibilitychange", update);
  }, []);
  return hidden;
}

export function pollingIntervalWithBackoff({
  active,
  hidden,
  baseMs,
  failureCount,
  maxMs = DEFAULT_MAX_BACKOFF_MS,
}: {
  active: boolean;
  hidden: boolean;
  baseMs: number;
  failureCount: number;
  maxMs?: number;
}): number | false {
  if (!active || hidden) return false;
  const safeFailures = Number.isFinite(failureCount)
    ? Math.max(0, Math.floor(failureCount))
    : 0;
  return Math.min(baseMs * 2 ** safeFailures, maxMs);
}

/**
 * Triggers `onVisible` once whenever the tab transitions from hidden -> visible
 * while `active` is true. Never fires on initial mount.
 */
export function useRefetchOnVisible(
  hidden: boolean,
  active: boolean,
  onVisible: () => void,
): void {
  const wasHiddenRef = useRef(hidden);
  const onVisibleRef = useRef(onVisible);
  useEffect(() => {
    onVisibleRef.current = onVisible;
  }, [onVisible]);

  useEffect(() => {
    const transitionedToVisible = wasHiddenRef.current && !hidden;
    wasHiddenRef.current = hidden;
    if (transitionedToVisible && active) {
      onVisibleRef.current();
    }
  }, [hidden, active]);
}
