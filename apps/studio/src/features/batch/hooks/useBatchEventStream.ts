import { useQueryClient } from "@tanstack/react-query";
import { useEffect, useRef, useState } from "react";

import { openBatchEventStream } from "../../../api/batchStream";
import { isAbortError, notifyUnauthorized, parseProblemFromResponse } from "../../../api/http";
import { reportNetworkOffline, reportNetworkOnline } from "../../../api/networkStatus";

export type BatchStreamStatus =
  | "idle"
  | "connecting"
  | "connected"
  | "reconnecting"
  | "closed"
  | "error";

const TERMINAL_BATCH_EVENTS = new Set([
  "batch.completed",
  "batch.partial_completed",
  "batch.failed",
  "batch.cancelled",
]);

interface ParsedSseFrame {
  id?: string;
  event?: string;
  retry?: number;
  data?: string;
}

function parseSseFrames(buffer: string): { frames: ParsedSseFrame[]; rest: string } {
  const normalized = buffer.replaceAll("\r\n", "\n").replaceAll("\r", "\n");
  const blocks = normalized.split("\n\n");
  const rest = blocks.pop() ?? "";
  const frames: ParsedSseFrame[] = [];
  for (const block of blocks) {
    if (!block.trim()) continue;
    const frame: ParsedSseFrame = {};
    const dataLines: string[] = [];
    for (const line of block.split("\n")) {
      if (line.startsWith(":")) continue;
      const idx = line.indexOf(":");
      const field = idx === -1 ? line : line.slice(0, idx);
      let value = idx === -1 ? "" : line.slice(idx + 1);
      if (value.startsWith(" ")) value = value.slice(1);
      if (field === "id") frame.id = value;
      else if (field === "event") frame.event = value;
      else if (field === "retry") {
        const parsed = Number(value);
        if (Number.isFinite(parsed) && parsed >= 0) frame.retry = parsed;
      } else if (field === "data") {
        dataLines.push(value);
      }
    }
    if (dataLines.length > 0) {
      frame.data = dataLines.join("\n");
      frames.push(frame);
    }
  }
  return { frames, rest };
}

export const BATCH_STREAM_INVALIDATE_DELAY_MS = 600;
export const BATCH_FALLBACK_POLL_INTERVAL_MS = 3000;
const DEFAULT_BASE_RECONNECT_MS = 1000;
const DEFAULT_MAX_RECONNECT_MS = 30_000;

/**
 * Single batch-level SSE subscription with after_sequence resume, trailing-throttled invalidation,
 * and server-state self-healing.
 * Never open per-variant project streams (tenant SSE limit defaults to 5).
 */
