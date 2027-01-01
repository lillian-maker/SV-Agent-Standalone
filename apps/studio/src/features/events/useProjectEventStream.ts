import { useQueryClient } from "@tanstack/react-query";
import { useEffect, useRef, useState } from "react";

import {
  apiUrl,
  assertAllowedEndpoint,
  encodePathSegment,
  isAbortError,
  notifyUnauthorized,
  parseProblemFromResponse,
} from "../../api/http";
import { reportNetworkOffline, reportNetworkOnline } from "../../api/networkStatus";
import type { ProjectStreamEvent } from "../../api/types";
import { useDocumentHidden } from "../polling/useVisibilityPolling";

export type EventStreamStatus =
  | "idle"
  | "connecting"
  | "connected"
  | "paused_hidden"
  | "reconnecting"
  | "closed"
  | "error";

export interface UseProjectEventStreamOptions {
  projectId: string | null | undefined;
  initialSequence?: number;
  enabled?: boolean;
  onEvent?: (event: ProjectStreamEvent) => void;
  baseReconnectMs?: number;
  maxReconnectMs?: number;
}

export interface UseProjectEventStreamResult {
  status: EventStreamStatus;
  events: ProjectStreamEvent[];
  lastSequence: number;
  errorCode: string | null;
}

const TERMINAL_EVENT_TYPES = new Set(["project.completed", "project.cancelled"]);
const DEFAULT_BASE_RECONNECT_MS = 1000;
const DEFAULT_MAX_RECONNECT_MS = 30_000;

interface ParsedFrame {
  id?: string;
  event?: string;
  retry?: number;
  data?: string;
}

