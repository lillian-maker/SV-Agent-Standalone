import { issueResourceTicket } from "../../../api/auth";
import { apiUrl, encodePathSegment, request, requestVoid } from "../../../api/http";
import { scriptsApi } from "../../../api/scripts";
import { studioApi } from "../../../api/studio";
import { videoProjectsApi } from "../../../api/videoProjects";
import type { RequestOptions } from "../../../api/types";
import type {
  AssembleDispatchOutput,
  AssembleInput,
  BatchShotDispatchOutput,
  BudgetOverrideInput,
  BudgetOverrideOutput,
  CreditBalanceOutput,
  CreditEstimateInput,
  CreditEstimateOutput,
  DeliveryEnvelopeOutput,
  GateDecisionInput,
  GateKey,
  ProjectCancelOutput,
  ShotCreateRequest,
  ShotDispatchOutput,
  ShotListOutput,
  ShotOutput,
  ShotRegenerateInput,
  ShotUpdateRequest,
  ShotVersionPage,
  StudioMetadataOutput,
  StudioProjectCreateInput,
  StudioProjectDetailOutput,
  StudioStoryboardGenerationDetailOutput,
  StudioStoryboardGenerationInput,
  StudioStoryboardGenerationOutput,
  VideoProjectReviewOutput,
} from "./types";

function withIdempotency(idempotencyKey?: string): Record<string, string> | undefined {
  return idempotencyKey ? { "Idempotency-Key": idempotencyKey } : undefined;
}

