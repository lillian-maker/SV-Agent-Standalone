import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { Link } from "react-router-dom";

import {
  ApiProblem,
  api,
  getAuthorizedMediaUrl,
  type MediaAssetDetailOutput,
  type MediaAssetItemOutput,
  type MediaAssetKind,
  type MediaAssetReviewVerdict,
  type MediaAssetRightsStatus,
  type SceneKey,
} from "../api/client";
import { ConfirmDialog } from "../components/ConfirmDialog";
import { ErrorStateCard } from "../components/ErrorStateCard";
import { AuthorizedImage } from "../features/auth/AuthorizedImage";
import { AuthorizedVideo } from "../features/auth/AuthorizedVideo";
import {
  MEDIA_ASSET_EVENT_LABELS,
  MEDIA_ASSET_KIND_LABELS,
  MEDIA_ASSET_REVIEW_LABELS,
  MEDIA_ASSET_RIGHTS_LABELS,
  MEDIA_ASSET_STORAGE_LABELS,
  SCENE_KEY_LABELS,
  formatBytesZh,
  formatTimeZh,
} from "../features/sv-agent/labels";

const BLOCK_REASON_LABELS: Record<string, string> = {
  MEDIA_ASSET_UNAVAILABLE: "文件缺失或存储不可用",
  MEDIA_ASSET_REVIEW_NOT_PASSED: "评审尚未通过",
  MEDIA_ASSET_RIGHTS_BLOCKED: "版权未授权或已过期",
  MEDIA_ASSET_ARCHIVED: "资产已归档",
  MEDIA_ASSET_REUSE_INCOMPATIBLE: "当前资产类型不支持直接复用",
};

function isImageKind(kind: MediaAssetKind): boolean {
  return kind === "keyframe_image" || kind === "thumbnail_image";
}

function isVideoKind(kind: MediaAssetKind): boolean {
  return kind === "video_clip" || kind === "final_video";
}

function formatProblem(error: unknown): string {
  if (error instanceof ApiProblem) {
    if (error.problem.code === "desktop-token-scope-denied") {
      return "当前账号缺少治理写权限（desktop.governance.write），无法将版权状态变更为“已授权”。";
    }
    return error.problem.detail;
  }
  if (error instanceof Error) return error.message;
  return "请求失败，请稍后重试。";
}

function asSceneKey(value: string): SceneKey | undefined {
  switch (value) {
    case "product_direct":
    case "brand_campaign":
    case "influencer_remix":
    case "live_shoot_to_video":
    case "brand_vlog":
    case "fast_mode":
      return value;
    default:
      return undefined;
  }
}

function asMediaAssetKind(value: string): MediaAssetKind | undefined {
  switch (value) {
    case "keyframe_image":
    case "thumbnail_image":
    case "voiceover_audio":
    case "subtitle_track":
    case "video_clip":
    case "final_video":
      return value;
    default:
      return undefined;
  }
}

function asReviewVerdict(value: string): MediaAssetReviewVerdict | undefined {
  switch (value) {
    case "pending":
    case "passed":
    case "needs_revision":
    case "rejected":
      return value;
    default:
      return undefined;
  }
}

function asRightsStatus(value: string): MediaAssetRightsStatus | undefined {
  switch (value) {
    case "unverified":
    case "authorized":
    case "restricted":
    case "expired":
    case "revoked":
      return value;
    default:
      return undefined;
  }
}

function reviewBadgeClass(verdict: MediaAssetReviewVerdict): string {
  if (verdict === "passed") return "asset-badge asset-badge-ok";
  if (verdict === "rejected") return "asset-badge asset-badge-error";
  return "asset-badge asset-badge-warn";
}

function rightsBadgeClass(rights: MediaAssetRightsStatus): string {
  if (rights === "authorized") return "asset-badge asset-badge-ok";
  if (rights === "revoked" || rights === "expired") return "asset-badge asset-badge-error";
  return "asset-badge asset-badge-warn";
}

