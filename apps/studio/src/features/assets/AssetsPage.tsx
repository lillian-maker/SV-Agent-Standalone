import { useInfiniteQuery, useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  AlertCircle,
  Download,
  Eye,
  Images,
  Recycle,
  RefreshCw,
  Search,
  X,
} from "lucide-react";
import {
  useEffect,
  useLayoutEffect,
  useMemo,
  useRef,
  useState,
  type FormEvent,
} from "react";
import { Link, useNavigate, useSearchParams } from "react-router-dom";

import type { StudioMediaAssetItem } from "../../api/generated/openapi";
import { ApiProblem } from "../../api/http";
import { useGlobalTasks } from "../../app/useGlobalTasks";
import { NeutralBadge } from "../../components/ui/Badge";
import { PrimaryButton, SecondaryButton } from "../../components/ui/Button";
import { Card } from "../../components/ui/Card";
import { CustomCheckbox } from "../../components/ui/CustomCheckbox";
import { CustomSelect } from "../../components/ui/CustomSelect";
import { EmptyStateBlock } from "../../components/ui/EmptyStateBlock";
import { SegmentedControl } from "../../components/ui/SegmentedControl";
import { SkeletonCard } from "../../components/ui/SkeletonCard";
import { StatusBadge } from "../../components/ui/StatusBadge";
import { StickyBar } from "../../components/ui/StickyBar";
import { useI18n } from "../../i18n/useI18n";
import { useAuth } from "../auth/useAuth";
import { formatIsoDate } from "../billing/formatters";
import { pluralEn } from "../shared/pluralize";
import { AssetDetailDrawer } from "./AssetDetailDrawer";
import { resolveAssetBlockCopy, resolveFinalVideoStatusBadge } from "./assetAvailability";
import { getAssetKindBadge } from "./assetKind";
import {
  assetsApi,
  classifyAssetDownloadError,
  downloadAssetWithTicket,
  type ReuseAssetPayload,
} from "./assetsApi";
import { AuthorizedLazyThumbnail } from "./AuthorizedLazyThumbnail";
import { getAssetsMessages, type AssetsMessages } from "./messages";
import { ReuseAssetDialog } from "./ReuseAssetDialog";

type AssetKindFilter = "all" | "final_video" | "video_clip" | "keyframe_image" | "voiceover_audio";

const VALID_KINDS = new Set<AssetKindFilter>([
  "all",
  "final_video",
  "video_clip",
  "keyframe_image",
  "voiceover_audio",
]);
// Start virtualizing after 2 full pages (48 items) so clicking "Load more" from page 1
// visibly increases rendered cards (24 -> 48) while 1,000-asset lists stay virtualized.
const VIRTUAL_THRESHOLD = 48;
const ESTIMATED_ROW_HEIGHT = 440;
const OVERSCAN_ROWS = 2;

function useGridColumns(): number {
  const [cols, setCols] = useState<number>(() => {
    if (typeof window === "undefined") return 3;
    if (window.innerWidth >= 1200) return 3;
    if (window.innerWidth >= 768) return 2;
    return 1;
  });

  useEffect(() => {
    if (typeof window === "undefined") return;
    const onResize = () => {
      if (window.innerWidth >= 1200) setCols(3);
      else if (window.innerWidth >= 768) setCols(2);
      else setCols(1);
    };
    window.addEventListener("resize", onResize);
    return () => window.removeEventListener("resize", onResize);
  }, []);

  return cols;
}

function getKindBadge(kind: string, m: AssetsMessages): { label: string; isFinal: boolean } {
  return getAssetKindBadge(kind, m);
}

function formatDurationBadge(seconds: number | null): string | null {
  if (seconds == null || !Number.isFinite(seconds) || seconds <= 0) return null;
  const rounded = Math.round(seconds);
  const mins = Math.floor(rounded / 60);
  const secs = rounded % 60;
  return `${String(mins).padStart(2, "0")}:${String(secs).padStart(2, "0")}`;
}