export const workspaceApi = {
  getStudioProject: (projectId: string, options?: RequestOptions) =>
    request<StudioProjectDetailOutput>(
      `/api/v1/studio/video-projects/${encodePathSegment(projectId)}`,
      { signal: options?.signal },
    ),

  createStudioProject: (input: StudioProjectCreateInput, options?: RequestOptions) =>
    videoProjectsApi.createStudioProject(input as unknown as Record<string, unknown>, options),

  createStoryboardGeneration: (
    input: StudioStoryboardGenerationInput,
    options?: RequestOptions,
  ): Promise<StudioStoryboardGenerationOutput> =>
    studioApi.createStoryboardGeneration(input, options),

  getStoryboardGeneration: (
    jobId: string,
    options?: RequestOptions,
  ): Promise<StudioStoryboardGenerationDetailOutput> =>
    studioApi.getStoryboardGeneration(jobId, options),

  approveStoryboard: (
    storyboardId: string,
    input: { decision: "approved" | "rejected"; reason?: string },
    idempotencyKey: string,
    options?: RequestOptions,
  ) => scriptsApi.createStoryboardApproval(storyboardId, input, idempotencyKey, options),

  listProjectShots: (projectId: string, options?: RequestOptions) =>
    request<ShotListOutput>(
      `/api/v1/video-projects/${encodePathSegment(projectId)}/shots`,
      { signal: options?.signal },
    ),

  createProjectShot: (projectId: string, input: ShotCreateRequest, options?: RequestOptions) =>
    request<ShotOutput>(
      `/api/v1/video-projects/${encodePathSegment(projectId)}/shots`,
      {
        method: "POST",
        headers: withIdempotency(options?.idempotencyKey),
        body: JSON.stringify(input),
        signal: options?.signal,
      },
    ),

  updateProjectShot: (
    projectId: string,
    shotId: string,
    input: ShotUpdateRequest,
    options?: RequestOptions,
  ) =>
    request<ShotOutput>(
      `/api/v1/video-projects/${encodePathSegment(projectId)}/shots/${encodePathSegment(shotId)}`,
      {
        method: "PATCH",
        body: JSON.stringify(input),
        signal: options?.signal,
      },
    ),

  deleteProjectShot: (projectId: string, shotId: string, options?: RequestOptions) =>
    request<ShotListOutput>(
      `/api/v1/video-projects/${encodePathSegment(projectId)}/shots/${encodePathSegment(shotId)}`,
      {
        method: "DELETE",
        signal: options?.signal,
      },
    ),

  reorderProjectShots: (projectId: string, shotIds: string[], options?: RequestOptions) =>
    request<ShotListOutput>(
      `/api/v1/video-projects/${encodePathSegment(projectId)}/shots/order`,
      {
        method: "PUT",
        body: JSON.stringify({ shot_ids: shotIds }),
        signal: options?.signal,
      },
    ),

  generateProjectShot: (projectId: string, shotId: string, options?: RequestOptions) =>
    request<ShotDispatchOutput>(
      `/api/v1/video-projects/${encodePathSegment(projectId)}/shots/${encodePathSegment(shotId)}/generate`,
      {
        method: "POST",
        headers: withIdempotency(options?.idempotencyKey),
        signal: options?.signal,
      },
    ),

  regenerateProjectShot: (
    projectId: string,
    shotId: string,
    input?: ShotRegenerateInput,
    options?: RequestOptions,
  ) =>
    request<ShotDispatchOutput>(
      `/api/v1/video-projects/${encodePathSegment(projectId)}/shots/${encodePathSegment(shotId)}/regenerate`,
      {
        method: "POST",
        headers: withIdempotency(options?.idempotencyKey),
        body: JSON.stringify(input ?? {}),
        signal: options?.signal,
      },
    ),

  cancelProjectShot: (projectId: string, shotId: string, options?: RequestOptions) =>
    request<ShotOutput>(
      `/api/v1/video-projects/${encodePathSegment(projectId)}/shots/${encodePathSegment(shotId)}/cancel`,
      {
        method: "POST",
        signal: options?.signal,
      },
    ),

  listShotVersions: (
    projectId: string,
    shotId: string,
    options?: RequestOptions,
  ) =>
    request<ShotVersionPage>(
      `/api/v1/video-projects/${encodePathSegment(projectId)}/shots/${encodePathSegment(shotId)}/versions`,
      { signal: options?.signal },
    ),

  generateAllProjectShots: (projectId: string, options?: RequestOptions) =>
    request<BatchShotDispatchOutput>(
      `/api/v1/video-projects/${encodePathSegment(projectId)}/shots/generate-all`,
      {
        method: "POST",
        headers: withIdempotency(options?.idempotencyKey),
        signal: options?.signal,
      },
    ),

  decideProjectGate: (
    projectId: string,
    gateKey: GateKey,
    input: GateDecisionInput,
    options?: RequestOptions,
  ) =>
    request<StudioProjectDetailOutput>(
      `/api/v1/video-projects/${encodePathSegment(projectId)}/gates/${encodePathSegment(gateKey)}`,
      {
        method: "POST",
        body: JSON.stringify(input),
        signal: options?.signal,
      },
    ),

  assembleProjectVideo: (
    projectId: string,
    input: AssembleInput,
    options?: RequestOptions,
  ) =>
    request<AssembleDispatchOutput>(
      `/api/v1/video-projects/${encodePathSegment(projectId)}/assemble`,
      {
        method: "POST",
        headers: withIdempotency(options?.idempotencyKey),
        body: JSON.stringify(input),
        signal: options?.signal,
      },
    ),

  cancelStudioProject: (projectId: string, options?: RequestOptions) =>
    request<ProjectCancelOutput>(
      `/api/v1/video-projects/${encodePathSegment(projectId)}/cancel`,
      {
        method: "POST",
        signal: options?.signal,
      },
    ),

  overrideProjectBudget: (
    projectId: string,
    input: BudgetOverrideInput,
    options?: RequestOptions,
  ) =>
    request<BudgetOverrideOutput>(
      `/api/v1/video-projects/${encodePathSegment(projectId)}/budget-override`,
      {
        method: "POST",
        headers: withIdempotency(options?.idempotencyKey),
        body: JSON.stringify(input),
        signal: options?.signal,
      },
    ),

  getProjectReview: (projectId: string, options?: RequestOptions) =>
    request<VideoProjectReviewOutput>(
      `/api/v1/video-projects/${encodePathSegment(projectId)}/review`,
      { signal: options?.signal },
    ),

  getProjectDeliveryEnvelope: (projectId: string, options?: RequestOptions) =>
    request<DeliveryEnvelopeOutput>(
      `/api/v1/video-projects/${encodePathSegment(projectId)}/delivery-envelope`,
      { signal: options?.signal },
    ),

  getStudioMetadata: (options?: RequestOptions): Promise<StudioMetadataOutput> =>
    studioApi.getMetadata(options),

  getCreditsBalance: (options?: RequestOptions): Promise<CreditBalanceOutput> =>
    studioApi.getCreditsBalance(options),

  estimateCredits: (
    input: CreditEstimateInput,
    options?: RequestOptions,
  ): Promise<CreditEstimateOutput> => studioApi.estimateCredits(input, options),

  authorizeResourcePath: async (
    resourcePath: string,
    options?: RequestOptions,
  ): Promise<{ url: string; expiresInSeconds: number }> => {
    const cleanPath = resourcePath.split("?")[0] ?? resourcePath;
    const ticket = await issueResourceTicket(cleanPath, options);
    return {
      url: apiUrl(resourcePath),
      expiresInSeconds: ticket.expires_in_seconds,
    };
  },

  deleteShotVoid: (projectId: string, shotId: string, options?: RequestOptions) =>
    requestVoid(
      `/api/v1/video-projects/${encodePathSegment(projectId)}/shots/${encodePathSegment(shotId)}`,
      { method: "DELETE", signal: options?.signal },
    ),
};
