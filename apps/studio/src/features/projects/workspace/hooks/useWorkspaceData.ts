import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";

import type { ProjectStreamEvent } from "../../../../api/types";
import { useGlobalTasks } from "../../../../app/useGlobalTasks";
import type { GlobalTaskItem } from "../../../../components/ui/GlobalTaskBar";
import { useProjectEventStream } from "../../../events/useProjectEventStream";
import { generateClientId } from "../../../operationRecovery";
import { useDocumentHidden, useRefetchOnVisible } from "../../../polling/useVisibilityPolling";
import { workspaceApi } from "../../shared/api";
import { projectQueryKeys } from "../../shared/queryKeys";
import {
  applyStreamEventToProject,
  applyStreamEventToShots,
} from "../../shared/statusMap";
import { pluralEn } from "../../../shared/pluralize";
import type {
  AssembleInput,
  BudgetOverrideInput,
  GateKey,
  ProjectCancelSummary,
  ShotCreateRequest,
  ShotListOutput,
  ShotOutput,
  ShotUpdateRequest,
  StudioProjectDetailOutput,
} from "../../shared/types";
import {
  interpolate,
  useWorkspaceMessages,
  type WorkspaceMessages,
} from "../workspaceMessages";
import {
  clearWorkspaceInflight,
  readWorkspaceInflight,
  writeWorkspaceInflight,
  type WorkspaceInflightRecord,
} from "../workspaceStateStorage";

export function buildWorkspaceGlobalTaskItem({
  project,
  shots,
  isRunning,
  msg,
}: {
  project: Pick<StudioProjectDetailOutput, "id" | "title" | "status">;
  shots: ReadonlyArray<Pick<ShotOutput, "status">>;
  isRunning: boolean;
  msg: WorkspaceMessages;
}): GlobalTaskItem | null {
  const reconcilingCount = shots.filter(
    (s) => s.status === "reconciling" || s.status === "pending_reconciliation",
  ).length;
  const completedCount = shots.filter(
    (s) => s.status === "succeeded" || s.status === "completed",
  ).length;
  const failedCount = shots.filter((s) => s.status === "failed").length;

  if (isRunning) {
    const pct =
      shots.length > 0 ? Math.round((completedCount / shots.length) * 100) : 10;
    return {
      id: project.id,
      projectId: project.id,
      title: project.title,
      summary: interpolate(msg.globalTaskRunningSummary, {
        done: completedCount,
        total: shots.length,
        shotWord: pluralEn(shots.length, "shot"),
      }),
      progress: pct,
      status: "running",
    };
  }
  if (reconcilingCount > 0) {
    return {
      id: project.id,
      projectId: project.id,
      title: project.title,
      summary: interpolate(msg.globalTaskReconcilingSummary, {
        count: reconcilingCount,
        shotWord: pluralEn(reconcilingCount, "shot"),
      }),
      status: "pending_reconciliation",
    };
  }
  if (failedCount > 0) {
    return {
      id: project.id,
      projectId: project.id,
      title: project.title,
      summary: interpolate(msg.globalTaskFailedSummary, {
        count: failedCount,
        shotWord: pluralEn(failedCount, "shot"),
        pronoun: failedCount === 1 ? "it" : "them",
      }),
      status: "failed",
    };
  }
  if (project.status === "completed") {
    return {
      id: project.id,
      projectId: project.id,
      title: project.title,
      summary: interpolate(msg.globalTaskCompletedSummary, {
        completedPrefix: shots.length === 1 ? "" : "All ",
        total: shots.length,
        shotWord: pluralEn(shots.length, "shot"),
      }),
      progress: 100,
      status: "completed",
    };
  }
  return null;
}

