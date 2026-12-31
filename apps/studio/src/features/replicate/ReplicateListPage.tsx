import { useInfiniteQuery, useQuery } from "@tanstack/react-query";
import { Film, Plus } from "lucide-react";
import { Link } from "react-router-dom";

import { ApiProblem } from "../../api/http";
import { studioApi } from "../../api/studio";
import { PrimaryButton, SecondaryButton } from "../../components/ui/Button";
import { Card, CardContent } from "../../components/ui/Card";
import { EmptyStateBlock } from "../../components/ui/EmptyStateBlock";
import { SkeletonCard } from "../../components/ui/SkeletonCard";
import { StatusBadge } from "../../components/ui/StatusBadge";
import { StickyBar } from "../../components/ui/StickyBar";
import { useI18n } from "../../i18n/useI18n";
import { replicateApi } from "./api";
import { ReplicateGate } from "./components/ReplicateGate";
import { getReplicateMessages, localizeMechanism } from "./messages";
import { resolveReplicationStatus } from "./statusMap";

function ReplicateListContent() {
  const { locale } = useI18n();
  const m = getReplicateMessages(locale);

  const metaQuery = useQuery({
    queryKey: ["studio", "system", "metadata"],
    queryFn: ({ signal }) => studioApi.getMetadata({ signal }),
    staleTime: 60_000,
    retry: false,
  });

  const listQuery = useInfiniteQuery({
    queryKey: ["studio", "replications", "list"],
    initialPageParam: "",
    queryFn: ({ pageParam, signal }) =>
      replicateApi.list({ cursor: pageParam || undefined, limit: 20 }, { signal }),
    getNextPageParam: (lastPage) =>
      lastPage.has_more ? (lastPage.next_cursor ?? undefined) : undefined,
    retry: false,
  });

  const items = listQuery.data?.pages.flatMap((p) => p.items) ?? [];
  const batchEnabled = Boolean(metaQuery.data?.feature_flags?.batch_variants);
  const errorStatus = listQuery.error instanceof ApiProblem ? listQuery.error.problem.status : null;

  return (
    <div className="flex flex-col gap-lg" data-testid="replicate-list-page">
      <StickyBar className="gap-md">
        <div className="flex flex-wrap items-center gap-md">
          <h1 className="m-0 text-page-title text-on-surface">{m.listTitle}</h1>
          <nav
            aria-label={m.listTitle}
            className="inline-flex items-center gap-xs rounded-md bg-surface-soft p-xs"
          >
            <Link
              to="/projects"
              className="rounded-sm px-sm py-xs text-label-sm font-medium text-on-surface-body no-underline hover:text-on-surface"
            >
              {m.tabProjects}
            </Link>
            <Link
              to="/replications"
              aria-current="page"
              className="rounded-sm bg-surface px-sm py-xs text-label-sm font-semibold text-on-surface no-underline"
            >
              {m.tabReplications}
            </Link>
            {batchEnabled ? (
              <Link
                to="/batches"
                className="rounded-sm px-sm py-xs text-label-sm font-medium text-on-surface-body no-underline hover:text-on-surface"
              >
                {m.tabBatches}
              </Link>
            ) : null}
          </nav>
        </div>

        <PrimaryButton asChild size="sm">
          <Link to="/create?mode=reference_video" className="no-underline">
            <Plus className="h-4 w-4" aria-hidden="true" />
            <span>{m.newReplicationBtn}</span>
          </Link>
        </PrimaryButton>
      </StickyBar>

      {listQuery.isError ? (
        errorStatus === 403 ? (
          <Card>
            <EmptyStateBlock
              icon={Film}
              title={m.forbiddenTitle}
              description={m.forbiddenBody}
            />
          </Card>
        ) : (
          <div
            role="alert"
            className="flex flex-wrap items-center justify-between gap-md rounded-lg border border-risk-line bg-risk-soft px-lg py-md"
          >
            <div className="flex flex-col gap-xs">
              <strong className="text-label text-risk">{m.errorTitle}</strong>
              <span className="text-body-sm text-on-surface-body">{m.errorFallback}</span>
            </div>
            <SecondaryButton size="sm" onClick={() => void listQuery.refetch()}>
              {m.retryBtn}
            </SecondaryButton>
          </div>
        )
      ) : listQuery.isLoading ? (
        <div className="grid grid-cols-1 gap-card-gap md:grid-cols-2 xl:grid-cols-3">
          <SkeletonCard variant="list" />
          <SkeletonCard variant="list" />
          <SkeletonCard variant="list" />
        </div>
      ) : items.length === 0 ? (
        <Card>
          <EmptyStateBlock
            icon={Film}
            title={m.emptyTitle}
            description={m.emptyDescription}
            actionSlot={
              <PrimaryButton asChild>
                <Link to="/create?mode=reference_video" className="no-underline">
                  {m.newReplicationBtn}
                </Link>
              </PrimaryButton>
            }
          />
        </Card>
      ) : (
        <section
          aria-label={m.listRegionLabel}
          className="grid grid-cols-1 gap-card-gap md:grid-cols-2 xl:grid-cols-3"
        >
          {items.map((item) => {
            const st = resolveReplicationStatus(item.status, m);
            return (
              <Link
                key={item.job_id}
                to={`/replications/${encodeURIComponent(item.job_id)}`}
                className="no-underline"
              >
                <Card className="h-full hover:border-primary">
                  <CardContent className="flex flex-col gap-sm">
                    <div className="flex items-center justify-between gap-sm">
                      <span className="text-label font-semibold text-on-surface">
                        {localizeMechanism(item.primary_mechanism, m)}
                      </span>
                      <StatusBadge variant={st.variant}>{st.label}</StatusBadge>
                    </div>
                    <div className="flex flex-wrap items-center gap-sm text-caption text-on-surface-muted">
                      <span>{`${item.target_duration_seconds}${m.secondsUnit}`}</span>
                      <span>{item.aspect_ratio}</span>
                      <span>{item.updated_at.slice(0, 10)}</span>
                    </div>
                  </CardContent>
                </Card>
              </Link>
            );
          })}
        </section>
      )}

      {listQuery.hasNextPage ? (
        <div className="flex justify-center">
          <SecondaryButton
            loading={listQuery.isFetchingNextPage}
            onClick={() => void listQuery.fetchNextPage()}
          >
            {m.loadMoreBtn}
          </SecondaryButton>
        </div>
      ) : null}
    </div>
  );
}

export function ReplicateListPage() {
  return (
    <ReplicateGate>
      <ReplicateListContent />
    </ReplicateGate>
  );
}

export default ReplicateListPage;
