import { issueResourceTicket } from "./auth";
import { apiUrl, encodePathSegment } from "./http";
import type { RequestOptions } from "./types";

export type MediaResource =
  | { kind: "video_project_artifact"; projectId: string }
  | { kind: "video_project_review_bundle"; projectId: string }
  | { kind: "video_project_review_sagepack"; projectId: string }
  | { kind: "video_project_asset"; projectId: string; assetId: string }
  | { kind: "motion_reference"; filename: string }
  | {
      kind: "script_export";
      scriptId: string;
      versionId: string;
      format?: "json" | "markdown";
    }
  | { kind: "video_generation_artifact"; generationId: string };

/**
 * Build the canonical `/api/v1/...` ticket-eligible resource path with every
 * dynamic path segment strictly encoded via `encodePathSegment`.
 */
export function buildMediaPath(resource: MediaResource): string {
  switch (resource.kind) {
    case "video_project_artifact":
      return `/api/v1/video-projects/${encodePathSegment(resource.projectId)}/artifact`;
    case "video_project_review_bundle":
      return `/api/v1/video-projects/${encodePathSegment(resource.projectId)}/review/bundle`;
    case "video_project_review_sagepack":
      return `/api/v1/video-projects/${encodePathSegment(resource.projectId)}/review/sagepack`;
    case "video_project_asset":
      return `/api/v1/video-projects/${encodePathSegment(resource.projectId)}/assets/${encodePathSegment(resource.assetId)}/file`;
    case "motion_reference":
      return `/api/v1/video-projects/motion-references/${encodePathSegment(resource.filename)}`;
    case "script_export":
      return `/api/v1/scripts/${encodePathSegment(resource.scriptId)}/versions/${encodePathSegment(resource.versionId)}/export`;
    case "video_generation_artifact":
      return `/api/v1/video-generations/${encodePathSegment(resource.generationId)}/artifact`;
  }
}

export function getMediaDirectUrl(resource: MediaResource, base?: string): string {
  const path = buildMediaPath(resource);
  const direct = apiUrl(path, base);
  if (resource.kind === "script_export" && resource.format) {
    return `${direct}?format=${encodeURIComponent(resource.format)}`;
  }
  return direct;
}

export async function getAuthorizedMediaUrl(
  resource: MediaResource,
  options?: RequestOptions,
): Promise<string> {
  const canonicalPath = buildMediaPath(resource);
  await issueResourceTicket(canonicalPath, options);
  return getMediaDirectUrl(resource);
}
