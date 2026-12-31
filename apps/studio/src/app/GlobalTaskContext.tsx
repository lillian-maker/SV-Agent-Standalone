import { useCallback, useMemo, useRef, useState, type ReactNode } from "react";

import type { ProjectStreamEvent } from "../api/types";
import type { GlobalTaskItem, GlobalTaskStatus } from "../components/ui/GlobalTaskBar";
import { useProjectEventStream } from "../features/events/useProjectEventStream";
import {
  GlobalTaskContext,
  type GlobalTaskContextValue,
  type TrackProjectInput,
} from "./useGlobalTasks";

function deriveStatusFromEvent(event: ProjectStreamEvent, current: GlobalTaskStatus): GlobalTaskStatus {
  if (event.event_type === "project.completed") return "completed";
  if (
    event.event_type === "shot.failed" ||
    event.event_type === "assembly.failed" ||
    event.event_type === "project.cancelled"
  ) {
    return "failed";
  }
  if (event.event_type === "shot.reconcile_required") return "pending_reconciliation";
  return current;
}

/**
 * Global background task store connected to F1's useProjectEventStream SSE hook
 * and TanStack Query cache invalidation. Exposed via useGlobalTasks() for F2b.
 */
export function GlobalTaskProvider({ children }: { children: ReactNode }) {
  const [tasks, setTasks] = useState<GlobalTaskItem[]>([]);
  const [tracked, setTracked] = useState<TrackProjectInput | null>(null);
  const lastSeqByProjectRef = useRef<Map<string, number>>(new Map());

  const getTrackedSequence = useCallback(
    (projectId: string) => lastSeqByProjectRef.current.get(projectId) ?? 0,
    [],
  );

  const upsertTask = useCallback((task: GlobalTaskItem) => {
    setTasks((prev) => {
      const idx = prev.findIndex((item) => item.id === task.id);
      if (idx === -1) return [task, ...prev];
      const next = [...prev];
      next[idx] = task;
      return next;
    });
  }, []);

  const dismissTask = useCallback((taskId: string) => {
    setTasks((prev) => prev.filter((item) => item.id !== taskId));
  }, []);

  const trackProject = useCallback((input: TrackProjectInput) => {
    const existingSeq = lastSeqByProjectRef.current.get(input.projectId) ?? 0;
    const nextSeq = Math.max(existingSeq, input.initialSequence ?? 0);
    lastSeqByProjectRef.current.set(input.projectId, nextSeq);
    setTracked({ ...input, initialSequence: nextSeq });
    setTasks((prev) => {
      if (prev.some((item) => item.id === input.projectId)) return prev;
      return [
        {
          id: input.projectId,
          projectId: input.projectId,
          title: input.title,
          summary: input.title,
          status: "running",
        },
        ...prev,
      ];
    });
  }, []);

  const untrackProject = useCallback((projectId: string) => {
    setTracked((prev) => (prev?.projectId === projectId ? null : prev));
  }, []);

  const handleStreamEvent = useCallback((event: ProjectStreamEvent) => {
    const prevSeq = lastSeqByProjectRef.current.get(event.project_id) ?? 0;
    if (event.sequence > prevSeq) {
      lastSeqByProjectRef.current.set(event.project_id, event.sequence);
    }
    setTasks((prev) =>
      prev.map((item) => {
        if (item.projectId !== event.project_id) return item;
        const nextStatus = deriveStatusFromEvent(event, item.status);
        const progressVal =
          typeof event.payload.progress_percent === "number"
            ? event.payload.progress_percent
            : item.progress;
        const summaryVal =
          typeof event.payload.user_message === "string" && event.payload.user_message.length > 0
            ? event.payload.user_message
            : item.summary;
        return {
          ...item,
          status: nextStatus,
          progress: nextStatus === "completed" ? 100 : progressVal,
          summary: summaryVal,
        };
      }),
    );
  }, []);

  useProjectEventStream({
    projectId: tracked?.projectId,
    initialSequence: tracked?.initialSequence ?? 0,
    enabled: Boolean(tracked?.projectId),
    onEvent: handleStreamEvent,
  });

  const value = useMemo<GlobalTaskContextValue>(
    () => ({
      tasks,
      trackedProjectId: tracked?.projectId ?? null,
      getTrackedSequence,
      trackProject,
      untrackProject,
      upsertTask,
      dismissTask,
    }),
    [tasks, tracked?.projectId, getTrackedSequence, trackProject, untrackProject, upsertTask, dismissTask],
  );

  return <GlobalTaskContext.Provider value={value}>{children}</GlobalTaskContext.Provider>;
}
