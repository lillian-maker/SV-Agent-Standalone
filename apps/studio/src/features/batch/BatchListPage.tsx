import { useInfiniteQuery, useQuery } from "@tanstack/react-query";
import { Layers, Plus } from "lucide-react";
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
import { batchApi } from "./api";
import { BatchGate } from "./components/BatchGate";
import { getBatchMessages } from "./messages";
import { resolveBatchStatus } from "./statusMap";

function BatchListContent() {
  const { locale } = useI18n();
  const m = getBatchMessages(locale);
  const numFmt = new Intl.NumberFormat(locale);

  const metaQuery = useQuery({
    queryKey: ["studio", "system", "metadata"],
    queryFn: ({ signal }) => studioApi.getMetadata({ signal }),
    staleTime: 60_000,
    retry: false,
  });

  const listQuery = useInfiniteQuery({
    queryKey: ["studio", "batches", "list"],
    initialPageParam: "",
    queryFn: ({ pageParam, signal }) =>
      batchApi.list({ cursor: pageParam || undefined, limit: 20 }, { signal }),
    getNextPageParam: (lastPage) =>
      lastPage.has_more ? (lastPage.next_cursor ?? undefined) : undefined,
    retry: false,
  });

  const items = listQuery.data?.pages.flatMap((p) => p.items) ?? [];
  const flags = metaQuery.data?.feature_flags;
  const replicateEnabled = Boolean(flags?.reference_video_intent && flags?.viral_replication);
  const errorStatus = listQuery.error instanceof ApiProblem ? listQuery.error.problem.status : null;

  return (
    <div className="flex flex-col gap-lg" data-testid="batch-list-page">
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
            {replicateEnabled ? (
              <Link
                to="/replications"
                className="rounded-sm px-sm py-xs text-label-sm font-medium text-on-surface-body no-underline hover:text-on-surface"
              >
                {m.tabReplications}
              </Link>
            ) : null}
            <Link
              to="/batches"
              aria-current="page"
              className="rounded-sm bg-surface px-sm py-xs text-label-sm font-semibold text-on-surface no-underline"
            >
              {m.tabBatches}
            </Link>
          </nav>
        </div>

        <PrimaryButton asChild size="sm">
          <Link to="/create?mode=batch" className="no-underline">
            <Plus className="h-4 w-4" aria-hidden="true" />
            <span>{m.newBatchBtn}</span>
          </Link>
        </PrimaryButton>
      </StickyBar>

      {listQuery.isError ? (
        errorStatus === 403 ? (
          <Card>
            <EmptyStateBlock
              icon={Layers}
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
            icon={Layers}
            title={m.emptyTitle}
            description={m.emptyDescription}
            actionSlot={
              <PrimaryButton asChild>
                <Link to="/create?mode=batch" className="no-underline">
                  {m.newBatchBtn}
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
            const st = resolveBatchStatus(item.status, m);
            return (
              <Link
                key={item.id}
                to={`/batches/${encodeURIComponent(item.id)}`}
                className="no-underline"
              >
                <Card className="h-full hover:border-primary">
                  <CardContent className="flex flex-col gap-sm">
                    <div className="flex items-center justify-between gap-sm">
                      <span className="truncate text-label font-semibold text-on-surface">
                        {item.title}
                      </span>
                      <StatusBadge variant={st.variant}>{st.label}</StatusBadge>
                    </div>
                    <div className="flex flex-wrap items-center gap-sm text-caption text-on-surface-muted">
                      <span>{`${numFmt.format(item.variant_count)} ${m.batchVariantUnit}`}</span>
                      <span>{`${m.settledLabel} ${numFmt.format(item.credits_settled_total)} / ${numFmt.format(item.estimated_credits)}`}</span>
                      <span>{`${numFmt.format(item.shared_artifact_count)} ${m.batchSharedUnit}`}</span>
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

export function BatchListPage() {
  return (
    <BatchGate>
      <BatchListContent />
    </BatchGate>
  );
}

export default BatchListPage;
