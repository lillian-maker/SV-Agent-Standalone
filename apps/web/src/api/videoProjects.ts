import { encodePathSegment, request, requestVoid } from "./http";
import type {
  MotionReferencePreset,
  MotionReferencePresetInput,
  MotionReferenceUpload,
  ReconcileStepInput,
  ReconciliationRecord,
  ReconciliationState,
  RequestOptions,
  VideoGateDecision,
  VideoProject,
  VideoProjectAsset,
  VideoProjectBriefUpdateInput,
  VideoProjectBudget,
  VideoProjectDuplicateInput,
  VideoProjectInput,
  VideoProjectLedger,
  VideoProjectReceipt,
  VideoProjectReview,
  VideoProjectReviewInput,
  VideoScene,
} from "./types";

export const videoProjectsApi = {
  listVideoScenes: (options?: RequestOptions) =>
    request<VideoScene[]>("/api/v1/video-scenes", { signal: options?.signal }),
  listMotionReferencePresets: (options?: RequestOptions) =>
    request<MotionReferencePreset[]>(
      "/api/v1/video-projects/motion-references/presets",
      { signal: options?.signal },
    ),
  createMotionReferencePreset: (
    input: MotionReferencePresetInput,
    options?: RequestOptions,
  ) =>
    request<MotionReferencePreset>(
      "/api/v1/video-projects/motion-references/presets",
      {
        method: "POST",
        body: JSON.stringify(input),
        signal: options?.signal,
      },
    ),
  deleteMotionReferencePreset: (presetKey: string, options?: RequestOptions) =>
    requestVoid(
      `/api/v1/video-projects/motion-references/presets/${encodePathSegment(presetKey)}`,
      { method: "DELETE", signal: options?.signal },
    ),
  uploadMotionReference: (file: File, options?: RequestOptions) => {
    const form = new FormData();
    form.append("file", file);
    return request<MotionReferenceUpload>(
      "/api/v1/video-projects/motion-references",
      { method: "POST", body: form, signal: options?.signal },
    );
  },
  listVideoProjects: (options?: RequestOptions) =>
    request<VideoProject[]>("/api/v1/video-projects", {
      signal: options?.signal,
    }),
  uploadVideoProjectAsset: (
    id: string,
    kind: string,
    file: File,
    options?: RequestOptions,
  ) => {
    const form = new FormData();
    form.append("kind", kind);
    form.append("file", file);
    return request<VideoProjectAsset>(
      `/api/v1/video-projects/${encodePathSegment(id)}/assets`,
      { method: "POST", body: form, signal: options?.signal },
    );
  },
  createVideoProject: (input: VideoProjectInput, options?: RequestOptions) =>
    request<VideoProject>("/api/v1/video-projects", {
      method: "POST",
      body: JSON.stringify(input),
      signal: options?.signal,
    }),
  getVideoProject: (id: string, options?: RequestOptions) =>
    request<VideoProject>(`/api/v1/video-projects/${encodePathSegment(id)}`, {
      signal: options?.signal,
    }),
  getVideoProjectReceipts: (id: string, options?: RequestOptions) =>
    request<VideoProjectReceipt[]>(
      `/api/v1/video-projects/${encodePathSegment(id)}/receipts`,
      { signal: options?.signal },
    ),
  getVideoProjectBudget: (id: string, options?: RequestOptions) =>
    request<VideoProjectBudget>(
      `/api/v1/video-projects/${encodePathSegment(id)}/budget`,
      { signal: options?.signal },
    ),
  getVideoProjectLedger: (id: string, options?: RequestOptions) =>
    request<VideoProjectLedger>(
      `/api/v1/video-projects/${encodePathSegment(id)}/ledger`,
      { signal: options?.signal },
    ),
  getVideoProjectReconciliations: (id: string, options?: RequestOptions) =>
    request<ReconciliationState>(
      `/api/v1/video-projects/${encodePathSegment(id)}/reconciliations`,
      { signal: options?.signal },
    ),
  reconcileVideoProjectStep: (
    id: string,
    input: ReconcileStepInput,
    idempotencyKey?: string,
    options?: RequestOptions,
  ) =>
    request<ReconciliationRecord>(
      `/api/v1/video-projects/${encodePathSegment(id)}/reconciliations`,
      {
        method: "POST",
        headers: idempotencyKey
          ? { "Idempotency-Key": idempotencyKey }
          : undefined,
        body: JSON.stringify(input),
        signal: options?.signal,
      },
    ),
  getVideoProjectReview: (id: string, options?: RequestOptions) =>
    request<VideoProjectReview>(
      `/api/v1/video-projects/${encodePathSegment(id)}/review`,
      { signal: options?.signal },
    ),
  recordVideoProjectReview: (
    id: string,
    input: VideoProjectReviewInput,
    options?: RequestOptions,
  ) =>
    request<VideoProjectReview>(
      `/api/v1/video-projects/${encodePathSegment(id)}/review`,
      {
        method: "POST",
        body: JSON.stringify(input),
        signal: options?.signal,
      },
    ),
  runVideoProjectStep: (id: string, options?: RequestOptions) =>
    request<VideoProject>(
      `/api/v1/video-projects/${encodePathSegment(id)}/run-next`,
      { method: "POST", signal: options?.signal },
    ),
  skipVideoProjectStep: (
    id: string,
    reason: string,
    options?: RequestOptions,
  ) =>
    request<VideoProject>(
      `/api/v1/video-projects/${encodePathSegment(id)}/skip`,
      {
        method: "POST",
        body: JSON.stringify({ reason }),
        signal: options?.signal,
      },
    ),
  retryVideoProjectFailed: (id: string, options?: RequestOptions) =>
    request<VideoProject>(
      `/api/v1/video-projects/${encodePathSegment(id)}/retry-failed`,
      { method: "POST", signal: options?.signal },
    ),
  decideVideoProjectGate: (
    id: string,
    input: { decision: VideoGateDecision; rationale?: string },
    options?: RequestOptions,
  ) =>
    request<VideoProject>(
      `/api/v1/video-projects/${encodePathSegment(id)}/approve`,
      {
        method: "POST",
        body: JSON.stringify(input),
        signal: options?.signal,
      },
    ),
  duplicateVideoProject: (
    id: string,
    input?: VideoProjectDuplicateInput,
    options?: RequestOptions,
  ) =>
    request<VideoProject>(
      `/api/v1/video-projects/${encodePathSegment(id)}/duplicate`,
      {
        method: "POST",
        ...(input ? { body: JSON.stringify(input) } : {}),
        signal: options?.signal,
      },
    ),
  updateVideoProjectBrief: (
    id: string,
    input: VideoProjectBriefUpdateInput,
    options?: RequestOptions,
  ) =>
    request<VideoProject>(
      `/api/v1/video-projects/${encodePathSegment(id)}/brief`,
      {
        method: "PATCH",
        body: JSON.stringify(input),
        signal: options?.signal,
      },
    ),
};