export function useWorkspaceData(projectId: string) {
  const queryClient = useQueryClient();
  const hidden = useDocumentHidden();
  const msg = useWorkspaceMessages();
  const {
    trackProject,
    untrackProject,
    upsertTask,
    trackedProjectId,
    getTrackedSequence,
  } = useGlobalTasks();

  const [shotProgress, setShotProgress] = useState<Record<string, number>>({});
  const [cancelSummary, setCancelSummary] = useState<ProjectCancelSummary | null>(null);
  const [pendingInflight, setPendingInflight] = useState<WorkspaceInflightRecord | null>(() =>
    readWorkspaceInflight(projectId),
  );
  const [submittingShotIds, setSubmittingShotIds] = useState<Record<string, boolean>>({});
  const [isGeneratingAll, setIsGeneratingAll] = useState(false);

  const inFlightKeysRef = useRef<Set<string>>(new Set());
  const projectRef = useRef<StudioProjectDetailOutput | undefined>(undefined);
  const shotsRef = useRef<ShotOutput[]>([]);
  const lastSequenceRef = useRef(0);

  const projectQuery = useQuery({
    queryKey: projectQueryKeys.projectDetail(projectId),
    queryFn: ({ signal }) => workspaceApi.getStudioProject(projectId, { signal }),
    enabled: Boolean(projectId),
  });

  const shotsQuery = useQuery({
    queryKey: projectQueryKeys.projectShots(projectId),
    queryFn: ({ signal }) => workspaceApi.listProjectShots(projectId, { signal }),
    enabled: Boolean(projectId),
  });

  const metadataQuery = useQuery({
    queryKey: projectQueryKeys.studioMetadata(),
    queryFn: ({ signal }) => workspaceApi.getStudioMetadata({ signal }),
    staleTime: 5 * 60_000,
  });

  const project = projectQuery.data;
  const shotsData = shotsQuery.data;
  const shots = useMemo(() => shotsData?.items ?? [], [shotsData]);
  const totalDurationSeconds = useMemo(
    () =>
      shotsData?.total_duration_seconds ??
      shots.reduce((sum, item) => sum + item.duration_seconds, 0),
    [shotsData, shots],
  );

  const isTerminal =
    project?.status === "completed" || project?.status === "cancelled";

  const hasActiveShots = useMemo(
    () =>
      shots.some(
        (s) =>
          s.status === "generating" ||
          s.status === "regenerating" ||
          s.status === "queued",
      ),
    [shots],
  );
  const isRunning = project?.status === "running" || hasActiveShots;

  const shouldLoadReview = Boolean(
    project &&
      (project.status === "completed" ||
        project.final_video_url ||
        project.delivery_envelope_ready),
  );

  const reviewQuery = useQuery({
    queryKey: projectQueryKeys.projectReview(projectId),
    queryFn: ({ signal }) => workspaceApi.getProjectReview(projectId, { signal }),
    enabled: shouldLoadReview,
  });

  const envelopeQuery = useQuery({
    queryKey: projectQueryKeys.projectDeliveryEnvelope(projectId),
    queryFn: ({ signal }) => workspaceApi.getProjectDeliveryEnvelope(projectId, { signal }),
    enabled: Boolean(project?.delivery_envelope_ready),
  });

  const estimateTargetDuration: 15 | 30 =
    (project?.target_duration_seconds ?? 15) <= 15 ? 15 : 30;
  const estimateShotCount = Math.max(1, shots.length || 1);
  const estimateSpecKey = `${estimateTargetDuration}:${project?.aspect_ratio ?? "9:16"}:${estimateShotCount}`;

  const estimateQuery = useQuery({
    queryKey: projectQueryKeys.creditEstimate(estimateSpecKey),
    queryFn: ({ signal }) =>
      workspaceApi.estimateCredits(
        {
          target_duration_seconds: estimateTargetDuration,
          aspect_ratio:
            project?.aspect_ratio === "16:9" || project?.aspect_ratio === "1:1"
              ? project.aspect_ratio
              : "9:16",
          shot_count: estimateShotCount,
          quality_tier: "standard",
          include_voiceover: true,
        },
        { signal },
      ),
    enabled: Boolean(project && !isTerminal && shots.length > 0),
    staleTime: 30_000,
  });

  useEffect(() => {
    projectRef.current = project;
    if (project && project.latest_event_sequence > lastSequenceRef.current) {
      lastSequenceRef.current = project.latest_event_sequence;
    }
  }, [project]);

  useEffect(() => {
    shotsRef.current = shots;
  }, [shots]);

  // Clear recovered inflight flag automatically once server reflects active/terminal state.
  useEffect(() => {
    if (!pendingInflight || !project) return;
    if (
      project.status === "running" ||
      project.status === "completed" ||
      project.status === "cancelled" ||
      hasActiveShots
    ) {
      clearWorkspaceInflight(projectId);
      queueMicrotask(() => setPendingInflight(null));
    }
  }, [pendingInflight, project, hasActiveShots, projectId]);

  const handleStreamEvent = useCallback(
    (event: ProjectStreamEvent) => {
      if (event.sequence > lastSequenceRef.current) {
        lastSequenceRef.current = event.sequence;
      }

      if (event.event_type === "shot.progress") {
        const shotId = typeof event.payload.shot_id === "string" ? event.payload.shot_id : null;
        const pct =
          typeof event.payload.progress_percent === "number"
            ? event.payload.progress_percent
            : null;
        if (shotId && pct !== null) {
          setShotProgress((prev) => ({ ...prev, [shotId]: pct }));
        }
      }

      if (event.event_type === "project.cancelled") {
        const p = event.payload;
        setCancelSummary({
          completedCount:
            typeof p.completed_shot_count === "number" ? p.completed_shot_count : 0,
          cancelledCount:
            typeof p.cancelled_shot_count === "number" ? p.cancelled_shot_count : 0,
          reconcilingCount:
            typeof p.reconciling_shot_count === "number" ? p.reconciling_shot_count : 0,
          creditsReleasedTotal:
            typeof p.credits_released_total === "number" ? p.credits_released_total : null,
        });
      }

      // Server-authoritative incremental cache merge.
      let needProjectRefetch = false;
      queryClient.setQueryData<StudioProjectDetailOutput>(
        projectQueryKeys.projectDetail(projectId),
        (prev) => {
          const res = applyStreamEventToProject(prev, event);
          needProjectRefetch = res.needsRefetch;
          return res.next;
        },
      );

      if (event.event_type.startsWith("shot.")) {
        let needShotsRefetch = false;
        queryClient.setQueryData<ShotListOutput>(
          projectQueryKeys.projectShots(projectId),
          (prev) => {
            const res = applyStreamEventToShots(prev, event);
            needShotsRefetch = res.needsRefetch;
            return res.next;
          },
        );
        if (needShotsRefetch) {
          void queryClient.invalidateQueries({
            queryKey: projectQueryKeys.projectShots(projectId),
          });
        }
      }

      if (needProjectRefetch) {
        void queryClient.invalidateQueries({
          queryKey: projectQueryKeys.projectDetail(projectId),
        });
      }

      if (event.event_type === "review.completed") {
        void queryClient.invalidateQueries({
          queryKey: projectQueryKeys.projectReview(projectId),
        });
      }
      if (event.event_type === "project.completed") {
        void queryClient.invalidateQueries({
          queryKey: projectQueryKeys.projectReview(projectId),
        });
        void queryClient.invalidateQueries({
          queryKey: projectQueryKeys.projectDeliveryEnvelope(projectId),
        });
      }
    },
    [projectId, queryClient],
  );

  const stream = useProjectEventStream({
    projectId,
    initialSequence: Math.max(
      project?.latest_event_sequence ?? 0,
      getTrackedSequence(projectId),
    ),
    // Wait until both project & shots initial snapshots are cached (contract §5.1)
    // and GlobalTaskProvider releases tracking for this project so two streams never overlap (F-ACC-007).
    enabled: Boolean(project && shotsData && !isTerminal && trackedProjectId !== projectId),
    onEvent: handleStreamEvent,
  });

  // Polling fallback when SSE hits error or reconnecting state (visibility-aware, contract §5.3).
  useEffect(() => {
    if (
      (stream.status !== "error" && stream.status !== "reconnecting") ||
      hidden ||
      !project ||
      isTerminal
    ) {
      return;
    }
    const timer = setInterval(() => {
      void queryClient.invalidateQueries({ queryKey: projectQueryKeys.projectDetail(projectId) });
      void queryClient.invalidateQueries({ queryKey: projectQueryKeys.projectShots(projectId) });
    }, 3000);
    return () => clearInterval(timer);
  }, [stream.status, hidden, project, isTerminal, projectId, queryClient]);

  useRefetchOnVisible(hidden, Boolean(project && !isTerminal), () => {
    void queryClient.invalidateQueries({ queryKey: projectQueryKeys.projectDetail(projectId) });
    void queryClient.invalidateQueries({ queryKey: projectQueryKeys.projectShots(projectId) });
  });

  // Global background task bar handoff: avoid duplicate SSE while on page, hand off on leave.
  useEffect(() => {
    untrackProject(projectId);
    return () => {
      const latestProject = projectRef.current;
      const latestShots = shotsRef.current;
      const stillRunning =
        latestProject?.status === "running" ||
        latestShots.some((s) => s.status === "generating" || s.status === "regenerating");
      if (latestProject && stillRunning) {
        trackProject({
          projectId,
          title: latestProject.title,
          initialSequence: lastSequenceRef.current,
        });
      }
    };
  }, [projectId, trackProject, untrackProject]);

  useEffect(() => {
    if (!project) return;
    const task = buildWorkspaceGlobalTaskItem({ project, shots, isRunning, msg });
    if (task) {
      upsertTask(task);
    }
  }, [project, shots, isRunning, msg, upsertTask]);

  // Optimistic mutations with rollback on error.
  const updateShotMutation = useMutation({
    mutationFn: ({ shotId, patch }: { shotId: string; patch: ShotUpdateRequest }) =>
      workspaceApi.updateProjectShot(projectId, shotId, patch),
    onMutate: async ({ shotId, patch }) => {
      await queryClient.cancelQueries({ queryKey: projectQueryKeys.projectShots(projectId) });
      const prev = queryClient.getQueryData<ShotListOutput>(
        projectQueryKeys.projectShots(projectId),
      );
      if (prev) {
        queryClient.setQueryData<ShotListOutput>(projectQueryKeys.projectShots(projectId), {
          ...prev,
          items: prev.items.map((item) =>
            item.id === shotId
              ? {
                  ...item,
                  visual_prompt: patch.visual_prompt ?? item.visual_prompt,
                  voiceover_text: patch.voiceover_text ?? item.voiceover_text,
                  caption_text: patch.caption_text ?? item.caption_text,
                  duration_seconds: patch.duration_seconds ?? item.duration_seconds,
                  transition_type: patch.transition_type ?? item.transition_type,
                }
              : item,
          ),
        });
      }
      return { prev };
    },
    onError: (_err, _vars, ctx) => {
      if (ctx?.prev) {
        queryClient.setQueryData(projectQueryKeys.projectShots(projectId), ctx.prev);
      }
    },
    onSuccess: (updated) => {
      queryClient.setQueryData<ShotListOutput>(
        projectQueryKeys.projectShots(projectId),
        (prev) => {
          if (!prev) return prev;
          const nextItems = prev.items.map((item) => (item.id === updated.id ? updated : item));
          return {
            ...prev,
            total_duration_seconds: nextItems.reduce((sum, s) => sum + s.duration_seconds, 0),
            items: nextItems,
          };
        },
      );
    },
  });

  const reorderShotsMutation = useMutation({
    mutationFn: (shotIds: string[]) => workspaceApi.reorderProjectShots(projectId, shotIds),
    onMutate: async (shotIds) => {
      await queryClient.cancelQueries({ queryKey: projectQueryKeys.projectShots(projectId) });
      const prev = queryClient.getQueryData<ShotListOutput>(
        projectQueryKeys.projectShots(projectId),
      );
      if (prev) {
        const map = new Map(prev.items.map((item) => [item.id, item]));
        const reordered = shotIds
          .map((id, idx) => {
            const shot = map.get(id);
            return shot ? { ...shot, position: idx + 1 } : null;
          })
          .filter((item): item is ShotOutput => item !== null);
        queryClient.setQueryData<ShotListOutput>(projectQueryKeys.projectShots(projectId), {
          ...prev,
          items: reordered,
        });
      }
      return { prev };
    },
    onError: (_err, _vars, ctx) => {
      if (ctx?.prev) {
        queryClient.setQueryData(projectQueryKeys.projectShots(projectId), ctx.prev);
      }
    },
    onSuccess: (nextList) => {
      queryClient.setQueryData(projectQueryKeys.projectShots(projectId), nextList);
    },
  });

  const createShotMutation = useMutation({
    mutationFn: (input: ShotCreateRequest) =>
      workspaceApi.createProjectShot(projectId, input, { idempotencyKey: generateClientId() }),
    onSuccess: (created) => {
      queryClient.setQueryData<ShotListOutput>(
        projectQueryKeys.projectShots(projectId),
        (prev) => {
          if (!prev) return prev;
          const nextItems = [...prev.items, created];
          return {
            ...prev,
            total_duration_seconds: nextItems.reduce((sum, s) => sum + s.duration_seconds, 0),
            items: nextItems,
          };
        },
      );
    },
  });

  const deleteShotMutation = useMutation({
    mutationFn: (shotId: string) => workspaceApi.deleteProjectShot(projectId, shotId),
    onMutate: async (shotId) => {
      await queryClient.cancelQueries({ queryKey: projectQueryKeys.projectShots(projectId) });
      const prev = queryClient.getQueryData<ShotListOutput>(
        projectQueryKeys.projectShots(projectId),
      );
      if (prev) {
        const nextItems = prev.items
          .filter((item) => item.id !== shotId)
          .map((item, idx) => ({ ...item, position: idx + 1 }));
        queryClient.setQueryData<ShotListOutput>(projectQueryKeys.projectShots(projectId), {
          ...prev,
          total_duration_seconds: nextItems.reduce((sum, s) => sum + s.duration_seconds, 0),
          items: nextItems,
        });
      }
      return { prev };
    },
    onError: (_err, _vars, ctx) => {
      if (ctx?.prev) {
        queryClient.setQueryData(projectQueryKeys.projectShots(projectId), ctx.prev);
      }
    },
    onSuccess: (nextList) => {
      if (nextList.items.length > 0) {
        queryClient.setQueryData(projectQueryKeys.projectShots(projectId), nextList);
      }
    },
  });

  // Idempotent paid action helpers (prevent double click + persist inflight key across reload).
  const generateAll = useCallback(
    async (reuseKey?: string) => {
      const lockKey = "generate_all";
      if (inFlightKeysRef.current.has(lockKey)) return null;
      inFlightKeysRef.current.add(lockKey);
      setIsGeneratingAll(true);
      const idempotencyKey = reuseKey ?? generateClientId();
      const record: WorkspaceInflightRecord = {
        action: "generate_all",
        idempotencyKey,
        startedAt: new Date().toISOString(),
      };
      writeWorkspaceInflight(projectId, record);
      setPendingInflight(record);
      try {
        const result = await workspaceApi.generateAllProjectShots(projectId, {
          idempotencyKey,
        });
        clearWorkspaceInflight(projectId);
        setPendingInflight(null);
        await Promise.all([
          queryClient.invalidateQueries({ queryKey: projectQueryKeys.projectDetail(projectId) }),
          queryClient.invalidateQueries({ queryKey: projectQueryKeys.projectShots(projectId) }),
        ]);
        return result;
      } catch (err) {
        clearWorkspaceInflight(projectId);
        setPendingInflight(null);
        throw err;
      } finally {
        inFlightKeysRef.current.delete(lockKey);
        setIsGeneratingAll(false);
      }
    },
    [projectId, queryClient],
  );

  const generateShot = useCallback(
    async (shotId: string, reuseKey?: string) => {
      const lockKey = `gen:${shotId}`;
      if (inFlightKeysRef.current.has(lockKey)) return null;
      inFlightKeysRef.current.add(lockKey);
      setSubmittingShotIds((prev) => ({ ...prev, [shotId]: true }));
      const idempotencyKey = reuseKey ?? generateClientId();
      writeWorkspaceInflight(projectId, {
        action: "generate_shot",
        idempotencyKey,
        shotId,
        startedAt: new Date().toISOString(),
      });
      try {
        const result = await workspaceApi.generateProjectShot(projectId, shotId, {
          idempotencyKey,
        });
        clearWorkspaceInflight(projectId);
        queryClient.setQueryData<ShotListOutput>(
          projectQueryKeys.projectShots(projectId),
          (prev) => {
            if (!prev) return prev;
            const nextItems = prev.items.map((item) =>
              item.id === shotId
                ? { ...item, status: result.status, current_version: result.version }
                : item,
            );
            return { ...prev, items: nextItems };
          },
        );
        return result;
      } finally {
        inFlightKeysRef.current.delete(lockKey);
        setSubmittingShotIds((prev) => ({ ...prev, [shotId]: false }));
      }
    },
    [projectId, queryClient],
  );

  const regenerateShot = useCallback(
    async (shotId: string, reason?: string, reuseKey?: string) => {
      const lockKey = `regen:${shotId}`;
      if (inFlightKeysRef.current.has(lockKey)) return null;
      inFlightKeysRef.current.add(lockKey);
      setSubmittingShotIds((prev) => ({ ...prev, [shotId]: true }));
      const idempotencyKey = reuseKey ?? generateClientId();
      writeWorkspaceInflight(projectId, {
        action: "regenerate_shot",
        idempotencyKey,
        shotId,
        startedAt: new Date().toISOString(),
      });
      try {
        const result = await workspaceApi.regenerateProjectShot(
          projectId,
          shotId,
          reason ? { reason } : {},
          { idempotencyKey },
        );
        clearWorkspaceInflight(projectId);
        queryClient.setQueryData<ShotListOutput>(
          projectQueryKeys.projectShots(projectId),
          (prev) => {
            if (!prev) return prev;
            const nextItems = prev.items.map((item) =>
              item.id === shotId
                ? {
                    ...item,
                    status: result.status,
                    current_version: result.version,
                    latest_error_code: null,
                    latest_user_message: null,
                    invalidated_downstream: false,
                  }
                : item,
            );
            return { ...prev, items: nextItems };
          },
        );
        return result;
      } finally {
        inFlightKeysRef.current.delete(lockKey);
        setSubmittingShotIds((prev) => ({ ...prev, [shotId]: false }));
      }
    },
    [projectId, queryClient],
  );

  const cancelShot = useCallback(
    async (shotId: string) => {
      const updated = await workspaceApi.cancelProjectShot(projectId, shotId);
      queryClient.setQueryData<ShotListOutput>(
        projectQueryKeys.projectShots(projectId),
        (prev) => {
          if (!prev) return prev;
          return {
            ...prev,
            items: prev.items.map((item) => (item.id === updated.id ? updated : item)),
          };
        },
      );
      void queryClient.invalidateQueries({
        queryKey: projectQueryKeys.projectShots(projectId),
      });
      return updated;
    },
    [projectId, queryClient],
  );

  const decideGate = useCallback(
    async (gateKey: GateKey, decision: "approved" | "revise" | "rejected", rationale?: string) => {
      const updated = await workspaceApi.decideProjectGate(projectId, gateKey, {
        decision,
        rationale: rationale ?? null,
      });
      queryClient.setQueryData(projectQueryKeys.projectDetail(projectId), updated);
      return updated;
    },
    [projectId, queryClient],
  );

  const assembleVideo = useCallback(
    async (input: AssembleInput, reuseKey?: string) => {
      const lockKey = "assemble";
      if (inFlightKeysRef.current.has(lockKey)) return null;
      inFlightKeysRef.current.add(lockKey);
      const idempotencyKey = reuseKey ?? generateClientId();
      writeWorkspaceInflight(projectId, {
        action: "assemble",
        idempotencyKey,
        startedAt: new Date().toISOString(),
      });
      try {
        const result = await workspaceApi.assembleProjectVideo(projectId, input, {
          idempotencyKey,
        });
        clearWorkspaceInflight(projectId);
        await queryClient.invalidateQueries({
          queryKey: projectQueryKeys.projectDetail(projectId),
        });
        return result;
      } finally {
        inFlightKeysRef.current.delete(lockKey);
      }
    },
    [projectId, queryClient],
  );

  const cancelProject = useCallback(async () => {
    const result = await workspaceApi.cancelStudioProject(projectId);
    setCancelSummary({
      completedCount: result.completed_shot_ids.length,
      cancelledCount: result.cancelled_shot_ids.length,
      reconcilingCount: result.reconciling_shot_ids.length,
      creditsReleasedTotal: result.credits_released_total,
    });
    await Promise.all([
      queryClient.invalidateQueries({ queryKey: projectQueryKeys.projectDetail(projectId) }),
      queryClient.invalidateQueries({ queryKey: projectQueryKeys.projectShots(projectId) }),
    ]);
    return result;
  }, [projectId, queryClient]);

  const overrideBudget = useCallback(
    async (input: BudgetOverrideInput) => {
      const result = await workspaceApi.overrideProjectBudget(projectId, input, {
        idempotencyKey: generateClientId(),
      });
      await queryClient.invalidateQueries({ queryKey: projectQueryKeys.projectDetail(projectId) });
      return result;
    },
    [projectId, queryClient],
  );

  const dismissInflight = useCallback(() => {
    clearWorkspaceInflight(projectId);
    setPendingInflight(null);
  }, [projectId]);

  const refetchAll = useCallback(() => {
    void projectQuery.refetch();
    void shotsQuery.refetch();
  }, [projectQuery, shotsQuery]);

  return {
    project,
    shots,
    totalDurationSeconds,
    metadata: metadataQuery.data ?? null,
    review: reviewQuery.data ?? null,
    envelope: envelopeQuery.data ?? null,
    estimate: estimateQuery.data ?? null,
    streamStatus: stream.status,
    shotProgress,
    cancelSummary,
    pendingInflight,
    submittingShotIds,
    isGeneratingAll,
    isRunning,
    isTerminal,
    isLoading: projectQuery.isLoading || shotsQuery.isLoading,
    projectError: projectQuery.error,
    shotsError: shotsQuery.error,
    updateShotMutation,
    reorderShotsMutation,
    createShotMutation,
    deleteShotMutation,
    generateAll,
    generateShot,
    regenerateShot,
    cancelShot,
    decideGate,
    assembleVideo,
    cancelProject,
    overrideBudget,
    dismissInflight,
    refetchAll,
  };
}