function parseSseChunk(buffer: string): { frames: ParsedFrame[]; rest: string } {
  const normalized = buffer.replaceAll("\r\n", "\n").replaceAll("\r", "\n");
  const blocks = normalized.split("\n\n");
  const rest = blocks.pop() ?? "";
  const frames: ParsedFrame[] = [];

  for (const block of blocks) {
    if (!block.trim()) continue;
    const frame: ParsedFrame = {};
    const dataLines: string[] = [];
    for (const line of block.split("\n")) {
      if (line.startsWith(":")) continue;
      const colonIdx = line.indexOf(":");
      const field = colonIdx === -1 ? line : line.slice(0, colonIdx);
      let value = colonIdx === -1 ? "" : line.slice(colonIdx + 1);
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

function isProjectStreamEvent(value: unknown): value is ProjectStreamEvent {
  if (typeof value !== "object" || value === null || Array.isArray(value)) return false;
  const record = value as Record<string, unknown>;
  return (
    typeof record.sequence === "number" &&
    Number.isInteger(record.sequence) &&
    record.sequence >= 1 &&
    typeof record.event_type === "string" &&
    typeof record.project_id === "string" &&
    typeof record.occurred_at === "string" &&
    typeof record.payload === "object" &&
    record.payload !== null
  );
}

export function useProjectEventStream({
  projectId,
  initialSequence = 0,
  enabled = true,
  onEvent,
  baseReconnectMs = DEFAULT_BASE_RECONNECT_MS,
  maxReconnectMs = DEFAULT_MAX_RECONNECT_MS,
}: UseProjectEventStreamOptions): UseProjectEventStreamResult {
  const queryClient = useQueryClient();
  const hidden = useDocumentHidden();
  // Key state ONLY by projectId so refreshed latest_event_sequence never aborts/reconnects the stream (F-ACC-007).
  const streamKey = projectId ?? "";

  interface StreamState {
    key: string;
    status: EventStreamStatus;
    events: ProjectStreamEvent[];
    lastSequence: number;
    errorCode: string | null;
  }

  const [state, setState] = useState<StreamState>({
    key: streamKey,
    status: "idle",
    events: [],
    lastSequence: initialSequence,
    errorCode: null,
  });

  const initialSequenceRef = useRef(initialSequence);
  const initializedProjectRef = useRef<string | null>(null);
  const lastSeqRef = useRef(initialSequence);
  const seenSeqsRef = useRef<Set<number>>(new Set());
  const onEventRef = useRef(onEvent);

  useEffect(() => {
    initialSequenceRef.current = initialSequence;
  }, [initialSequence]);

  useEffect(() => {
    onEventRef.current = onEvent;
  }, [onEvent]);

  useEffect(() => {
    if (!projectId) {
      initializedProjectRef.current = null;
      return;
    }
    if (!enabled || hidden) {
      return;
    }

    if (initializedProjectRef.current !== projectId) {
      initializedProjectRef.current = projectId;
      const startSeq = initialSequenceRef.current;
      lastSeqRef.current = startSeq;
      seenSeqsRef.current = new Set();
    }

    let disposed = false;
    let activeController: AbortController | null = null;
    let reconnectTimer: ReturnType<typeof setTimeout> | null = null;
    let attempt = 0;
    let serverRetryMs: number | null = null;

    const patchState = (updater: (prev: StreamState) => StreamState) => {
      setState((prev) => {
        const base: StreamState =
          prev.key === streamKey
            ? prev
            : {
                key: streamKey,
                status: "idle",
                events: [],
                lastSequence: lastSeqRef.current,
                errorCode: null,
              };
        return updater(base);
      });
    };

    const scheduleReconnect = (delayMs?: number) => {
      if (disposed) return;
      const computed =
        delayMs ??
        Math.min(
          serverRetryMs ?? baseReconnectMs * 2 ** Math.max(0, attempt - 1),
          maxReconnectMs,
        );
      patchState((prev) => ({ ...prev, status: "reconnecting" }));
      reconnectTimer = setTimeout(() => {
        void connect();
      }, computed);
    };

    const handleFrame = (
      frame: ParsedFrame,
    ): { invalidateProject: boolean; invalidateShots: boolean } => {
      if (frame.retry !== undefined) {
        serverRetryMs = frame.retry;
      }
      if (!frame.data) {
        return { invalidateProject: false, invalidateShots: false };
      }
      let parsed: unknown;
      try {
        parsed = JSON.parse(frame.data);
      } catch {
        return { invalidateProject: false, invalidateShots: false };
      }
      if (!isProjectStreamEvent(parsed)) {
        return { invalidateProject: false, invalidateShots: false };
      }

      if (parsed.sequence <= lastSeqRef.current || seenSeqsRef.current.has(parsed.sequence)) {
        return { invalidateProject: false, invalidateShots: false };
      }

      const hasGap = lastSeqRef.current > 0 && parsed.sequence > lastSeqRef.current + 1;

      seenSeqsRef.current.add(parsed.sequence);
      lastSeqRef.current = parsed.sequence;
      patchState((prev) => ({
        ...prev,
        lastSequence: parsed.sequence,
        events: [...prev.events, parsed],
      }));
      onEventRef.current?.(parsed);

      const invalidateShots = hasGap || parsed.event_type.startsWith("shot.");

      if (TERMINAL_EVENT_TYPES.has(parsed.event_type)) {
        disposed = true;
        patchState((prev) => ({ ...prev, status: "closed" }));
        activeController?.abort();
      }

      return { invalidateProject: true, invalidateShots };
    };

    const connect = async () => {
      if (disposed) return;
      attempt += 1;
      const controller = new AbortController();
      activeController = controller;
      patchState((prev) => ({
        ...prev,
        status: attempt === 1 ? "connecting" : "reconnecting",
      }));

      const path = `/api/v1/video-projects/${encodePathSegment(projectId)}/events/stream?after_sequence=${lastSeqRef.current}`;
      const headers = new Headers({ Accept: "text/event-stream" });
      if (lastSeqRef.current > 0) {
        headers.set("Last-Event-ID", String(lastSeqRef.current));
      }

      try {
        const response = await fetch(apiUrl(assertAllowedEndpoint(path)), {
          method: "GET",
          credentials: "same-origin",
          headers,
          signal: controller.signal,
        });
        reportNetworkOnline();

        if (response.status === 401) {
          const problem = await parseProblemFromResponse(response, controller.signal);
          disposed = true;
          patchState((prev) => ({ ...prev, errorCode: problem.code, status: "error" }));
          notifyUnauthorized({
            status: 401,
            code: problem.code,
            detail: problem.detail,
            reason: problem.reason,
          });
          return;
        }

        if (response.status === 403 || response.status === 404) {
          const problem = await parseProblemFromResponse(response, controller.signal);
          disposed = true;
          patchState((prev) => ({ ...prev, errorCode: problem.code, status: "error" }));
          return;
        }

        if (response.status === 429 || response.status === 503) {
          const problem = await parseProblemFromResponse(response, controller.signal);
          const delayMs =
            problem.retry_after_seconds !== undefined
              ? Math.min(problem.retry_after_seconds * 1000, maxReconnectMs)
              : undefined;
          patchState((prev) => ({ ...prev, errorCode: problem.code }));
          void queryClient.invalidateQueries({ queryKey: ["studio", "project", projectId] });
          void queryClient.invalidateQueries({ queryKey: ["studio", "shots", projectId] });
          scheduleReconnect(delayMs);
          return;
        }

        if (!response.ok || !response.body) {
          scheduleReconnect();
          return;
        }

        const wasReconnect = attempt > 1;
        attempt = 0;
        patchState((prev) => ({ ...prev, errorCode: null, status: "connected" }));
        if (wasReconnect) {
          void queryClient.invalidateQueries({ queryKey: ["studio", "project", projectId] });
          void queryClient.invalidateQueries({ queryKey: ["studio", "shots", projectId] });
        }

        const reader = response.body.getReader();
        const decoder = new TextDecoder();
        let buffer = "";

        while (!disposed) {
          const { done, value } = await reader.read();
          if (done) break;
          buffer += decoder.decode(value, { stream: true });
          const parsed = parseSseChunk(buffer);
          buffer = parsed.rest;
          let chunkInvalidateProject = false;
          let chunkInvalidateShots = false;
          for (const frame of parsed.frames) {
            const flags = handleFrame(frame);
            if (flags.invalidateProject) chunkInvalidateProject = true;
            if (flags.invalidateShots) chunkInvalidateShots = true;
            if (disposed) break;
          }
          if (chunkInvalidateProject) {
            void queryClient.invalidateQueries({ queryKey: ["studio", "project", projectId] });
          }
          if (chunkInvalidateShots) {
            void queryClient.invalidateQueries({ queryKey: ["studio", "shots", projectId] });
          }
        }

        if (!disposed) {
          scheduleReconnect();
        }
      } catch (error) {
        if (disposed || isAbortError(error) || controller.signal.aborted) {
          return;
        }
        reportNetworkOffline();
        scheduleReconnect();
      }
    };

    void connect();

    return () => {
      disposed = true;
      if (reconnectTimer !== null) clearTimeout(reconnectTimer);
      activeController?.abort();
    };
  }, [projectId, streamKey, enabled, hidden, queryClient, baseReconnectMs, maxReconnectMs]);

  const active = state.key === streamKey;
  const effectiveStatus: EventStreamStatus =
    !enabled || !projectId
      ? "idle"
      : hidden
        ? "paused_hidden"
        : active
          ? state.status
          : "idle";

  return {
    status: effectiveStatus,
    events: active ? state.events : [],
    lastSequence: active ? state.lastSequence : initialSequence,
    errorCode: active ? state.errorCode : null,
  };
}