function toDatetimeLocalValue(iso: string | null | undefined): string {
  if (!iso) return "";
  const parsed = new Date(iso);
  if (Number.isNaN(parsed.getTime())) return "";
  const pad = (n: number) => String(n).padStart(2, "0");
  return `${parsed.getFullYear()}-${pad(parsed.getMonth() + 1)}-${pad(parsed.getDate())}T${pad(parsed.getHours())}:${pad(parsed.getMinutes())}`;
}

export function MediaAssetsPage({ embedded = false }: { embedded?: boolean } = {}) {
  const queryClient = useQueryClient();

  const [productId, setProductId] = useState("");
  const [sceneKey, setSceneKey] = useState("");
  const [assetKind, setAssetKind] = useState("");
  const [reviewVerdict, setReviewVerdict] = useState("");
  const [rightsStatus, setRightsStatus] = useState("");
  const [tagsInput, setTagsInput] = useState("");
  const [searchText, setSearchText] = useState("");
  const [createdFrom, setCreatedFrom] = useState("");
  const [createdTo, setCreatedTo] = useState("");
  const [includeArchived, setIncludeArchived] = useState(false);
  const [deduplicate, setDeduplicate] = useState(false);

  const [pagination, setPagination] = useState<{
    key: string;
    items: MediaAssetItemOutput[];
    cursor: string | null;
    hasMore: boolean | null;
    error: string | null;
  }>({ key: "", items: [], cursor: null, hasMore: null, error: null });
  const [loadingMore, setLoadingMore] = useState(false);

  const [selectedAssetId, setSelectedAssetId] = useState<string | null>(null);
  const [downloadError, setDownloadError] = useState<string | null>(null);
  const [actionError, setActionError] = useState<string | null>(null);
  const [actionNotice, setActionNotice] = useState<string | null>(null);
  const [archiveConfirmOpen, setArchiveConfirmOpen] = useState(false);

  const [draft, setDraft] = useState<{
    seedKey: string;
    title: string;
    tags: string;
    rightsStatus: MediaAssetRightsStatus;
    rightsExpiresAt: string;
    rightsNote: string;
  } | null>(null);

  const parsedTags = tagsInput
    .split(/[,，]/)
    .map((item) => item.trim().toLowerCase())
    .filter(Boolean);

  const filterKey = JSON.stringify({
    productId,
    sceneKey,
    assetKind,
    reviewVerdict,
    rightsStatus,
    tags: parsedTags,
    q: searchText.trim(),
    createdFrom,
    createdTo,
    includeArchived,
    deduplicate,
  });

  const activePagination =
    pagination.key === filterKey
      ? pagination
      : { key: filterKey, items: [], cursor: null, hasMore: null, error: null };
  const extraItems = activePagination.items;
  const extraCursor = activePagination.cursor;
  const extraHasMore = activePagination.hasMore;
  const loadMoreError = activePagination.error;

  const hasActiveFilter = Boolean(
    productId ||
      sceneKey ||
      assetKind ||
      reviewVerdict ||
      rightsStatus ||
      parsedTags.length > 0 ||
      searchText.trim() ||
      createdFrom ||
      createdTo ||
      includeArchived ||
      deduplicate,
  );

  const productsQuery = useQuery({
    queryKey: ["media-asset-products"],
    queryFn: ({ signal }) => api.listMediaAssetProducts({ signal }),
  });

  const parsedScene = asSceneKey(sceneKey);
  const parsedKind = asMediaAssetKind(assetKind);
  const parsedVerdict = asReviewVerdict(reviewVerdict);
  const parsedRights = asRightsStatus(rightsStatus);
  const buildParams = (cursor?: string) => ({
    ...(productId ? { product_id: productId } : {}),
    ...(parsedScene ? { scene_key: parsedScene } : {}),
    ...(parsedKind ? { asset_kind: parsedKind } : {}),
    ...(parsedVerdict ? { review_verdict: parsedVerdict } : {}),
    ...(parsedRights ? { rights_status: parsedRights } : {}),
    ...(parsedTags.length > 0 ? { tags: parsedTags } : {}),
    ...(searchText.trim() ? { q: searchText.trim() } : {}),
    ...(createdFrom ? { created_from: `${createdFrom}T00:00:00Z` } : {}),
    ...(createdTo ? { created_to: `${createdTo}T23:59:59Z` } : {}),
    include_archived: includeArchived,
    deduplicate,
    ...(cursor ? { cursor } : {}),
    limit: 24,
  });

  const listQuery = useQuery({
    queryKey: ["media-assets", filterKey],
    queryFn: ({ signal }) => api.listMediaAssets(buildParams(), { signal }),
  });

  const baseItems = listQuery.data?.items ?? [];
  const mergedMap = new Map<string, MediaAssetItemOutput>();
  for (const item of [...baseItems, ...extraItems]) {
    mergedMap.set(item.id, item);
  }
  const items = [...mergedMap.values()];
  const hasMore = extraHasMore ?? listQuery.data?.has_more ?? false;
  const nextCursor = extraHasMore !== null ? extraCursor : (listQuery.data?.next_cursor ?? null);

  const detailQuery = useQuery({
    queryKey: ["media-asset-detail", selectedAssetId],
    queryFn: ({ signal }) => api.getMediaAsset(selectedAssetId ?? "", { signal }),
    enabled: Boolean(selectedAssetId),
  });

  const detail: MediaAssetDetailOutput | null = detailQuery.data ?? null;
  const editorSeedKey = detail ? `${detail.id}:${detail.updated_at}` : "";
  const activeDraft =
    detail && draft && draft.seedKey === editorSeedKey
      ? draft
      : detail
        ? {
            seedKey: editorSeedKey,
            title: detail.title,
            tags: detail.tags.join(", "),
            rightsStatus: detail.rights_status,
            rightsExpiresAt: toDatetimeLocalValue(detail.rights_expires_at),
            rightsNote: detail.rights_note ?? "",
          }
        : {
            seedKey: "",
            title: "",
            tags: "",
            rightsStatus: "unverified" as const,
            rightsExpiresAt: "",
            rightsNote: "",
          };
  const editTitle = activeDraft.title;
  const editTags = activeDraft.tags;
  const editRightsStatus = activeDraft.rightsStatus;
  const editRightsExpiresAt = activeDraft.rightsExpiresAt;
  const editRightsNote = activeDraft.rightsNote;
  const patchDraft = (partial: Partial<Omit<typeof activeDraft, "seedKey">>) => {
    setDraft({
      ...activeDraft,
      ...partial,
      seedKey: editorSeedKey,
    });
  };

  const invalidateAssets = async (assetId: string) => {
    await queryClient.invalidateQueries({ queryKey: ["media-assets"] });
    await queryClient.invalidateQueries({ queryKey: ["media-asset-detail", assetId] });
  };

  const updateMutation = useMutation({
    mutationFn: () => {
      if (!selectedAssetId) {
        return Promise.reject(new Error("未选择资产"));
      }
      const nextTags = editTags
        .split(/[,，]/)
        .map((item) => item.trim().toLowerCase())
        .filter(Boolean);
      const expiresIso = editRightsExpiresAt
        ? new Date(editRightsExpiresAt).toISOString()
        : null;
      return api.updateMediaAsset(selectedAssetId, {
        title: editTitle.trim(),
        tags: nextTags,
        rights_status: editRightsStatus,
        rights_expires_at: expiresIso,
        rights_note: editRightsNote.trim() || null,
      });
    },
    onSuccess: async (updated) => {
      setActionError(null);
      setActionNotice("资产元数据已保存并记录留痕。");
      queryClient.setQueryData(["media-asset-detail", updated.id], updated);
      await invalidateAssets(updated.id);
    },
    onError: (err: unknown) => {
      setActionNotice(null);
      setActionError(formatProblem(err));
    },
  });

  const archiveMutation = useMutation({
    mutationFn: (asset: MediaAssetDetailOutput) =>
      asset.archived_at
        ? api.unarchiveMediaAsset(asset.id)
        : api.archiveMediaAsset(asset.id),
    onSuccess: async (updated) => {
      setArchiveConfirmOpen(false);
      setActionError(null);
      setActionNotice(updated.archived_at ? "资产已软归档。" : "资产已取消归档。");
      queryClient.setQueryData(["media-asset-detail", updated.id], updated);
      await invalidateAssets(updated.id);
    },
    onError: (err: unknown) => {
      setArchiveConfirmOpen(false);
      setActionNotice(null);
      setActionError(formatProblem(err));
    },
  });

  const handleLoadMore = async () => {
    if (!nextCursor || loadingMore) return;
    const requestedKey = filterKey;
    setLoadingMore(true);
    setPagination((prev) => ({
      ...(prev.key === requestedKey
        ? prev
        : { key: requestedKey, items: [], cursor: null, hasMore: null }),
      key: requestedKey,
      error: null,
    }));
    try {
      const page = await api.listMediaAssets(buildParams(nextCursor));
      setPagination((prev) => {
        const prevItems = prev.key === requestedKey ? prev.items : [];
        return {
          key: requestedKey,
          items: [...prevItems, ...page.items],
          cursor: page.next_cursor,
          hasMore: page.has_more,
          error: null,
        };
      });
    } catch (err: unknown) {
      setPagination((prev) => ({
        ...(prev.key === requestedKey
          ? prev
          : { key: requestedKey, items: [], cursor: null, hasMore: null }),
        key: requestedKey,
        error: formatProblem(err),
      }));
    } finally {
      setLoadingMore(false);
    }
  };

  const handleDownload = async (asset: MediaAssetDetailOutput) => {
    setDownloadError(null);
    try {
      const url = await getAuthorizedMediaUrl({
        kind: "media_asset_file",
        assetId: asset.id,
        disposition: "attachment",
      });
      const anchor = document.createElement("a");
      anchor.href = url;
      anchor.rel = "noopener noreferrer";
      document.body.appendChild(anchor);
      anchor.click();
      document.body.removeChild(anchor);
    } catch (err: unknown) {
      setDownloadError(formatProblem(err));
    }
  };

  const clearFilters = () => {
    setProductId("");
    setSceneKey("");
    setAssetKind("");
    setReviewVerdict("");
    setRightsStatus("");
    setTagsInput("");
    setSearchText("");
    setCreatedFrom("");
    setCreatedTo("");
    setIncludeArchived(false);
    setDeduplicate(false);
  };

  return (
    <section className={embedded ? "assets-page" : "page page-wide assets-page"}>
      {!embedded && (
        <div className="page-heading">
          <div>
            <h1>成片资产库</h1>
            <p>
              跨项目检索首帧图、封面、配音、字幕、片段与最终成片。仅评审通过且版权有效授权的资产允许下载、预览与复用。
            </p>
          </div>
          <Link className="button button-secondary" to="/video-projects">
            前往视频工作台
          </Link>
        </div>
      )}

      <div className="assets-filters" role="search" aria-label="资产检索筛选">
        <label>
          关联商品
          <select
            aria-label="关联商品"
            value={productId}
            onChange={(event) => setProductId(event.target.value)}
          >
            <option value="">全部商品</option>
            {(productsQuery.data ?? []).map((item) => (
              <option key={item.product_id} value={item.product_id}>
                {item.title}
              </option>
            ))}
          </select>
        </label>
        <label>
          创作场景
          <select
            aria-label="创作场景"
            value={sceneKey}
            onChange={(event) => setSceneKey(event.target.value)}
          >
            <option value="">全部场景</option>
            {Object.entries(SCENE_KEY_LABELS).map(([key, label]) => (
              <option key={key} value={key}>
                {label}
              </option>
            ))}
          </select>
        </label>
        <label>
          资产类型
          <select
            aria-label="资产类型"
            value={assetKind}
            onChange={(event) => setAssetKind(event.target.value)}
          >
            <option value="">全部类型</option>
            {Object.entries(MEDIA_ASSET_KIND_LABELS).map(([key, label]) => (
              <option key={key} value={key}>
                {label}
              </option>
            ))}
          </select>
        </label>
        <label>
          评审状态
          <select
            aria-label="评审状态"
            value={reviewVerdict}
            onChange={(event) => setReviewVerdict(event.target.value)}
          >
            <option value="">全部状态</option>
            {Object.entries(MEDIA_ASSET_REVIEW_LABELS).map(([key, label]) => (
              <option key={key} value={key}>
                {label}
              </option>
            ))}
          </select>
        </label>
        <label>
          版权状态
          <select
            aria-label="版权状态"
            value={rightsStatus}
            onChange={(event) => setRightsStatus(event.target.value)}
          >
            <option value="">全部版权</option>
            {Object.entries(MEDIA_ASSET_RIGHTS_LABELS).map(([key, label]) => (
              <option key={key} value={key}>
                {label}
              </option>
            ))}
          </select>
        </label>
        <label>
          标签（逗号分隔）
          <input
            type="text"
            aria-label="标签"
            placeholder="例如：主推,冬季"
            value={tagsInput}
            onChange={(event) => setTagsInput(event.target.value)}
          />
        </label>
        <label>
          关键词
          <input
            type="search"
            aria-label="关键词"
            placeholder="搜索资产标题"
            value={searchText}
            onChange={(event) => setSearchText(event.target.value)}
          />
        </label>
        <label>
          起始日期
          <input
            type="date"
            aria-label="起始日期"
            value={createdFrom}
            onChange={(event) => setCreatedFrom(event.target.value)}
          />
        </label>
        <label>
          结束日期
          <input
            type="date"
            aria-label="结束日期"
            value={createdTo}
            onChange={(event) => setCreatedTo(event.target.value)}
          />
        </label>
        <div className="assets-filters-checks">
          <label>
            <input
              type="checkbox"
              checked={deduplicate}
              onChange={(event) => setDeduplicate(event.target.checked)}
            />
            折叠同内容重复资产
          </label>
          <label>
            <input
              type="checkbox"
              checked={includeArchived}
              onChange={(event) => setIncludeArchived(event.target.checked)}
            />
            包含已归档资产
          </label>
          {hasActiveFilter && (
            <button
              type="button"
              className="button button-secondary"
              onClick={clearFilters}
            >
              清除筛选
            </button>
          )}
        </div>
      </div>

      {listQuery.isPending && (
        <div className="state-card" role="status">
          正在加载资产库…
        </div>
      )}

      {listQuery.isError && (
        <ErrorStateCard
          title="资产库读取失败"
          message={formatProblem(listQuery.error)}
          onRetry={() => {
            void listQuery.refetch();
          }}
        />
      )}

      {!listQuery.isPending && !listQuery.isError && items.length === 0 && (
        <div className="state-card empty-state" role="status">
          {hasActiveFilter ? (
            <>
              <h2>没有匹配的资产</h2>
              <p>尝试放宽商品、场景、状态或标签筛选条件。</p>
              <button
                type="button"
                className="button button-secondary"
                onClick={clearFilters}
              >
                清除筛选
              </button>
            </>
          ) : (
            <>
              <h2>资产库暂时为空</h2>
              <p>在视频工作台完成生成步骤后，首帧图、配音、字幕、片段与成片会自动入库。</p>
              {!embedded && (
                <Link className="button button-primary" to="/video-projects">
                  创建视频项目
                </Link>
              )}
            </>
          )}
        </div>
      )}

      {!listQuery.isError && items.length > 0 && (
        <div className="assets-layout">
          <div>
            <div className="assets-grid">
              {items.map((asset) => {
                const isSelected = asset.id === selectedAssetId;
                return (
                  <button
                    key={asset.id}
                    type="button"
                    className={`asset-card${isSelected ? " asset-card-selected" : ""}`}
                    onClick={() => {
                      setSelectedAssetId(asset.id);
                      setDownloadError(null);
                      setActionError(null);
                      setActionNotice(null);
                    }}
                  >
                    <div className="asset-card-preview">
                      {asset.downloadable && isImageKind(asset.asset_kind) ? (
                        <AuthorizedImage
                          resource={{
                            kind: "media_asset_file",
                            assetId: asset.id,
                            disposition: "inline",
                          }}
                          alt={asset.title}
                        />
                      ) : asset.storage_status === "missing_artifact" ? (
                        <span>文件缺失（仅保留审计记录）</span>
                      ) : asset.downloadable ? (
                        <span>{MEDIA_ASSET_KIND_LABELS[asset.asset_kind] ?? asset.asset_kind}</span>
                      ) : (
                        <span>
                          已锁定：
                          {BLOCK_REASON_LABELS[asset.download_block_reason ?? ""] ?? "不可预览"}
                        </span>
                      )}
                    </div>
                    <h2 className="asset-card-title">{asset.title}</h2>
                    <div className="asset-badges">
                      <span className="asset-badge">
                        {MEDIA_ASSET_KIND_LABELS[asset.asset_kind] ?? asset.asset_kind}
                      </span>
                      <span className={reviewBadgeClass(asset.review_verdict)}>
                        {MEDIA_ASSET_REVIEW_LABELS[asset.review_verdict] ?? asset.review_verdict}
                      </span>
                      <span className={rightsBadgeClass(asset.effective_rights_status)}>
                        {MEDIA_ASSET_RIGHTS_LABELS[asset.effective_rights_status] ??
                          asset.effective_rights_status}
                      </span>
                      {asset.archived_at && <span className="asset-badge">已归档</span>}
                      {asset.content_duplicate_of_id && (
                        <span className="asset-badge">内容重复</span>
                      )}
                    </div>
                    {asset.tags.length > 0 && (
                      <div className="asset-tags">
                        {asset.tags.map((tag) => (
                          <span key={tag} className="asset-tag">
                            #{tag}
                          </span>
                        ))}
                      </div>
                    )}
                  </button>
                );
              })}
            </div>

            {loadMoreError && (
              <p className="inline-error" role="alert">
                加载更多失败：{loadMoreError}
              </p>
            )}
            {hasMore && (
              <div className="assets-pagination">
                <button
                  type="button"
                  className="button button-secondary"
                  disabled={loadingMore}
                  onClick={() => {
                    void handleLoadMore();
                  }}
                >
                  {loadingMore ? "加载中…" : "加载更多"}
                </button>
              </div>
            )}
          </div>

          <aside className="asset-detail-panel" aria-label="资产详情">
            {!selectedAssetId && (
              <p className="muted">选择左侧任意资产以查看元数据、预览、授权与变更留痕。</p>
            )}
            {selectedAssetId && detailQuery.isPending && (
              <p className="muted" role="status">
                正在读取资产详情…
              </p>
            )}
            {selectedAssetId && detailQuery.isError && (
              <ErrorStateCard
                title="资产详情读取失败"
                message={formatProblem(detailQuery.error)}
                onRetry={() => {
                  void detailQuery.refetch();
                }}
              />
            )}
            {detail && (
              <>
                <div>
                  <h2>{detail.title}</h2>
                  <div className="asset-badges">
                    <span className={reviewBadgeClass(detail.review_verdict)}>
                      {MEDIA_ASSET_REVIEW_LABELS[detail.review_verdict] ?? detail.review_verdict}
                    </span>
                    <span className={rightsBadgeClass(detail.effective_rights_status)}>
                      {MEDIA_ASSET_RIGHTS_LABELS[detail.effective_rights_status] ??
                        detail.effective_rights_status}
                    </span>
                    <span className="asset-badge">
                      {MEDIA_ASSET_STORAGE_LABELS[detail.storage_status] ?? detail.storage_status}
                    </span>
                    {detail.archived_at && <span className="asset-badge">已归档</span>}
                  </div>
                </div>

                <div className="asset-detail-preview">
                  {detail.downloadable && isImageKind(detail.asset_kind) ? (
                    <AuthorizedImage
                      resource={{
                        kind: "media_asset_file",
                        assetId: detail.id,
                        disposition: "inline",
                      }}
                      alt={detail.title}
                    />
                  ) : detail.downloadable && isVideoKind(detail.asset_kind) ? (
                    <AuthorizedVideo
                      resource={{
                        kind: "media_asset_file",
                        assetId: detail.id,
                        disposition: "inline",
                      }}
                    />
                  ) : (
                    <p className="muted">
                      {BLOCK_REASON_LABELS[detail.download_block_reason ?? ""] ??
                        "当前类型或状态暂不支持在线预览。"}
                    </p>
                  )}
                </div>

                <div className="asset-detail-actions">
                  <button
                    type="button"
                    className="button button-primary"
                    disabled={!detail.downloadable}
                    onClick={() => {
                      void handleDownload(detail);
                    }}
                  >
                    下载资产
                  </button>
                  {!embedded && detail.default_reuse_role && detail.reusable && (
                    <Link
                      className="button button-secondary"
                      to={`/video-projects?reused_asset_id=${encodeURIComponent(detail.id)}&role=${encodeURIComponent(detail.default_reuse_role)}`}
                    >
                      在新建项目中复用
                    </Link>
                  )}
                  <button
                    type="button"
                    className="button button-secondary"
                    disabled={archiveMutation.isPending}
                    onClick={() => setArchiveConfirmOpen(true)}
                  >
                    {detail.archived_at ? "取消归档" : "软归档"}
                  </button>
                </div>

                {!detail.downloadable && detail.download_block_reason && (
                  <p className="muted">
                    下载/预览已拦截：
                    {BLOCK_REASON_LABELS[detail.download_block_reason] ??
                      detail.download_block_reason}
                  </p>
                )}
                {!detail.reusable && detail.reuse_block_reason && (
                  <p className="muted">
                    复用已拦截：
                    {BLOCK_REASON_LABELS[detail.reuse_block_reason] ?? detail.reuse_block_reason}
                  </p>
                )}
                {downloadError && (
                  <p className="inline-error" role="alert">
                    {downloadError}
                  </p>
                )}
                {actionError && (
                  <p className="inline-error" role="alert">
                    {actionError}
                  </p>
                )}
                {actionNotice && (
                  <p className="provider-notice" role="status">
                    {actionNotice}
                  </p>
                )}

                <dl className="asset-meta-list">
                  <dt>资产 ID</dt>
                  <dd>
                    <code>{detail.id}</code>
                  </dd>
                  <dt>来源项目</dt>
                  <dd>
                    {embedded ? (
                      <code>{detail.source_project_id}</code>
                    ) : (
                      <Link to={`/video-projects/${encodeURIComponent(detail.source_project_id)}`}>
                        查看项目
                      </Link>
                    )}
                  </dd>
                  <dt>场景 / 步骤</dt>
                  <dd>
                    {SCENE_KEY_LABELS[detail.scene_key] ?? detail.scene_key} · {detail.step_key} (r
                    {detail.step_revision})
                  </dd>
                  <dt>事实快照</dt>
                  <dd>
                    {detail.fact_snapshot_id ? <code>{detail.fact_snapshot_id}</code> : "未绑定"}
                  </dd>
                  {detail.source_asset_id && (
                    <>
                      <dt>复用来源</dt>
                      <dd>
                        <code>{detail.source_asset_id}</code>
                      </dd>
                    </>
                  )}
                  <dt>SHA-256</dt>
                  <dd>
                    <code>{detail.sha256 ?? "缺失（未伪造）"}</code>
                  </dd>
                  <dt>大小 / 格式</dt>
                  <dd>
                    {formatBytesZh(detail.size_bytes)} · {detail.mime_type}
                  </dd>
                  {(detail.width || detail.height || detail.duration_seconds != null) && (
                    <>
                      <dt>规格</dt>
                      <dd>
                        {detail.width && detail.height ? `${detail.width}×${detail.height}` : "—"}
                        {detail.duration_seconds != null
                          ? ` · ${detail.duration_seconds.toFixed(2)}s`
                          : ""}
                      </dd>
                    </>
                  )}
                  <dt>入库时间</dt>
                  <dd>{formatTimeZh(detail.created_at)}</dd>
                </dl>

                <form
                  className="asset-edit-form"
                  onSubmit={(event) => {
                    event.preventDefault();
                    updateMutation.mutate();
                  }}
                >
                  <h3>编辑标题、标签与版权</h3>
                  <label>
                    标题
                    <input
                      type="text"
                      value={editTitle}
                      onChange={(event) => patchDraft({ title: event.target.value })}
                      required
                    />
                  </label>
                  <label>
                    标签（逗号分隔）
                    <input
                      type="text"
                      value={editTags}
                      onChange={(event) => patchDraft({ tags: event.target.value })}
                    />
                  </label>
                  <label>
                    版权状态（设为“已授权”需要治理写权限）
                    <select
                      aria-label="编辑版权状态"
                      value={editRightsStatus}
                      onChange={(event) => {
                        const next = asRightsStatus(event.target.value);
                        if (next) patchDraft({ rightsStatus: next });
                      }}
                    >
                      {Object.entries(MEDIA_ASSET_RIGHTS_LABELS).map(([key, label]) => (
                        <option key={key} value={key}>
                          {label}
                        </option>
                      ))}
                    </select>
                  </label>
                  <label>
                    授权到期时间
                    <input
                      type="datetime-local"
                      value={editRightsExpiresAt}
                      onChange={(event) => patchDraft({ rightsExpiresAt: event.target.value })}
                    />
                  </label>
                  <label>
                    版权备注
                    <textarea
                      rows={2}
                      value={editRightsNote}
                      onChange={(event) => patchDraft({ rightsNote: event.target.value })}
                    />
                  </label>
                  <button
                    type="submit"
                    className="button button-primary"
                    disabled={updateMutation.isPending}
                  >
                    {updateMutation.isPending ? "保存中…" : "保存修改"}
                  </button>
                </form>

                <div>
                  <h3>变更留痕</h3>
                  {detail.events.length === 0 ? (
                    <p className="muted">暂无变更记录。</p>
                  ) : (
                    <ul className="asset-events">
                      {detail.events.map((event) => (
                        <li key={event.sequence}>
                          <strong>
                            {MEDIA_ASSET_EVENT_LABELS[event.event_type] ?? event.event_type}
                          </strong>
                          <span> · {formatTimeZh(event.created_at)}</span>
                          {event.actor_id && <span> · {event.actor_id}</span>}
                        </li>
                      ))}
                    </ul>
                  )}
                </div>
              </>
            )}
          </aside>
        </div>
      )}

      <ConfirmDialog
        open={archiveConfirmOpen && detail !== null}
        title={detail?.archived_at ? "确认取消归档？" : "确认软归档此资产？"}
        description={
          detail?.archived_at
            ? "取消归档后，该资产将重新出现在默认资产库检索列表中。"
            : "软归档不会物理删除文件或审计记录，但会从默认列表中隐藏并阻止被新项目复用。"
        }
        confirmLabel={detail?.archived_at ? "确认取消归档" : "确认归档"}
        variant={detail?.archived_at ? "default" : "danger"}
        onCancel={() => setArchiveConfirmOpen(false)}
        onConfirm={() => {
          if (detail) {
            archiveMutation.mutate(detail);
          }
        }}
      />
    </section>
  );
}
