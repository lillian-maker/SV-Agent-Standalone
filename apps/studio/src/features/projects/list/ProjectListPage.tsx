import { useInfiniteQuery, useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Clapperboard, Plus, Search } from "lucide-react";
import { useEffect, useMemo, useRef, useState } from "react";
import { Link, useSearchParams } from "react-router-dom";

import { ApiProblem } from "../../../api/client";
import { studioApi } from "../../../api/studio";
import type { StudioProjectItem } from "./listState";
import { PrimaryButton, SecondaryButton } from "../../../components/ui/Button";
import { Card } from "../../../components/ui/Card";
import { CustomCheckbox } from "../../../components/ui/CustomCheckbox";
import { CustomSelect } from "../../../components/ui/CustomSelect";
import { EmptyStateBlock } from "../../../components/ui/EmptyStateBlock";
import { SkeletonCard } from "../../../components/ui/SkeletonCard";
import { StickyBar } from "../../../components/ui/StickyBar";
import { SurfaceWell } from "../../../components/ui/SurfaceWell";
import { archiveStudioProject, listStudioProjectsFiltered, unarchiveStudioProject } from "./api";
import { dedupeProjectsById, readProjectListScroll, saveProjectListScroll } from "./listState";
import { useProjectListMessages } from "./messages";
import { ProjectCard } from "./ProjectCard";

const PAGE_LIMIT = 12;

