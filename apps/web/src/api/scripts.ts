import { encodePathSegment, request } from "./http";
import type {
  CreativeComparisonProjection,
  CreativePattern,
  Job,
  JobEvent,
  RequestOptions,
  ScriptResource,
  ScriptVersion,
  StoryboardApproval,
  StoryboardApprovalEvent,
  StoryboardPreflight,
  StoryboardPreview,
  StoryboardVersion,
  VersionDiff,
} from "./types";

export const scriptsApi = {
  getJob: (id: string, options?: RequestOptions) =>
    request<Job>(`/api/v1/jobs/${encodePathSegment(id)}`, {
      signal: options?.signal,
    }),
  getJobEvents: (id: string, options?: RequestOptions) =>
    request<JobEvent[]>(`/api/v1/jobs/${encodePathSegment(id)}/events`, {
      signal: options?.signal,
    }),
  getPatterns: (options?: RequestOptions) =>
    request<CreativePattern[]>("/api/v1/creative-patterns", {
      signal: options?.signal,
    }),
  getStoryboardPreflight: (
    scriptId: string,
    versionId: string,
    options?: RequestOptions,
  ) =>
    request<StoryboardPreflight>(
      `/api/v1/scripts/${encodePathSegment(scriptId)}/versions/${encodePathSegment(versionId)}/storyboard-preflight`,
      { signal: options?.signal },
    ),
  createStoryboard: (
    scriptId: string,
    versionId: string,
    idempotencyKey: string,
    options?: RequestOptions,
  ) =>
    request<StoryboardVersion>(
      `/api/v1/scripts/${encodePathSegment(scriptId)}/versions/${encodePathSegment(versionId)}/storyboards`,
      {
        method: "POST",
        headers: { "Idempotency-Key": idempotencyKey },
        signal: options?.signal,
      },
    ),
  getStoryboard: (storyboardId: string, options?: RequestOptions) =>
    request<StoryboardVersion>(
      `/api/v1/storyboards/${encodePathSegment(storyboardId)}`,
      { signal: options?.signal },
    ),
  getStoryboardPreview: (storyboardId: string, options?: RequestOptions) =>
    request<StoryboardPreview>(
      `/api/v1/storyboards/${encodePathSegment(storyboardId)}/preview`,
      { signal: options?.signal },
    ),
  getStoryboardApproval: (storyboardId: string, options?: RequestOptions) =>
    request<StoryboardApproval>(
      `/api/v1/storyboards/${encodePathSegment(storyboardId)}/approval`,
      { signal: options?.signal },
    ),
  createStoryboardApproval: (
    storyboardId: string,
    input: { decision: "approved" | "rejected"; reason?: string },
    idempotencyKey: string,
    options?: RequestOptions,
  ) =>
    request<StoryboardApprovalEvent>(
      `/api/v1/storyboards/${encodePathSegment(storyboardId)}/approval-events`,
      {
        method: "POST",
        headers: { "Idempotency-Key": idempotencyKey },
        body: JSON.stringify(input),
        signal: options?.signal,
      },
    ),
  getScript: (id: string, options?: RequestOptions) =>
    request<ScriptResource>(`/api/v1/scripts/${encodePathSegment(id)}`, {
      signal: options?.signal,
    }),
  deriveVersion: (
    scriptId: string,
    versionId: string,
    input: { fact_bindings: Array<{ shot_index: number; fact_id: string }> },
    idempotencyKey: string,
    options?: RequestOptions,
  ) =>
    request<ScriptVersion>(
      `/api/v1/scripts/${encodePathSegment(scriptId)}/versions/${encodePathSegment(versionId)}/derive`,
      {
        method: "POST",
        headers: { "Idempotency-Key": idempotencyKey },
        body: JSON.stringify(input),
        signal: options?.signal,
      },
    ),
  compareVersions: (
    id: string,
    left: string,
    right: string,
    options?: RequestOptions,
  ) =>
    request<VersionDiff>(
      `/api/v1/scripts/${encodePathSegment(id)}/compare?left=${encodeURIComponent(left)}&right=${encodeURIComponent(right)}`,
      { signal: options?.signal },
    ),
  getCreativeComparison: (
    id: string,
    control: string,
    variant: string,
    options?: RequestOptions,
  ) =>
    request<CreativeComparisonProjection>(
      `/api/v1/scripts/${encodePathSegment(id)}/creative-comparison?control=${encodeURIComponent(control)}&variant=${encodeURIComponent(variant)}`,
      { signal: options?.signal },
    ),
};
