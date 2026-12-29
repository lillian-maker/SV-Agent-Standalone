import { encodePathSegment, request } from "./http";
import type {
  MediaAssetDetailOutput,
  MediaAssetKind,
  MediaAssetListOutput,
  MediaAssetProductOptionOutput,
  MediaAssetReviewVerdict,
  MediaAssetRightsStatus,
  MediaAssetUpdateInput,
  RequestOptions,
  SceneKey,
} from "./types";

export interface ListMediaAssetsParams {
  product_id?: string;
  scene_key?: SceneKey;
  review_verdict?: MediaAssetReviewVerdict;
  rights_status?: MediaAssetRightsStatus;
  asset_kind?: MediaAssetKind;
  tags?: string[];
  created_from?: string;
  created_to?: string;
  include_archived?: boolean;
  deduplicate?: boolean;
  q?: string;
  cursor?: string;
  limit?: number;
}

export const mediaAssetsApi = {
  listStudioMediaAssets: (params?: { cursor?: string; limit?: number; q?: string }, options?: RequestOptions) => {
    const query = new URLSearchParams();
    if (params?.cursor) query.set("cursor", params.cursor);
    if (params?.limit != null) query.set("limit", String(params.limit));
    if (params?.q && params.q.trim()) query.set("q", params.q.trim());
    const suffix = query.toString();
    return request<MediaAssetListOutput>(`/api/v1/studio/media-assets${suffix ? `?${suffix}` : ""}`, {
      signal: options?.signal,
    });
  },
  getStudioMediaAsset: (assetId: string, options?: RequestOptions) =>
    request<MediaAssetDetailOutput>(
      `/api/v1/studio/media-assets/${encodePathSegment(assetId)}`,
      { signal: options?.signal },
    ),
  reuseStudioMediaAsset: (
    assetId: string,
    payload: { title: string; target_duration_seconds: number; aspect_ratio: string },
    options?: RequestOptions,
  ) =>
    request<Record<string, unknown>>(
      `/api/v1/studio/media-assets/${encodePathSegment(assetId)}/reuse`,
      {
        method: "POST",
        body: JSON.stringify(payload),
        signal: options?.signal,
      },
    ),
  listMediaAssets: (params?: ListMediaAssetsParams, options?: RequestOptions) => {
    const query = new URLSearchParams();
    if (params?.product_id) query.set("product_id", params.product_id);
    if (params?.scene_key) query.set("scene_key", params.scene_key);
    if (params?.review_verdict) query.set("review_verdict", params.review_verdict);
    if (params?.rights_status) query.set("rights_status", params.rights_status);
    if (params?.asset_kind) query.set("asset_kind", params.asset_kind);
    if (params?.tags && params.tags.length > 0) {
      query.set("tags", params.tags.join(","));
    }
    if (params?.created_from) query.set("created_from", params.created_from);
    if (params?.created_to) query.set("created_to", params.created_to);
    if (params?.include_archived) query.set("include_archived", "true");
    if (params?.deduplicate) query.set("deduplicate", "true");
    if (params?.q && params.q.trim()) query.set("q", params.q.trim());
    if (params?.cursor) query.set("cursor", params.cursor);
    if (params?.limit != null) query.set("limit", String(params.limit));
    const suffix = query.toString();
    return request<MediaAssetListOutput>(
      `/api/v1/media-assets${suffix ? `?${suffix}` : ""}`,
      { signal: options?.signal },
    );
  },
  listMediaAssetProducts: (options?: RequestOptions) =>
    request<MediaAssetProductOptionOutput[]>("/api/v1/media-assets/products", {
      signal: options?.signal,
    }),
  getMediaAsset: (assetId: string, options?: RequestOptions) =>
    request<MediaAssetDetailOutput>(`/api/v1/media-assets/${encodePathSegment(assetId)}`, {
      signal: options?.signal,
    }),
  updateMediaAsset: (assetId: string, payload: MediaAssetUpdateInput, options?: RequestOptions) =>
    request<MediaAssetDetailOutput>(`/api/v1/media-assets/${encodePathSegment(assetId)}`, {
      method: "PATCH",
      body: JSON.stringify(payload),
      signal: options?.signal,
    }),
  archiveMediaAsset: (assetId: string, options?: RequestOptions) =>
    request<MediaAssetDetailOutput>(`/api/v1/media-assets/${encodePathSegment(assetId)}/archive`, {
      method: "POST",
      signal: options?.signal,
    }),
  unarchiveMediaAsset: (assetId: string, options?: RequestOptions) =>
    request<MediaAssetDetailOutput>(`/api/v1/media-assets/${encodePathSegment(assetId)}/unarchive`, {
      method: "POST",
      signal: options?.signal,
    }),
};