export function AssetsPage() {
  const { locale } = useI18n();
  const { session } = useAuth();
  const { tasks } = useGlobalTasks();
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const m = getAssetsMessages(locale);
  const activeTenantId = session?.active_tenant.tenant_id ?? null;
  const tenantId = activeTenantId ?? "";

  const [searchParams, setSearchParams] = useSearchParams();
  const rawKindParam = searchParams.get("kind") ?? "all";
  const rawKind = rawKindParam === "clip" ? "video_clip" : rawKindParam;
  const kindFilter: AssetKindFilter = VALID_KINDS.has(rawKind as AssetKindFilter)
    ? (rawKind as AssetKindFilter)
    : "all";
  const productFilter = searchParams.get("product") ?? "";
  const queryParam = searchParams.get("q") ?? "";
  const includeArchived = searchParams.get("archived") === "1";
  const selectedAssetId = searchParams.get("asset");

  const [draftSearch, setDraftSearch] = useState<{ base: string; value: string } | null>(null);
  const [cardDownloadError, setCardDownloadError] = useState<string | null>(null);
  const [quickReuseAsset, setQuickReuseAsset] = useState<StudioMediaAssetItem | null>(null);

  const searchInput = draftSearch && draftSearch.base === queryParam ? draftSearch.value : queryParam;

  const updateFilterParams = (patch: Record<string, string | null>, replace = false) => {
    const next = new URLSearchParams(searchParams);
    for (const [k, v] of Object.entries(patch)) {
      if (!v || v === "all") next.delete(k);
      else next.set(k, v);
    }
    setSearchParams(next, { replace });
  };

  const productsQuery = useQuery({
    queryKey: ["studio", "assets", tenantId, "products"],
    queryFn: ({ signal }) => assetsApi.listProducts({ signal }),
    enabled: Boolean(activeTenantId),
    staleTime: 60_000,
  });

  const assetsQuery = useInfiniteQuery({
    queryKey: [
      "studio",
      "assets",
      tenantId,
      "list",
      { kindFilter, productFilter, queryParam, includeArchived },
    ],
    initialPageParam: undefined as string | undefined,
    queryFn: ({ pageParam, signal }) =>
      assetsApi.listAssets(
        {
          cursor: pageParam,
          limit: 24,
          asset_kind: kindFilter === "all" ? undefined : kindFilter,
          product_id: productFilter || undefined,
          q: queryParam || undefined,
          include_archived: includeArchived || undefined,
        },
        { signal },
      ),
    enabled: Boolean(activeTenantId),
    getNextPageParam: (lastPage) => (lastPage.has_more ? lastPage.next_cursor ?? undefined : undefined),
    retry: false,
  });

  const quickReuseMutation = useMutation({
    mutationFn: ({ assetId, payload }: { assetId: string; payload: ReuseAssetPayload }) =>
      assetsApi.reuseAsset(assetId, payload),
    onSuccess: (created) => {
      void queryClient.invalidateQueries({ queryKey: ["studio", "projects"] });
      setQuickReuseAsset(null);
      navigate(`/projects/${encodeURIComponent(created.id)}`);
    },
  });

  const allItems = useMemo(
    () => assetsQuery.data?.pages.flatMap((page) => page.items) ?? [],
    [assetsQuery.data],
  );

  // Apply matching client-side refinement so static mock responses also honor active filters.
  const filteredItems = useMemo(() => {
    const kw = queryParam.trim().toLowerCase();
    return allItems.filter((item) => {
      if (kindFilter !== "all") {
        if (kindFilter === "keyframe_image") {
          if (item.asset_kind !== "keyframe_image" && item.asset_kind !== "thumbnail_image") {
            return false;
          }
        } else if (kindFilter === "video_clip") {
          if (item.asset_kind !== "video_clip" && item.asset_kind !== "clip") {
            return false;
          }
        } else if (item.asset_kind !== kindFilter) {
          return false;
        }
      }
      if (kw) {
        const hay = [
          item.title,
          item.source_project_title ?? "",
          ...item.tags,
        ]
          .join(" ")
          .toLowerCase();
        if (!hay.includes(kw)) return false;
      }
      return true;
    });
  }, [allItems, kindFilter, queryParam]);

  const cols = useGridColumns();
  const isVirtualized = filteredItems.length > VIRTUAL_THRESHOLD;
  const gridContainerRef = useRef<HTMLDivElement>(null);
  const topSpacerRef = useRef<HTMLDivElement>(null);
  const bottomSpacerRef = useRef<HTMLDivElement>(null);
  const [visibleRange, setVisibleRange] = useState<{ startRow: number; endRow: number }>({
    startRow: 0,
    endRow: 6,
  });

  const totalRows = Math.ceil(filteredItems.length / cols);

  useEffect(() => {
    if (!isVirtualized || typeof window === "undefined") return;
    let rafId = 0;

    const recalc = () => {
      rafId = 0;
      const container = gridContainerRef.current;
      const containerTop = container ? container.getBoundingClientRect().top + window.scrollY : 0;
      const scrollTop = window.scrollY;
      const viewportHeight = window.innerHeight || 900;
      const relativeTop = Math.max(0, scrollTop - containerTop);
      const startRow = Math.max(0, Math.floor(relativeTop / ESTIMATED_ROW_HEIGHT) - OVERSCAN_ROWS);
      const endRow = Math.min(
        totalRows,
        Math.ceil((relativeTop + viewportHeight) / ESTIMATED_ROW_HEIGHT) + OVERSCAN_ROWS,
      );
      setVisibleRange((prev) =>
        prev.startRow === startRow && prev.endRow === endRow ? prev : { startRow, endRow },
      );
    };

    const schedule = () => {
      if (rafId) return;
      rafId = window.requestAnimationFrame(recalc);
    };

    recalc();
    window.addEventListener("scroll", schedule, { passive: true });
    window.addEventListener("resize", schedule, { passive: true });
    return () => {
      if (rafId) window.cancelAnimationFrame(rafId);
      window.removeEventListener("scroll", schedule);
      window.removeEventListener("resize", schedule);
    };
  }, [isVirtualized, totalRows, cols]);

  const startIndex = isVirtualized ? visibleRange.startRow * cols : 0;
  const endIndex = isVirtualized
    ? Math.min(filteredItems.length, visibleRange.endRow * cols)
    : filteredItems.length;
  const renderedItems = useMemo(
    () => filteredItems.slice(startIndex, endIndex),
    [filteredItems, startIndex, endIndex],
  );

  useLayoutEffect(() => {
    if (!isVirtualized) return;
    const topPx = visibleRange.startRow * ESTIMATED_ROW_HEIGHT;
    const bottomPx = Math.max(0, (totalRows - visibleRange.endRow) * ESTIMATED_ROW_HEIGHT);
    if (topSpacerRef.current) topSpacerRef.current.style.height = `${topPx}px`;
    if (bottomSpacerRef.current) bottomSpacerRef.current.style.height = `${bottomPx}px`;
  }, [isVirtualized, visibleRange.startRow, visibleRange.endRow, totalRows]);

  const productOptions = useMemo(() => {
    const base = [{ value: "", label: m.productAll }];
    const items = productsQuery.data ?? [];
    for (const p of items) {
      base.push({ value: p.product_id, label: p.title });
    }
    return base;
  }, [productsQuery.data, m.productAll]);

  const hasActiveFilters =
    kindFilter !== "all" || Boolean(productFilter) || Boolean(queryParam) || includeArchived;
  const hasRunningTasks = tasks.some((item) => item.status === "running");

  const isForbidden =
    assetsQuery.error instanceof ApiProblem && assetsQuery.error.problem.status === 403;

  const handleSearchSubmit = (event: FormEvent) => {
    event.preventDefault();
    const next = searchInput.trim();
    setDraftSearch(null);
    updateFilterParams({ q: next || null });
  };

  const handleQuickDownload = async (item: StudioMediaAssetItem) => {
    if (!item.downloadable) return;
    setCardDownloadError(null);
    try {
      await downloadAssetWithTicket(item.id, item.title);
    } catch (err) {
      setCardDownloadError(classifyAssetDownloadError(err, m));
    }
  };

  const openDetail = (assetId: string) => {
    updateFilterParams({ asset: assetId });
  };

  const closeDetail = () => {
    updateFilterParams({ asset: null });
  };

  const resetFilters = () => {
    setDraftSearch(null);
    const next = new URLSearchParams();
    if (selectedAssetId) next.set("asset", selectedAssetId);
    setSearchParams(next);
  };

  return (
    <div className="flex flex-col gap-lg">
      <header className="flex flex-wrap items-start justify-between gap-md">
        <div className="flex flex-col gap-xs">
          <h1 className="m-0 text-page-title text-on-surface">{m.title}</h1>
          <p className="m-0 text-body-sm text-on-surface-muted">{m.subtitle}</p>
        </div>
        <div className="flex flex-wrap items-center gap-sm">
          {filteredItems.length > 0 ? (
            <NeutralBadge>
              {`${m.loadedCountPrefix} ${new Intl.NumberFormat(locale).format(filteredItems.length)} ${locale === "en-US" ? pluralEn(filteredItems.length, "asset") : m.loadedCountUnit}`}
            </NeutralBadge>
          ) : null}
          <SecondaryButton
            size="sm"
            onClick={() => void assetsQuery.refetch()}
            disabled={assetsQuery.isFetching}
          >
            <RefreshCw className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
            <span>{m.refreshList}</span>
          </SecondaryButton>
        </div>
      </header>

      {hasRunningTasks ? (
        <div
          role="status"
          className="flex flex-wrap items-center justify-between gap-sm rounded-lg border border-chart-steel-tertiary bg-primary-soft px-md py-sm text-body-sm text-primary"
        >
          <span>{m.runningTasksHint}</span>
        </div>
      ) : null}

      <StickyBar
        aria-label={m.filterRegionLabel}
        className="h-auto min-h-filter-bar-height flex-wrap py-sm"
      >
        <div className="flex flex-wrap items-center gap-sm">
          <div className="max-w-full overflow-x-auto">
            <SegmentedControl<AssetKindFilter>
              ariaLabel={m.kindGroupLabel}
              value={kindFilter}
              onChange={(next) => updateFilterParams({ kind: next })}
              options={[
                { value: "all", label: m.kindAll },
                { value: "final_video", label: m.kindFinalVideo },
                { value: "video_clip", label: m.kindClip },
                { value: "keyframe_image", label: m.kindImage },
                { value: "voiceover_audio", label: m.kindVoiceover },
              ]}
            />
          </div>

          <CustomSelect
            ariaLabel={m.productFilterLabel}
            testId="asset-product-filter"
            options={productOptions}
            value={productFilter}
            onChange={(next) => updateFilterParams({ product: next || null })}
          />

          <CustomCheckbox
            checked={includeArchived}
            onChange={(next) => updateFilterParams({ archived: next ? "1" : null })}
            label={m.includeArchivedLabel}
          />
        </div>

        <form onSubmit={handleSearchSubmit} className="flex flex-1 items-center gap-xs sm:max-w-xs">
          <div className="relative flex-1">
            <Search
              className="pointer-events-none absolute top-1/2 left-sm h-3.5 w-3.5 -translate-y-1/2 text-on-surface-muted"
              aria-hidden="true"
            />
            <input
              type="search"
              aria-label={m.searchLabel}
              placeholder={m.searchPlaceholder}
              value={searchInput}
              onChange={(event) => setDraftSearch({ base: queryParam, value: event.target.value })}
              className="h-select-height w-full rounded-sm border border-border-strong bg-surface pr-8 pl-8 text-label-sm text-on-surface placeholder:text-on-surface-body focus:border-primary focus:outline-none"
            />
            {searchInput ? (
              <button
                type="button"
                aria-label={m.searchClear}
                onClick={() => {
                  setDraftSearch(null);
                  updateFilterParams({ q: null });
                }}
                className="absolute top-1/2 right-xs inline-flex h-6 w-6 -translate-y-1/2 items-center justify-center rounded-xs border-0 bg-transparent text-on-surface-body cursor-pointer hover:bg-surface-soft"
              >
                <X className="h-3.5 w-3.5" aria-hidden="true" />
              </button>
            ) : null}
          </div>
          <SecondaryButton size="sm" type="submit">
            {m.searchSubmit}
          </SecondaryButton>
        </form>
      </StickyBar>

      {cardDownloadError ? (
        <div
          role="alert"
          className="flex flex-wrap items-center justify-between gap-sm rounded-lg border border-risk-line bg-risk-soft px-md py-sm text-body-sm text-risk"
        >
          <span>{cardDownloadError}</span>
          <SecondaryButton
            size="sm"
            variant="destructive"
            onClick={() => setCardDownloadError(null)}
          >
            {m.retry}
          </SecondaryButton>
        </div>
      ) : null}

      {!activeTenantId || assetsQuery.isLoading ? (
        <div className="grid grid-cols-1 gap-card-gap md:grid-cols-2 xl:grid-cols-3">
          {Array.from({ length: 8 }, (_, idx) => (
            <SkeletonCard key={idx} variant="list" />
          ))}
        </div>
      ) : isForbidden ? (
        <Card>
          <EmptyStateBlock
            icon={AlertCircle}
            title={m.forbiddenTitle}
            description={m.forbiddenDescription}
            actionSlot={
              <Link
                to="/create"
                className="studio-transition-fast inline-flex h-btn-height items-center rounded-sm bg-primary px-md text-label text-on-primary no-underline hover:bg-primary-hover"
              >
                {m.goCreate}
              </Link>
            }
          />
        </Card>
      ) : assetsQuery.isError ? (
        <Card>
          <EmptyStateBlock
            icon={AlertCircle}
            title={m.loadErrorTitle}
            description={m.loadErrorDescription}
            actionLabel={m.retry}
            onAction={() => void assetsQuery.refetch()}
          />
        </Card>
      ) : filteredItems.length === 0 ? (
        <Card>
          {hasActiveFilters ? (
            <EmptyStateBlock
              icon={Images}
              title={m.filteredEmptyTitle}
              description={m.filteredEmptyDescription}
              actionLabel={m.resetFilters}
              onAction={resetFilters}
            />
          ) : (
            <EmptyStateBlock
              icon={Images}
              title={m.emptyTitle}
              description={m.emptyDescription}
              actionSlot={
                <Link
                  to="/create"
                  className="studio-transition-fast inline-flex h-btn-height items-center rounded-sm bg-primary px-md text-label text-on-primary no-underline hover:bg-primary-hover"
                >
                  {m.emptyAction}
                </Link>
              }
            />
          )}
        </Card>
      ) : (
        <div ref={gridContainerRef} className="flex flex-col gap-lg">
          {isVirtualized ? <div ref={topSpacerRef} aria-hidden="true" /> : null}
          <div className="grid grid-cols-1 gap-card-gap md:grid-cols-2 xl:grid-cols-3">
            {renderedItems.map((item) => {
              const badge = getKindBadge(item.asset_kind, m);
              const finalBadge = badge.isFinal ? resolveFinalVideoStatusBadge(item, m) : null;
              const blockCopy = resolveAssetBlockCopy(item, m);
              const durationText = formatDurationBadge(item.duration_seconds);
              return (
                <Card
                  key={item.id}
                  as="article"
                  interactive
                  compact
                  data-testid="asset-card"
                  className="flex flex-col gap-sm"
                >
                  <div className="relative">
                    <button
                      type="button"
                      onClick={() => openDetail(item.id)}
                      aria-label={`${m.previewAction} ${item.title}`}
                      className="block w-full border-0 bg-transparent p-0 text-left cursor-pointer focus-visible:rounded-lg focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-primary"
                    >
                      <AuthorizedLazyThumbnail
                        thumbnailUrl={item.thumbnail_url}
                        assetKind={item.asset_kind}
                        aspectRatio={item.aspect_ratio}
                        tenantId={tenantId}
                        alt={item.title}
                        unavailableLabel={m.thumbnailUnavailable}
                        showAspectBadge={false}
                      />
                    </button>
                    {item.aspect_ratio ? (
                      <span className="pointer-events-none absolute right-sm bottom-sm">
                        <NeutralBadge className="bg-surface text-on-surface">
                          {item.aspect_ratio}
                        </NeutralBadge>
                      </span>
                    ) : null}
                  </div>

                  <div className="flex flex-wrap items-center justify-between gap-xs">
                    {finalBadge ? (
                      finalBadge.isPassed ? (
                        <StatusBadge variant="success">{badge.label}</StatusBadge>
                      ) : (
                        <div className="flex flex-wrap items-center gap-xs">
                          <NeutralBadge>{badge.label}</NeutralBadge>
                          <StatusBadge variant={finalBadge.variant} showIcon={finalBadge.showIcon}>
                            {finalBadge.label}
                          </StatusBadge>
                        </div>
                      )
                    ) : (
                      <NeutralBadge>{badge.label}</NeutralBadge>
                    )}
                    <div className="flex items-center gap-xs text-caption text-on-surface-muted tabular-nums">
                      {durationText ? <span>{durationText}</span> : null}
                      <span>{formatIsoDate(item.created_at)}</span>
                    </div>
                  </div>

                  <button
                    type="button"
                    onClick={() => openDetail(item.id)}
                    className="m-0 border-0 bg-transparent p-0 text-left text-section-title text-on-surface cursor-pointer hover:text-primary focus-visible:rounded-xs focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-primary"
                  >
                    {item.title}
                  </button>

                  {item.source_project_title ? (
                    <p className="m-0 truncate text-caption text-on-surface-muted">
                      {m.sourceProjectLabel} {item.source_project_title}
                    </p>
                  ) : null}

                  {item.tags.length > 0 ? (
                    <div className="flex flex-wrap gap-xs">
                      {item.tags.slice(0, 3).map((tag) => (
                        <NeutralBadge key={tag}>{tag}</NeutralBadge>
                      ))}
                    </div>
                  ) : null}

                  {blockCopy.summaryNote ? (
                    <p
                      id={`asset-block-reason-${item.id}`}
                      className="m-0 text-caption text-on-surface-muted"
                    >
                      {blockCopy.summaryNote}
                    </p>
                  ) : null}

                  <div className="mt-auto flex flex-wrap items-center gap-xs border-t border-border pt-sm">
                    <SecondaryButton
                      size="sm"
                      onClick={() => openDetail(item.id)}
                    >
                      <Eye className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
                      <span>{m.previewAction}</span>
                    </SecondaryButton>
                    <SecondaryButton
                      size="sm"
                      disabled={!item.downloadable}
                      aria-describedby={!item.downloadable ? `asset-block-reason-${item.id}` : undefined}
                      title={blockCopy.downloadTooltip}
                      onClick={() => void handleQuickDownload(item)}
                    >
                      <Download className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
                      <span>{m.downloadAction}</span>
                    </SecondaryButton>
                    <PrimaryButton
                      size="sm"
                      disabled={!item.reusable}
                      aria-describedby={!item.reusable ? `asset-block-reason-${item.id}` : undefined}
                      title={blockCopy.reuseTooltip}
                      onClick={() => {
                        quickReuseMutation.reset();
                        setQuickReuseAsset(item);
                      }}
                    >
                      <Recycle className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
                      <span>{m.reuseAction}</span>
                    </PrimaryButton>
                  </div>
                </Card>
              );
            })}
          </div>
          {isVirtualized ? <div ref={bottomSpacerRef} aria-hidden="true" /> : null}

          {assetsQuery.hasNextPage ? (
            <div className="flex justify-center pt-sm">
              <SecondaryButton
                onClick={() => void assetsQuery.fetchNextPage()}
                disabled={assetsQuery.isFetchingNextPage}
              >
                {assetsQuery.isFetchingNextPage ? m.loadingMore : m.loadMore}
              </SecondaryButton>
            </div>
          ) : null}
        </div>
      )}

      <AssetDetailDrawer
        assetId={selectedAssetId}
        tenantId={tenantId}
        m={m}
        onClose={closeDetail}
      />

      {quickReuseAsset ? (
        <ReuseAssetDialog
          open={Boolean(quickReuseAsset)}
          defaultTitle={quickReuseAsset.title}
          defaultAspectRatio={quickReuseAsset.aspect_ratio}
          m={m}
          submitting={quickReuseMutation.isPending}
          error={quickReuseMutation.error}
          onClose={() => setQuickReuseAsset(null)}
          onSubmit={(payload) =>
            quickReuseMutation.mutate({ assetId: quickReuseAsset.id, payload })
          }
        />
      ) : null}
    </div>
  );
}

export default AssetsPage;