export function useBatchEventStream(params: {
  batchId: string | null | undefined;
  initialSequence?: number;
  enabled?: boolean;
  invalidateDelayMs?: number;
  baseReconnectMs?: number;
  maxReconnectMs?: number;
}) {
  const {
    batchId,
    initialSequence = 0,
    enabled = true,
    invalidateDelayMs = BATCH_STREAM_INVALIDATE_DELAY_MS,
    baseReconnectMs = DEFAULT_BASE_RECONNECT_MS,
    maxReconnectMs = DEFAULT_MAX_RECONNECT_MS,
  } = params;
  const queryClient = useQueryClient();
  const [status, setStatus] = useState<BatchStreamStatus>("idle");
  const [lastSequence, setLastSequence] = useState(initialSequence);
  const [errorCode, setErrorCode] = useState<string | null>(null);

  const initialSeqRef = useRef(initialSequence);
  const lastSeqRef = useRef(initialSequence);
  const initializedBatchRef = useRef<string | null>(null);

  useEffect(() => {
    initialSeqRef.current = initialSequence;
  }, [initialSequence]);

  useEffect(() => {
    if (!batchId || !enabled) return;

    if (initializedBatchRef.current !== batchId) {
      initializedBatchRef.current = batchId;
      lastSeqRef.current = initialSeqRef.current;
      setLastSequence(initialSeqRef.current);
      setErrorCode(null);
    }

    let disposed = false;
    let controller: AbortController | null = null;
    let timer: ReturnType<typeof setTimeout> | null = null;
    let invalidateTimer: ReturnType<typeof setTimeout> | null = null;
    let attempt = 0;
    let hasConnectedOnce = false;
    let serverRetryMs: number | null = null;

    const clearInvalidateTimer = () => {
      if (invalidateTimer !== null) {
        clearTimeout(invalidateTimer);
        invalidateTimer = null;
      }
    };

    const flushInvalidateNow = () => {
      clearInvalidateTimer();
      void queryClient.invalidateQueries({ queryKey: ["studio", "batch", batchId] });
    };

    const scheduleInvalidate = () => {
      if (disposed || invalidateTimer !== null) return;
      invalidateTimer = setTimeout(() => {
        invalidateTimer = null;
        if (!disposed) {
          void queryClient.invalidateQueries({ queryKey: ["studio", "batch", batchId] });
        }
      }, invalidateDelayMs);
    };

    const scheduleReconnect = (delayOverride?: number) => {
      if (disposed) return;
      const delay =
        delayOverride ??
        Math.min(
          serverRetryMs ?? baseReconnectMs * 2 ** Math.max(0, attempt - 1),
          maxReconnectMs,
        );
      setStatus("reconnecting");
      timer = setTimeout(() => {
        void connect();
      }, delay);
    };

    const handleFrame = (frame: ParsedSseFrame) => {
      if (frame.retry !== undefined) serverRetryMs = frame.retry;
      if (!frame.data) return;
      let parsed: Record<string, unknown>;
      try {
        parsed = JSON.parse(frame.data) as Record<string, unknown>;
      } catch {
        return;
      }
      const seq = typeof parsed.sequence === "number" ? parsed.sequence : Number(frame.id ?? "0");
      if (Number.isFinite(seq) && seq > lastSeqRef.current) {
        lastSeqRef.current = seq;
        setLastSequence(seq);
      }

      const evType = typeof parsed.event_type === "string" ? parsed.event_type : frame.event ?? "";
      if (TERMINAL_BATCH_EVENTS.has(evType)) {
        disposed = true;
        flushInvalidateNow();
        setStatus("closed");
        controller?.abort();
      } else {
        scheduleInvalidate();
      }
    };

    const connect = async () => {
      if (disposed) return;
      attempt += 1;
      controller = new AbortController();
      setStatus(attempt === 1 && !hasConnectedOnce ? "connecting" : "reconnecting");

      try {
        const res = await openBatchEventStream(batchId, lastSeqRef.current, controller.signal);
        reportNetworkOnline();

        if (res.status === 401) {
          const problem = await parseProblemFromResponse(res, controller.signal);
          disposed = true;
          setErrorCode(problem.code);
          setStatus("error");
          notifyUnauthorized({ status: 401, code: problem.code, detail: problem.detail, reason: problem.reason });
          return;
        }
        if (res.status === 403 || res.status === 404) {
          const problem = await parseProblemFromResponse(res, controller.signal);
          disposed = true;
          setErrorCode(problem.code);
          setStatus("error");
          return;
        }
        if (res.status === 429 || res.status === 503) {
          const problem = await parseProblemFromResponse(res, controller.signal);
          const delayMs = problem.retry_after_seconds !== undefined
            ? Math.min(problem.retry_after_seconds * 1000, maxReconnectMs)
            : undefined;
          setErrorCode(problem.code);
          // Resync immediately on rate-limit/unavailable cooldown (matches W5-FIX4 workspace contract).
          flushInvalidateNow();
          scheduleReconnect(delayMs);
          return;
        }
        if (!res.ok || !res.body) {
          scheduleReconnect();
          return;
        }

        const wasReconnect = attempt > 1 || hasConnectedOnce;
        hasConnectedOnce = true;
        attempt = 0;
        setErrorCode(null);
        setStatus("connected");
        if (wasReconnect) {
          // Self-heal state whenever a reconnect succeeds.
          flushInvalidateNow();
        }

        const reader = res.body.getReader();
        const decoder = new TextDecoder();
        let buffer = "";
        while (!disposed) {
          const { done, value } = await reader.read();
          if (done) break;
          buffer += decoder.decode(value, { stream: true });
          const parsed = parseSseFrames(buffer);
          buffer = parsed.rest;
          for (const frame of parsed.frames) {
            handleFrame(frame);
            if (disposed) break;
          }
        }
        if (!disposed) {
          scheduleReconnect();
        }
      } catch (err) {
        if (disposed || isAbortError(err) || controller?.signal.aborted) return;
        reportNetworkOffline();
        flushInvalidateNow();
        scheduleReconnect();
      }
    };

    void connect();

    return () => {
      disposed = true;
      if (timer !== null) clearTimeout(timer);
      clearInvalidateTimer();
      controller?.abort();
    };
  }, [batchId, enabled, invalidateDelayMs, baseReconnectMs, maxReconnectMs, queryClient]);

  return {
    status: !enabled || !batchId ? "idle" : status,
    lastSequence,
    errorCode: !enabled || !batchId ? null : errorCode,
  };
}
