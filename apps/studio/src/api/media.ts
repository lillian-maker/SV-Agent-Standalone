import { issueResourceTicket } from "./auth";
import { apiUrl, encodePathSegment } from "./http";
import type { RequestOptions } from "./types";

export type MediaResource =
  | { kind: "video_project_artifact"; projectId: string; disposition?: "inline" | "attachment" }
  | { kind: "video_project_delivery_bundle"; projectId: string }
  | { kind: "video_project_review_bundle"; projectId: string }
  | { kind: "video_project_review_sagepack"; projectId: string }
  | { kind: "video_project_asset"; projectId: string; assetId: string }
  | { kind: "motion_reference"; filename: string }
  | { kind: "upload_file"; uploadId: string }
  | {
      kind: "script_export";
      scriptId: string;
      versionId: string;
      format?: "json" | "markdown";
    }
  | { kind: "video_generation_artifact"; generationId: string }
  | {
      kind: "media_asset_file";
      assetId: string;
      disposition?: "inline" | "attachment";
      rendition?: "original" | "preview_contact_sheet" | "subtitle_sidecar" | "proxy_thumbnail";
    };

export function buildMediaPath(resource: MediaResource): string {
  switch (resource.kind) {
    case "video_project_artifact":
      return `/api/v1/video-projects/${encodePathSegment(resource.projectId)}/artifact`;
    case "video_project_delivery_bundle":
      return `/api/v1/video-projects/${encodePathSegment(resource.projectId)}/delivery-bundle`;
    case "video_project_review_bundle":
      return `/api/v1/video-projects/${encodePathSegment(resource.projectId)}/review/bundle`;
    case "video_project_review_sagepack":
      return `/api/v1/video-projects/${encodePathSegment(resource.projectId)}/review/sagepack`;
    case "video_project_asset":
      return `/api/v1/video-projects/${encodePathSegment(resource.projectId)}/assets/${encodePathSegment(resource.assetId)}/file`;
    case "motion_reference":
      return `/api/v1/video-projects/motion-references/${encodePathSegment(resource.filename)}`;
    case "upload_file":
      return `/api/v1/uploads/${encodePathSegment(resource.uploadId)}/file`;
    case "script_export":
      return `/api/v1/scripts/${encodePathSegment(resource.scriptId)}/versions/${encodePathSegment(resource.versionId)}/export`;
    case "video_generation_artifact":
      return `/api/v1/video-generations/${encodePathSegment(resource.generationId)}/artifact`;
    case "media_asset_file":
      return `/api/v1/media-assets/${encodePathSegment(resource.assetId)}/file`;
  }
}

export function getMediaDirectUrl(resource: MediaResource, base?: string): string {
  const path = buildMediaPath(resource);
  const direct = apiUrl(path, base);
  if (resource.kind === "video_project_artifact" && resource.disposition) {
    return `${direct}?disposition=${encodeURIComponent(resource.disposition)}`;
  }
  if (resource.kind === "script_export" && resource.format) {
    return `${direct}?format=${encodeURIComponent(resource.format)}`;
  }
  if (resource.kind === "media_asset_file") {
    const query = new URLSearchParams();
    if (resource.disposition) query.set("disposition", resource.disposition);
    if (resource.rendition) query.set("rendition", resource.rendition);
    const suffix = query.toString();
    if (suffix) return `${direct}?${suffix}`;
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
