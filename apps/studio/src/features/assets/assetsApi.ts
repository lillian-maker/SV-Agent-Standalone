import { issueResourceTicket } from "../../api/auth";
import { ApiProblem, apiUrl, encodePathSegment, probeAuthorizedResource, request } from "../../api/http";
import { getAuthorizedMediaUrl } from "../../api/media";
import type { DeliveryEnvelopeOutput } from "../../api/generated/openapi";
import type {
  MediaAssetProductOptionOutput,
  RequestOptions,
  StudioMediaAssetDetail,
  StudioMediaAssetPage,
  StudioProjectDetailOutput,
} from "../../api/types";

export interface AssetsListQueryParams {
  cursor?: string;
  limit?: number;
  asset_kind?: string;
  product_id?: string;
  q?: string;
  include_archived?: boolean;
}

export interface ReuseAssetPayload {
  title: string;
  target_duration_seconds: 15 | 30;
  aspect_ratio: "9:16" | "16:9" | "1:1";
}

const authorizedThumbnailTickets = new Map<string, Promise<string>>();

export function clearThumbnailTicketCache(): void {
  authorizedThumbnailTickets.clear();
}

export function normalizeAuthorizedMediaPath(rawUrl: string | null | undefined): string | null {
  if (!rawUrl || typeof rawUrl !== "string") return null;
  const trimmed = rawUrl.trim();
  if (!trimmed.startsWith("/api/v1/")) return null;
  if (trimmed.includes("\\") || trimmed.includes("://") || trimmed.startsWith("//")) return null;
  return trimmed;
}

export function extractCanonicalResourcePath(rawUrl: string): string {
  const qIdx = rawUrl.indexOf("?");
  const hashIdx = rawUrl.indexOf("#");
  let end = rawUrl.length;
  if (qIdx !== -1) end = Math.min(end, qIdx);
  if (hashIdx !== -1) end = Math.min(end, hashIdx);
  return rawUrl.slice(0, end);
}

export async function authorizeThumbnailUrl(
  rawThumbnailUrl: string | null | undefined,
  tenantId: string,
  options?: RequestOptions,
): Promise<string> {
  const safePath = normalizeAuthorizedMediaPath(rawThumbnailUrl);
  if (!safePath) {
    throw new Error("Thumbnail URL must use an authenticated same-origin /api/v1/ path.");
  }
  const canonicalPath = extractCanonicalResourcePath(safePath);
  const cacheKey = `${tenantId}:${canonicalPath}`;
  let ticketPromise = authorizedThumbnailTickets.get(cacheKey);
  if (!ticketPromise) {
    ticketPromise = issueResourceTicket(canonicalPath, { signal: options?.signal })
      .then(() => canonicalPath)
      .catch((err) => {
        authorizedThumbnailTickets.delete(cacheKey);
        throw err;
      });
    authorizedThumbnailTickets.set(cacheKey, ticketPromise);
  }
  await ticketPromise;
  return apiUrl(safePath);
}

export function isAssetBlockedError(err: unknown): boolean {
  if (!(err instanceof ApiProblem)) return false;
  return (
    err.problem.status === 409 ||
    err.problem.status === 403 ||
    err.problem.code === "ARTIFACT_WAIVED_NOT_DELIVERABLE" ||
    err.problem.code === "MEDIA_ASSET_REVIEW_NOT_PASSED" ||
    err.problem.code === "MEDIA_ASSET_RIGHTS_BLOCKED"
  );
}

export function classifyAssetDownloadError(
  err: unknown,
  m: {
    downloadBlockedError: string;
    downloadPendingReviewError: string;
    downloadGenericBlockedError: string;
    downloadError: string;
  },
): string {
  if (err instanceof ApiProblem) {
    if (err.problem.code === "MEDIA_ASSET_REVIEW_NOT_PASSED") {
      return m.downloadPendingReviewError;
    }
    if (err.problem.code === "ARTIFACT_WAIVED_NOT_DELIVERABLE") {
      return m.downloadBlockedError;
    }
    if (isAssetBlockedError(err)) {
      return m.downloadGenericBlockedError;
    }
  }
  return m.downloadError;
}

export async function downloadAssetWithTicket(
  assetId: string,
  filename: string,
  options?: RequestOptions,
): Promise<string> {
  const url = await getAuthorizedMediaUrl(
    { kind: "media_asset_file", assetId, disposition: "attachment" },
    options,
  );
  // Precheck with a 1-byte range request so 409 waived/frozen responses show a friendly alert
  // instead of navigating the browser to raw Problem JSON.
  await probeAuthorizedResource(url, options?.signal);
  if (typeof document !== "undefined") {
    const anchor = document.createElement("a");
    anchor.href = url;
    anchor.download = filename;
    anchor.rel = "noopener noreferrer";
    document.body.appendChild(anchor);
    anchor.click();
    anchor.remove();
  }
  return url;
}

export const assetsApi = {
  listAssets: (params: AssetsListQueryParams = {}, options?: RequestOptions) => {
    const query = new URLSearchParams();
    if (params.cursor) query.set("cursor", params.cursor);
    if (params.limit != null) query.set("limit", String(params.limit));
    if (params.asset_kind && params.asset_kind !== "all") query.set("asset_kind", params.asset_kind);
    if (params.product_id) query.set("product_id", params.product_id);
    if (params.q && params.q.trim()) query.set("q", params.q.trim());
    if (params.include_archived) query.set("include_archived", "true");
    const suffix = query.toString();
    return request<StudioMediaAssetPage>(
      `/api/v1/studio/media-assets${suffix ? `?${suffix}` : ""}`,
      { signal: options?.signal },
    );
  },
  listProducts: (options?: RequestOptions) =>
    request<MediaAssetProductOptionOutput[]>("/api/v1/media-assets/products", {
      signal: options?.signal,
    }),
  getAssetDetail: (assetId: string, options?: RequestOptions) =>
    request<StudioMediaAssetDetail>(
      `/api/v1/studio/media-assets/${encodePathSegment(assetId)}`,
      { signal: options?.signal },
    ),
  getDeliveryEnvelope: (projectId: string, options?: RequestOptions) =>
    request<DeliveryEnvelopeOutput>(
      `/api/v1/video-projects/${encodePathSegment(projectId)}/delivery-envelope`,
      { signal: options?.signal },
    ),
  reuseAsset: (assetId: string, payload: ReuseAssetPayload, options?: RequestOptions) =>
    request<StudioProjectDetailOutput>(
      `/api/v1/studio/media-assets/${encodePathSegment(assetId)}/reuse`,
      {
        method: "POST",
        body: JSON.stringify(payload),
        signal: options?.signal,
      },
    ),
};
