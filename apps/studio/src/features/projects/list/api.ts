import { request } from "../../../api/http";
import type { RequestOptions, StudioProjectListOutput } from "../../../api/types";
import { videoProjectsApi } from "../../../api/videoProjects";

export interface ListProjectsParams {
  cursor?: string;
  limit?: number;
  status?: string;
  include_archived?: boolean;
  q?: string;
}

export function listStudioProjectsFiltered(
  params: ListProjectsParams,
  options?: RequestOptions,
): Promise<StudioProjectListOutput> {
  const query = new URLSearchParams();
  if (params.cursor) query.set("cursor", params.cursor);
  if (params.limit != null) query.set("limit", String(params.limit));
  if (params.status) query.set("status", params.status);
  if (params.include_archived) query.set("include_archived", "true");
  if (params.q && params.q.trim()) query.set("q", params.q.trim());
  const suffix = query.toString();
  return request<StudioProjectListOutput>(
    `/api/v1/studio/video-projects${suffix ? `?${suffix}` : ""}`,
    { signal: options?.signal },
  );
}

export const archiveStudioProject = (projectId: string, options?: RequestOptions) =>
  videoProjectsApi.archiveStudioProject(projectId, options);

export const unarchiveStudioProject = (projectId: string, options?: RequestOptions) =>
  videoProjectsApi.unarchiveStudioProject(projectId, options);
