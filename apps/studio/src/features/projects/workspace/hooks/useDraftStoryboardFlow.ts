import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useCallback, useEffect, useState } from "react";
import { useNavigate } from "react-router-dom";

import { ApiProblem } from "../../../../api/http";
import { useI18n } from "../../../../i18n/useI18n";
import { generateClientId } from "../../../operationRecovery";
import {
  pollingIntervalWithBackoff,
  useDocumentHidden,
  useRefetchOnVisible,
} from "../../../polling/useVisibilityPolling";
import { workspaceApi } from "../../shared/api";
import { projectQueryKeys } from "../../shared/queryKeys";
import type {
  StudioProjectDetailOutput,
  StudioStoryboardGenerationDetailOutput,
} from "../../shared/types";
import type { WorkspaceMessages } from "../workspaceMessages";

const TERMINAL_JOB_STATES = new Set(["succeeded", "failed", "validation_failed"]);

export function mapDraftStoryboardErrorCode(
  code: string | null | undefined,
  m: WorkspaceMessages,
): string {
  switch (code) {
    case "COST_CAP_EXCEEDED":
      return m.sbErrCostCapExceeded;
    case "FACTS_NOT_READY":
      return m.sbErrFactsNotReady;
    case "QUOTA_DAILY_CREDITS_EXCEEDED":
      return m.sbErrQuotaDaily;
    case "QUOTA_MONTHLY_CREDITS_EXCEEDED":
      return m.sbErrQuotaMonthly;
    case "QUOTA_SINGLE_RUN_CREDITS_EXCEEDED":
      return m.sbErrQuotaSingle;
    case "STUDIO_RATE_LIMITED":
      return m.sbErrRateLimited;
    case "STORYBOARD_APPROVAL_STALE":
    case "STORYBOARD_STALE":
      return m.sbErrApprovalStale;
    case "STORYBOARD_NOT_APPROVED":
      return m.sbErrStoryboardNotApproved;
    case "DRAFT_PROJECT_ALREADY_PROMOTED":
      return m.sbErrAlreadyPromoted;
    case "PROJECT_CANCELLED":
    case "PROJECT_ARCHIVED":
      return m.sbErrProjectInactive;
    default:
      return m.sbErrGeneric;
  }
}

function normalizeDuration(value: number | undefined): 15 | 30 {
  return value === 30 ? 30 : 15;
}

function normalizeAspectRatio(value: string | undefined): "9:16" | "16:9" | "1:1" {
  if (value === "16:9" || value === "1:1") return value;
  return "9:16";
}

export interface UseDraftStoryboardFlowOptions {
  project: StudioProjectDetailOutput | undefined;
  shotsCount: number;
}

