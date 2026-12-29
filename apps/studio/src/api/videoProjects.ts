import { encodePathSegment, request, requestVoid } from "./http";
import type {
  MotionReferencePresetInput,
  MotionReferencePresetOutput,
  MotionReferenceUploadOutput,
  RequestOptions,
  ShotOutput,
  StudioProjectDetailOutput,
  StudioProjectListOutput,
  VideoGateDecision,
  VideoProjectAssetOutput,
  VideoProjectBriefUpdateInput,
  VideoProjectBudgetOutput,
  VideoProjectDuplicateInput,
  VideoProjectInput,
  VideoProjectLedgerOutput,
  VideoProjectOutput,
  VideoProjectReceiptOutput,
  VideoProjectReviewInput,
  VideoProjectReviewOutput,
  VideoSceneOutput,
} from "./types";

export const videoProjectsApi = {
  listStudioProjects: (params?: { cursor?: string; limit?: number }, options?: RequestOptions) => {
    const query = new URLSearchParams();
    if (params?.cursor) query.set("cursor", params.cursor);
    if (params?.limit != null) query.set("limit", String(params.limit));
    const suffix = query.toString();
    return request<StudioProjectListOutput>(
      `/api/v1/studio/video-projects${suffix ? `?${suffix}` : ""}`,
      { signal: options?.signal },
    );
  },
  getStudioProject: (id: string, options?: RequestOptions) =>
    request<StudioProjectDetailOutput>(`/api/v1/studio/video-projects/${encodePathSegment(id)}`, {
      signal: options?.signal,
    }),
  createStudioProject: (input: Record<string, unknown>, options?: RequestOptions) =>
    request<StudioProjectDetailOutput>("/api/v1/studio/video-projects", {
      method: "POST",
      headers: options?.idempotencyKey ? { "Idempotency-Key": options.idempotencyKey } : undefined,
      body: JSON.stringify(input),
      signal: options?.signal,
    }),
  cancelStudioProject: (id: string, options?: RequestOptions) =>
    request<Record<string, unknown>>(`/api/v1/video-projects/${encodePathSegment(id)}/cancel`, {
      method: "POST",
      signal: options?.signal,
    }),
  archiveStudioProject: (id: string, options?: RequestOptions) =>
    request<StudioProjectDetailOutput>(`/api/v1/video-projects/${encodePathSegment(id)}/archive`, {
      method: "POST",
      signal: options?.signal,
    }),
  unarchiveStudioProject: (id: string, options?: RequestOptions) =>
    request<StudioProjectDetailOutput>(
      `/api/v1/video-projects/${encodePathSegment(id)}/unarchive`,
      { method: "POST", signal: options?.signal },
    ),
  listShots: (projectId: string, options?: RequestOptions) =>
    request<{ project_id: string; total_duration_seconds: number; items: ShotOutput[] }>(
      `/api/v1/video-projects/${encodePathSegment(projectId)}/shots`,
      { signal: options?.signal },
    ),
  listVideoScenes: (options?: RequestOptions) =>
    request<VideoSceneOutput[]>("/api/v1/video-scenes", { signal: options?.signal }),
  listMotionReferencePresets: (options?: RequestOptions) =>
    request<MotionReferencePresetOutput[]>("/api/v1/video-projects/motion-references/presets", {
      signal: options?.signal,
    }),
  createMotionReferencePreset: (input: MotionReferencePresetInput, options?: RequestOptions) =>
    request<MotionReferencePresetOutput>("/api/v1/video-projects/motion-references/presets", {
      method: "POST",
      body: JSON.stringify(input),
      signal: options?.signal,
    }),
  deleteMotionReferencePreset: (presetKey: string, options?: RequestOptions) =>
    requestVoid(
      `/api/v1/video-projects/motion-references/presets/${encodePathSegment(presetKey)}`,
      { method: "DELETE", signal: options?.signal },
    ),
  uploadMotionReference: (file: File, options?: RequestOptions) => {
    const form = new FormData();
    form.append("file", file);
    return request<MotionReferenceUploadOutput>("/api/v1/video-projects/motion-references", {
      method: "POST",
      body: form,
      signal: options?.signal,
    });
  },
  listVideoProjects: (options?: RequestOptions) =>
    request<VideoProjectOutput[]>("/api/v1/video-projects", { signal: options?.signal }),
  uploadVideoProjectAsset: (id: string, kind: string, file: File, options?: RequestOptions) => {
    const form = new FormData();
    form.append("kind", kind);
    form.append("file", file);
    return request<VideoProjectAssetOutput>(
      `/api/v1/video-projects/${encodePathSegment(id)}/assets`,
      { method: "POST", body: form, signal: options?.signal },
    );
  },
  createVideoProject: (input: VideoProjectInput, options?: RequestOptions) =>
    request<VideoProjectOutput>("/api/v1/video-projects", {
      method: "POST",
      body: JSON.stringify(input),
      signal: options?.signal,
    }),
  getVideoProject: (id: string, options?: RequestOptions) =>
    request<VideoProjectOutput>(`/api/v1/video-projects/${encodePathSegment(id)}`, {
      signal: options?.signal,
    }),
  getVideoProjectReceipts: (id: string, options?: RequestOptions) =>
    request<VideoProjectReceiptOutput[]>(
      `/api/v1/video-projects/${encodePathSegment(id)}/receipts`,
      { signal: options?.signal },
    ),
  getVideoProjectBudget: (id: string, options?: RequestOptions) =>
    request<VideoProjectBudgetOutput>(`/api/v1/video-projects/${encodePathSegment(id)}/budget`, {
      signal: options?.signal,
    }),
  getVideoProjectLedger: (id: string, options?: RequestOptions) =>
    request<VideoProjectLedgerOutput>(`/api/v1/video-projects/${encodePathSegment(id)}/ledger`, {
      signal: options?.signal,
    }),
  getVideoProjectReview: (id: string, options?: RequestOptions) =>
    request<VideoProjectReviewOutput>(`/api/v1/video-projects/${encodePathSegment(id)}/review`, {
      signal: options?.signal,
    }),
  recordVideoProjectReview: (id: string, input: VideoProjectReviewInput, options?: RequestOptions) =>
    request<VideoProjectReviewOutput>(`/api/v1/video-projects/${encodePathSegment(id)}/review`, {
      method: "POST",
      body: JSON.stringify(input),
      signal: options?.signal,
    }),
  runVideoProjectStep: (id: string, options?: RequestOptions) =>
    request<VideoProjectOutput>(`/api/v1/video-projects/${encodePathSegment(id)}/run-next`, {
      method: "POST",
      signal: options?.signal,
    }),
  decideVideoProjectGate: (
    id: string,
    input: { decision: VideoGateDecision; rationale?: string },
    options?: RequestOptions,
  ) =>
    request<VideoProjectOutput>(`/api/v1/video-projects/${encodePathSegment(id)}/approve`, {
      method: "POST",
      body: JSON.stringify(input),
      signal: options?.signal,
    }),
  duplicateVideoProject: (id: string, input?: VideoProjectDuplicateInput, options?: RequestOptions) =>
    request<VideoProjectOutput>(`/api/v1/video-projects/${encodePathSegment(id)}/duplicate`, {
      method: "POST",
      ...(input ? { body: JSON.stringify(input) } : {}),
      signal: options?.signal,
    }),
  updateVideoProjectBrief: (id: string, input: VideoProjectBriefUpdateInput, options?: RequestOptions) =>
    request<VideoProjectOutput>(`/api/v1/video-projects/${encodePathSegment(id)}/brief`, {
      method: "PATCH",
      body: JSON.stringify(input),
      signal: options?.signal,
    }),
};