export function ProjectListPage() {
  const { t } = useProjectListMessages();
  const queryClient = useQueryClient();
  const [searchParams, setSearchParams] = useSearchParams();

  const statusFilter = searchParams.get("status") ?? "";
  const includeArchived = searchParams.get("archived") === "1";
  const queryText = searchParams.get("q") ?? "";

  const [searchDraft, setSearchDraft] = useState(queryText);
  const [prevQueryText, setPrevQueryText] = useState(queryText);
  const [liveNotice, setLiveNotice] = useState("");
  const [actionError, setActionError] = useState<string | null>(null);
  const [pendingArchiveId, setPendingArchiveId] = useState<string | null>(null);

  const restoredScrollRef = useRef(false);
  const filterKey = `${statusFilter}|${includeArchived ? "1" : "0"}|${queryText}`;

  const metadataQuery = useQuery({
    queryKey: ["studio", "system", "metadata"],
    queryFn: ({ signal }) => studioApi.getMetadata({ signal }),
    staleTime: 60_000,
    retry: false,
  });
  const flags = metadataQuery.data?.feature_flags;
  const replicateEnabled = Boolean(flags?.reference_video_intent && flags?.viral_replication);
  const batchEnabled = Boolean(flags?.batch_variants);

  if (queryText !== prevQueryText) {
    setPrevQueryText(queryText);
    setSearchDraft(queryText);
  }

  const updateFilterParam = (patch: { status?: string; archived?: boolean; q?: string }) => {
    const next = new URLSearchParams(searchParams);
    if (patch.status !== undefined) {
      if (patch.status) next.set("status", patch.status);
      else next.delete("status");
    }
    if (patch.archived !== undefined) {
      if (patch.archived) next.set("archived", "1");
      else next.delete("archived");
    }
    if (patch.q !== undefined) {
      if (patch.q.trim()) next.set("q", patch.q.trim());
      else next.delete("q");
    }
    setSearchParams(next, { replace: true });
  };

  // Debounce search input updates to URL query param.
  useEffect(() => {
    const timer = window.setTimeout(() => {
      if (searchDraft !== queryText) {
        updateFilterParam({ q: searchDraft });
      }
    }, 250);
    return () => window.clearTimeout(timer);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [searchDraft]);

  const listQuery = useInfiniteQuery({
    queryKey: ["studio", "projects", "list", { status: statusFilter, includeArchived, q: queryText }],
    queryFn: ({ pageParam, signal }) =>
      listStudioProjectsFiltered(
        {
          cursor: pageParam || undefined,
          limit: PAGE_LIMIT,
          status: statusFilter || undefined,
          include_archived: includeArchived,
          q: queryText || undefined,
        },
        { signal },
      ),
    initialPageParam: "",
    getNextPageParam: (lastPage) => (lastPage.has_more ? (lastPage.next_cursor ?? undefined) : undefined),
    staleTime: 10_000,
  });

  const projects = useMemo(() => {
    const deduped = dedupeProjectsById(listQuery.data?.pages ?? []);
    return deduped.filter((item) => {
      if (!includeArchived && item.is_archived) return false;
      if (statusFilter && item.status !== statusFilter) return false;
      if (queryText.trim()) {
        const needle = queryText.trim().toLowerCase();
        const inTitle = item.title.toLowerCase().includes(needle);
        const inProduct = (item.product_title ?? "").toLowerCase().includes(needle);
        if (!inTitle && !inProduct) return false;
      }
      return true;
    });
  }, [listQuery.data?.pages, includeArchived, statusFilter, queryText]);

  // Restore saved scroll position once data is available after returning from workspace.
  useEffect(() => {
    if (restoredScrollRef.current || listQuery.isLoading || projects.length === 0) return;
    restoredScrollRef.current = true;
    const saved = readProjectListScroll(filterKey);
    if (saved > 0 && typeof window.scrollTo === "function") {
      window.scrollTo({ top: saved, behavior: "auto" });
    }
  }, [filterKey, listQuery.isLoading, projects.length]);

  const archiveMutation = useMutation({
    mutationFn: async (project: StudioProjectItem) => {
      setPendingArchiveId(project.id);
      setActionError(null);
      if (project.is_archived) {
        return { project, updated: await unarchiveStudioProject(project.id), nextArchived: false };
      }
      return { project, updated: await archiveStudioProject(project.id), nextArchived: true };
    },
    onSuccess: ({ project, nextArchived }) => {
      setLiveNotice(
        t(nextArchived ? "archiveSuccessTemplate" : "unarchiveSuccessTemplate", {
          title: project.title,
        }),
      );
      void queryClient.invalidateQueries({ queryKey: ["studio", "projects"] });
    },
    onError: (err) => {
      setActionError(
        err instanceof ApiProblem ? err.problem.detail : t("archiveErrorFallback"),
      );
    },
    onSettled: () => {
      setPendingArchiveId(null);
    },
  });

  const statusOptions = useMemo(
    () => [
      { value: "", label: t("filterStatusAll") },
      { value: "draft", label: t("statusDraft") },
      { value: "running", label: t("statusRunning") },
      { value: "awaiting_gate", label: t("statusAwaitingGate") },
      { value: "completed", label: t("statusCompleted") },
      { value: "failed", label: t("statusFailed") },
      { value: "cancelled", label: t("statusCancelled") },
      { value: "pending_reconciliation", label: t("statusReconciling") },
      { value: "blocked", label: t("statusBlocked") },
    ],
    [t],
  );

  const hasActiveFilters = Boolean(statusFilter || includeArchived || queryText.trim());
  const errorStatus = listQuery.error instanceof ApiProblem ? listQuery.error.problem.status : null;

  const handleResetFilters = () => {
    setSearchDraft("");
    setSearchParams({}, { replace: true });
    document.getElementById("projects-status-filter")?.focus();
  };

  const handleLoadMore = () => {
    saveProjectListScroll(filterKey, window.scrollY || 0);
    void listQuery.fetchNextPage();
  };

  const handleCardNavigate = () => {
    saveProjectListScroll(filterKey, window.scrollY || 0);
  };

  return (
    <div className="flex flex-col gap-lg" data-testid="project-list-page">
      <div aria-live="polite" className="sr-only">
        {liveNotice}
      </div>

      <StickyBar className="gap-md">
        <div className="flex flex-wrap items-center gap-md">
          <h1 className="m-0 text-page-title text-on-surface">{t("pageTitle")}</h1>

          {replicateEnabled || batchEnabled ? (
            <nav
              aria-label={t("pageTitle")}
              data-testid="projects-secondary-tabs"
              className="inline-flex items-center gap-xs rounded-md bg-surface-soft p-xs"
            >
              <Link
                to="/projects"
                aria-current="page"
                className="rounded-sm bg-surface px-sm py-xs text-label-sm font-semibold text-on-surface no-underline"
              >
                {t("tabProjects")}
              </Link>
              {replicateEnabled ? (
                <Link
                  to="/replications"
                  className="rounded-sm px-sm py-xs text-label-sm font-medium text-on-surface-body no-underline hover:text-on-surface"
                >
                  {t("tabReplications")}
                </Link>
              ) : null}
              {batchEnabled ? (
                <Link
                  to="/batches"
                  className="rounded-sm px-sm py-xs text-label-sm font-medium text-on-surface-body no-underline hover:text-on-surface"
                >
                  {t("tabBatches")}
                </Link>
              ) : null}
            </nav>
          ) : null}

          <CustomSelect
            id="projects-status-filter"
            testId="projects-status-filter"
            ariaLabel={t("filterStatusLabel")}
            value={statusFilter}
            options={statusOptions}
            onChange={(next) => updateFilterParam({ status: next })}
          />

          <div className="relative flex items-center">
            <Search
              className="pointer-events-none absolute left-sm h-3.5 w-3.5 text-on-surface-muted"
              aria-hidden="true"
            />
            <input
              type="search"
              value={searchDraft}
              aria-label={t("searchLabel")}
              placeholder={t("searchPlaceholder")}
              onChange={(event) => setSearchDraft(event.target.value)}
              className="studio-transition-fast h-select-height w-48 rounded-sm border border-border-strong bg-surface pr-sm pl-7 text-label-sm text-on-surface placeholder:text-on-surface-body focus:border-primary focus:outline-none sm:w-56"
            />
          </div>

          <CustomCheckbox
            id="projects-include-archived"
            checked={includeArchived}
            onChange={(checked) => updateFilterParam({ archived: checked })}
            label={t("includeArchivedLabel")}
          />
        </div>

        <PrimaryButton asChild size="sm">
          <Link to="/create" className="no-underline">
            <Plus className="h-4 w-4" aria-hidden="true" />
            <span>{t("newVideoBtn")}</span>
          </Link>
        </PrimaryButton>
      </StickyBar>

      {includeArchived ? (
        <SurfaceWell className="text-caption text-on-surface-body">
          {t("archivedSectionHint")}
        </SurfaceWell>
      ) : null}

      {actionError ? (
        <div
          role="alert"
          className="rounded-md border border-risk-line bg-risk-soft px-md py-sm text-label-sm text-risk"
        >
          <strong>{t("archiveErrorTitle")}: </strong>
          <span>{actionError}</span>
        </div>
      ) : null}

      {listQuery.isError ? (
        errorStatus === 403 ? (
          <Card>
            <EmptyStateBlock
              icon={Clapperboard}
              title={t("forbiddenTitle")}
              description={t("forbiddenBody")}
            />
          </Card>
        ) : (
          <div
            role="alert"
            data-testid="projects-error-banner"
            className="flex flex-wrap items-center justify-between gap-md rounded-lg border border-risk-line bg-risk-soft px-lg py-md"
          >
            <div className="flex flex-col gap-xs">
              <strong className="text-label text-risk">{t("errorTitle")}</strong>
              <span className="text-caption text-on-surface-body">
                {listQuery.error instanceof ApiProblem
                  ? listQuery.error.problem.detail
                  : t("errorFallback")}
              </span>
            </div>
            <SecondaryButton size="sm" onClick={() => void listQuery.refetch()}>
              {t("retryBtn")}
            </SecondaryButton>
          </div>
        )
      ) : null}

      {listQuery.isLoading ? (
        <div className="grid grid-cols-1 gap-card-gap md:grid-cols-2 xl:grid-cols-3">
          <SkeletonCard variant="list" />
          <SkeletonCard variant="list" />
          <SkeletonCard variant="list" />
          <SkeletonCard variant="list" />
          <SkeletonCard variant="list" />
          <SkeletonCard variant="list" />
        </div>
      ) : projects.length === 0 && !listQuery.isError ? (
        <Card>
          {hasActiveFilters ? (
            <EmptyStateBlock
              icon={Clapperboard}
              title={t("filteredEmptyTitle")}
              description={t("filteredEmptyDescription")}
              actionLabel={t("resetFiltersBtn")}
              onAction={handleResetFilters}
            />
          ) : (
            <EmptyStateBlock
              icon={Clapperboard}
              title={t("emptyTitle")}
              description={t("emptyDescription")}
              actionSlot={
                <PrimaryButton asChild>
                  <Link to="/create" className="no-underline">
                    {t("emptyAction")}
                  </Link>
                </PrimaryButton>
              }
            />
          )}
        </Card>
      ) : projects.length > 0 ? (
        <>
          <section
            aria-label={t("listRegionLabel")}
            className="grid grid-cols-1 gap-card-gap md:grid-cols-2 xl:grid-cols-3"
          >
            {projects.map((project) => (
              <ProjectCard
                key={project.id}
                project={project}
                isArchiving={pendingArchiveId === project.id && archiveMutation.isPending}
                onNavigate={handleCardNavigate}
                onToggleArchive={(target) => {
                  archiveMutation.mutate(target);
                }}
              />
            ))}
          </section>

          {listQuery.hasNextPage ? (
            <div className="flex justify-center pt-sm">
              <SecondaryButton
                loading={listQuery.isFetchingNextPage}
                onClick={handleLoadMore}
              >
                {listQuery.isFetchingNextPage ? t("loadingMore") : t("loadMoreBtn")}
              </SecondaryButton>
            </div>
          ) : null}
        </>
      ) : null}
    </div>
  );
}

export default ProjectListPage;