export function useDraftStoryboardFlow({
  project,
  shotsCount,
}: UseDraftStoryboardFlowOptions) {
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const { locale } = useI18n();
  const hidden = useDocumentHidden();

  const [localJobId, setLocalJobId] = useState<string | null>(null);
  const [flowErrorCode, setFlowErrorCode] = useState<string | null>(null);

  const promotedId = project?.promoted_to_project_id ?? null;
  useEffect(() => {
    if (promotedId) {
      navigate(`/projects/${promotedId}`, { replace: true });
    }
  }, [promotedId, navigate]);

  const activeJobId = localJobId ?? project?.latest_storyboard_job_id ?? null;
  const isDraftWithoutShots = Boolean(project && shotsCount === 0 && !project.storyboard_id);

  const jobQuery = useQuery<StudioStoryboardGenerationDetailOutput>({
    queryKey: ["studio", "storyboard-generation", activeJobId ?? "none"],
    queryFn: ({ signal }) => workspaceApi.getStoryboardGeneration(activeJobId!, { signal }),
    enabled: Boolean(isDraftWithoutShots && activeJobId),
    refetchInterval: (query) => {
      const state = query.state.data?.state;
      const active =
        Boolean(isDraftWithoutShots && activeJobId) &&
        (!state || !TERMINAL_JOB_STATES.has(state));
      return pollingIntervalWithBackoff({
        active,
        hidden,
        baseMs: 2000,
        failureCount: query.state.fetchFailureCount,
      });
    },
    staleTime: 0,
  });

  const jobState = jobQuery.data?.state;
  const isPollingActive =
    Boolean(isDraftWithoutShots && activeJobId) &&
    (!jobState || !TERMINAL_JOB_STATES.has(jobState));

  useRefetchOnVisible(hidden, isPollingActive, () => {
    void jobQuery.refetch();
  });

  const startMutation = useMutation({
    mutationFn: (overrideProductId?: string) => {
      const targetProductId = overrideProductId ?? project?.product_id;
      if (!project || !targetProductId) {
        return Promise.reject(new Error("Missing product or project context"));
      }
      return workspaceApi.createStoryboardGeneration(
        {
          product_id: targetProductId,
          project_id: project.id,
          target_duration_seconds: normalizeDuration(project.target_duration_seconds),
          aspect_ratio: normalizeAspectRatio(project.aspect_ratio),
          language: locale === "en-US" ? "en" : "zh-CN",
        },
        {
          idempotencyKey: `sb-gen-${project.id}-${generateClientId()}`,
        },
      );
    },
    onMutate: () => {
      setFlowErrorCode(null);
    },
    onSuccess: (res) => {
      setLocalJobId(res.job_id);
      if (project) {
        void queryClient.invalidateQueries({
          queryKey: projectQueryKeys.projectDetail(project.id),
        });
      }
    },
    onError: (err) => {
      if (err instanceof ApiProblem) {
        if (
          err.problem.code === "DRAFT_PROJECT_ALREADY_PROMOTED" &&
          err.problem.promoted_to_project_id
        ) {
          navigate(`/projects/${err.problem.promoted_to_project_id}`, { replace: true });
          return;
        }
        setFlowErrorCode(err.problem.code);
        return;
      }
      setFlowErrorCode("UNKNOWN_ERROR");
    },
  });

  const promoteMutation = useMutation({
    mutationFn: async (storyboardId: string) => {
      if (!project) {
        throw new Error("Missing draft project context");
      }
      await workspaceApi.approveStoryboard(
        storyboardId,
        { decision: "approved" },
        `sb-approve-${storyboardId}-${generateClientId()}`,
      );
      return workspaceApi.createStudioProject(
        {
          title: project.title,
          storyboard_id: storyboardId,
          source_draft_project_id: project.id,
          target_duration_seconds: normalizeDuration(project.target_duration_seconds),
          aspect_ratio: normalizeAspectRatio(project.aspect_ratio),
        },
        {
          idempotencyKey: `sb-promote-${project.id}-${generateClientId()}`,
        },
      );
    },
    onMutate: () => {
      setFlowErrorCode(null);
    },
    onSuccess: (created) => {
      void queryClient.invalidateQueries({ queryKey: ["studio", "projects"] });
      navigate(`/projects/${created.id}`, { replace: true });
    },
    onError: (err) => {
      if (err instanceof ApiProblem) {
        if (
          err.problem.code === "DRAFT_PROJECT_ALREADY_PROMOTED" &&
          err.problem.promoted_to_project_id
        ) {
          navigate(`/projects/${err.problem.promoted_to_project_id}`, { replace: true });
          return;
        }
        if (
          err.problem.code === "STORYBOARD_APPROVAL_STALE" ||
          err.problem.code === "STORYBOARD_STALE"
        ) {
          void jobQuery.refetch();
        }
        setFlowErrorCode(err.problem.code);
        return;
      }
      setFlowErrorCode("UNKNOWN_ERROR");
    },
  });

  const startGeneration = useCallback(
    (productId?: string) => {
      if (startMutation.isPending) return;
      startMutation.mutate(productId);
    },
    [startMutation],
  );

  const regenerateStoryboard = useCallback(() => {
    if (startMutation.isPending) return;
    startMutation.mutate(jobQuery.data?.product_id ?? project?.product_id ?? undefined);
  }, [startMutation, jobQuery.data?.product_id, project?.product_id]);

  const approveAndPromote = useCallback(
    (storyboardId: string) => {
      if (promoteMutation.isPending) return;
      promoteMutation.mutate(storyboardId);
    },
    [promoteMutation],
  );

  const clearFlowError = useCallback(() => setFlowErrorCode(null), []);

  return {
    isDraftWithoutShots,
    activeJobId,
    jobDetail: jobQuery.data ?? null,
    isLoadingJob: jobQuery.isLoading,
    isPolling: isPollingActive,
    isStarting: startMutation.isPending,
    isPromoting: promoteMutation.isPending,
    flowErrorCode,
    clearFlowError,
    startGeneration,
    regenerateStoryboard,
    approveAndPromote,
  };
}
