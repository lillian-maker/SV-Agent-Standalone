import { useInfiniteQuery, useQuery } from "@tanstack/react-query";
import { AlertCircle, ExternalLink, Info, ShieldAlert, Wallet } from "lucide-react";
import { useLayoutEffect, useMemo, useRef, useState } from "react";
import { Link } from "react-router-dom";

import type {
  CreditLedgerEntryItem,
  ProjectCreditUsageItem,
} from "../../api/generated/openapi";
import { ApiProblem } from "../../api/http";
import { NeutralBadge, RiskBadge } from "../../components/ui/Badge";
import { SecondaryButton } from "../../components/ui/Button";
import { Card, CardContent, CardHeader, CardTitle } from "../../components/ui/Card";
import { CustomSelect } from "../../components/ui/CustomSelect";
import { DataTable, type DataTableColumn } from "../../components/ui/DataTable";
import { EmptyStateBlock } from "../../components/ui/EmptyStateBlock";
import { SegmentedControl } from "../../components/ui/SegmentedControl";
import { SkeletonCard } from "../../components/ui/SkeletonCard";
import { StatusBadge } from "../../components/ui/StatusBadge";
import { SurfaceWell } from "../../components/ui/SurfaceWell";
import { useI18n } from "../../i18n/useI18n";
import { useAuth } from "../auth/useAuth";
import { formatCreditsUnit } from "../shared/pluralize";
import { isSafeExternalUrl, systemApi } from "../system/systemApi";
import { billingApi } from "./billingApi";
import {
  buildRecentMonths,
  describeLedgerEntry,
  formatCredits,
  formatIsoDate,
} from "./formatters";
import { getBillingMessages } from "./messages";

type EntryTypeFilter = "all" | "reserve" | "settle" | "release";

export function BillingPage() {
  const { locale } = useI18n();
  const { session } = useAuth();
  const m = getBillingMessages(locale);
  const activeTenantId = session?.active_tenant.tenant_id ?? null;
  const tenantId = activeTenantId ?? "";

  const [monthFilter, setMonthFilter] = useState("");
  const [entryTypeFilter, setEntryTypeFilter] = useState<EntryTypeFilter>("all");
  const [projectFilter, setProjectFilter] = useState("");

  const segAvailRef = useRef<HTMLDivElement>(null);
  const segReservedRef = useRef<HTMLDivElement>(null);
  const segReconRef = useRef<HTMLDivElement>(null);

  const balanceQuery = useQuery({
    queryKey: ["studio", "billing", tenantId, "balance"],
    queryFn: ({ signal }) => billingApi.getBalance({ signal }),
    enabled: Boolean(activeTenantId),
    retry: false,
  });

  const metadataQuery = useQuery({
    queryKey: ["studio", "system", "metadata"],
    queryFn: ({ signal }) => systemApi.getMetadata({ signal }),
    enabled: Boolean(activeTenantId),
    staleTime: 60_000,
    retry: false,
  });

  const usageQuery = useInfiniteQuery({
    queryKey: ["studio", "billing", tenantId, "projects-usage", monthFilter],
    initialPageParam: undefined as string | undefined,
    queryFn: ({ pageParam, signal }) =>
      billingApi.getProjectsUsage(
        {
          cursor: pageParam,
          limit: 20,
          month: monthFilter || undefined,
        },
        { signal },
      ),
    enabled: Boolean(activeTenantId),
    getNextPageParam: (lastPage) =>
      lastPage.has_more ? lastPage.next_cursor ?? undefined : undefined,
    retry: false,
  });

  const ledgerQuery = useInfiniteQuery({
    queryKey: [
      "studio",
      "billing",
      tenantId,
      "ledger",
      { entryTypeFilter, projectFilter },
    ],
    initialPageParam: undefined as string | undefined,
    queryFn: ({ pageParam, signal }) =>
      billingApi.getLedger(
        {
          cursor: pageParam,
          limit: 20,
          entry_type: entryTypeFilter === "all" ? undefined : entryTypeFilter,
          project_id: projectFilter || undefined,
        },
        { signal },
      ),
    enabled: Boolean(activeTenantId),
    getNextPageParam: (lastPage) =>
      lastPage.has_more ? lastPage.next_cursor ?? undefined : undefined,
    retry: false,
  });

  const allUsage = useMemo(
    () => usageQuery.data?.pages.flatMap((page) => page.items) ?? [],
    [usageQuery.data],
  );
  const filteredUsage = useMemo(() => {
    if (!monthFilter) return allUsage;
    return allUsage.filter((item) => item.last_entry_at?.startsWith(monthFilter));
  }, [allUsage, monthFilter]);

  const allLedger = useMemo(
    () => ledgerQuery.data?.pages.flatMap((page) => page.items) ?? [],
    [ledgerQuery.data],
  );
  const filteredLedger = useMemo(() => {
    return allLedger.filter((entry) => {
      if (entryTypeFilter !== "all" && entry.entry_type !== entryTypeFilter) return false;
      if (projectFilter && entry.project_id !== projectFilter) return false;
      return true;
    });
  }, [allLedger, entryTypeFilter, projectFilter]);

  const monthOptions = useMemo(
    () => [
      { value: "", label: m.usageMonthAll },
      ...buildRecentMonths(6).map((month) => ({ value: month, label: month })),
    ],
    [m.usageMonthAll],
  );

  const projectOptions = useMemo(() => {
    const map = new Map<string, string>();
    for (const u of allUsage) map.set(u.project_id, u.project_title);
    for (const e of allLedger) {
      if (e.project_id && e.project_title && !map.has(e.project_id)) {
        map.set(e.project_id, e.project_title);
      }
    }
    return [
      { value: "", label: m.ledgerProjectAll },
      ...[...map.entries()].map(([value, label]) => ({ value, label })),
    ];
  }, [allUsage, allLedger, m.ledgerProjectAll]);

  const balance = balanceQuery.data;
  const totalDist =
    balance != null
      ? Math.max(0, balance.available_credits) +
        Math.max(0, balance.reserved_credits) +
        Math.max(0, balance.reconciling_credits)
      : 0;
  const availPct = totalDist > 0 ? Math.round((Math.max(0, balance?.available_credits ?? 0) / totalDist) * 100) : 0;
  const reservedPct = totalDist > 0 ? Math.round((Math.max(0, balance?.reserved_credits ?? 0) / totalDist) * 100) : 0;
  const reconPct = totalDist > 0 ? Math.max(0, 100 - availPct - reservedPct) : 0;

  useLayoutEffect(() => {
    segAvailRef.current?.style.setProperty("--studio-progress", `${availPct}%`);
    segReservedRef.current?.style.setProperty("--studio-progress", `${reservedPct}%`);
    segReconRef.current?.style.setProperty("--studio-progress", `${reconPct}%`);
  }, [availPct, reservedPct, reconPct]);

  const manageUrlCandidate =
    balance?.manage_url ?? metadataQuery.data?.links.billing_manage_url ?? null;
  const manageUrl = isSafeExternalUrl(manageUrlCandidate) ? manageUrlCandidate : null;

  const isForbidden =
    (balanceQuery.error instanceof ApiProblem && balanceQuery.error.problem.status === 403) ||
    (usageQuery.error instanceof ApiProblem && usageQuery.error.problem.status === 403) ||
    (ledgerQuery.error instanceof ApiProblem && ledgerQuery.error.problem.status === 403);

  const usageColumns = useMemo<DataTableColumn<ProjectCreditUsageItem>[]>(
    () => [
      {
        key: "project",
        header: m.usageColProject,
        render: (row) => (
          <Link
            to={`/projects/${encodeURIComponent(row.project_id)}`}
            className="text-label font-semibold text-primary no-underline hover:text-primary-hover focus-visible:rounded-xs focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-primary"
          >
            {row.project_title}
          </Link>
        ),
      },
      {
        key: "settled",
        header: m.usageColSettled,
        numeric: true,
        render: (row) => (
          <span className="tabular-nums text-on-surface">
            {formatCredits(row.credits_settled, locale)}
          </span>
        ),
      },
      {
        key: "reserved",
        header: m.usageColReserved,
        numeric: true,
        render: (row) => (
          <span className="tabular-nums text-on-surface-body">
            {formatCredits(row.credits_reserved, locale)}
          </span>
        ),
      },
      {
        key: "released",
        header: m.usageColReleased,
        numeric: true,
        render: (row) => (
          <span className="tabular-nums text-on-surface-body">
            {formatCredits(row.credits_released, locale)}
          </span>
        ),
      },
      {
        key: "pricing",
        header: m.usageColPriceCard,
        render: (row) => (
          <div className="flex flex-wrap items-center gap-xs">
            {row.is_legacy_unpriced ? (
              <NeutralBadge>{m.usageLegacyBadge}</NeutralBadge>
            ) : row.provisional ? (
              <StatusBadge variant="provisional">{m.usageProvisionalBadge}</StatusBadge>
            ) : (
              <StatusBadge variant="success">{m.usageFormalBadge}</StatusBadge>
            )}
            {row.price_card_version ? (
              <span className="text-caption text-on-surface-muted tabular-nums">
                {row.price_card_version}
              </span>
            ) : null}
          </div>
        ),
      },
      {
        key: "updated",
        header: m.usageColUpdated,
        numeric: true,
        render: (row) => (
          <span className="text-caption text-on-surface-muted tabular-nums">
            {formatIsoDate(row.last_entry_at)}
          </span>
        ),
      },
    ],
    [locale, m],
  );

  const ledgerColumns = useMemo<DataTableColumn<CreditLedgerEntryItem>[]>(
    () => [
      {
        key: "date",
        header: m.ledgerColDate,
        render: (row) => (
          <span className="text-caption whitespace-nowrap text-on-surface-body tabular-nums">
            {formatIsoDate(row.created_at)}
          </span>
        ),
      },
      {
        key: "project",
        header: m.ledgerColProject,
        render: (row) =>
          row.project_id && row.project_title ? (
            <Link
              to={`/projects/${encodeURIComponent(row.project_id)}`}
              className="text-label-sm font-semibold text-primary no-underline hover:text-primary-hover"
            >
              {row.project_title}
            </Link>
          ) : (
            <span className="text-body-sm text-on-surface-body">{m.ledgerNoProject}</span>
          ),
      },
      {
        key: "type",
        header: m.ledgerColType,
        render: (row) => {
          const info = describeLedgerEntry(row, m);
          if (info.badgeVariant === "risk") return <RiskBadge>{info.badgeLabel}</RiskBadge>;
          if (info.badgeVariant === "success") {
            return <StatusBadge variant="success">{info.badgeLabel}</StatusBadge>;
          }
          return <NeutralBadge>{info.badgeLabel}</NeutralBadge>;
        },
      },
      {
        key: "credits",
        header: m.ledgerColCredits,
        numeric: true,
        render: (row) => (
          <span className="font-semibold text-on-surface tabular-nums">
            {formatCredits(row.credits, locale)}
          </span>
        ),
      },
      {
        key: "price",
        header: m.ledgerColPrice,
        render: (row) => (
          <div className="flex flex-wrap items-center gap-xs">
            {row.provisional ? (
              <StatusBadge variant="provisional">{m.usageProvisionalBadge}</StatusBadge>
            ) : (
              <StatusBadge variant="success">{m.usageFormalBadge}</StatusBadge>
            )}
            <span className="text-caption text-on-surface-muted tabular-nums">
              {row.price_card_version}
            </span>
          </div>
        ),
      },
      {
        key: "detail",
        header: m.ledgerColDetail,
        render: (row) => (
          <span className="text-body-sm text-on-surface-body">
            {describeLedgerEntry(row, m).description}
          </span>
        ),
      },
    ],
    [locale, m],
  );

  if (isForbidden) {
    return (
      <div className="flex flex-col gap-lg">
        <header>
          <h1 className="m-0 text-page-title text-on-surface">{m.title}</h1>
        </header>
        <Card>
          <EmptyStateBlock
            icon={ShieldAlert}
            title={m.forbiddenTitle}
            description={m.forbiddenDescription}
            actionSlot={
              <Link
                to="/create"
                className="studio-transition-fast inline-flex h-btn-height items-center rounded-sm bg-primary px-md text-label text-on-primary no-underline hover:bg-primary-hover"
              >
                {m.backToCreate}
              </Link>
            }
          />
        </Card>
      </div>
    );
  }

  return (
    <div className="flex flex-col gap-lg">
      <header className="flex flex-wrap items-start justify-between gap-md">
        <div className="flex flex-col gap-xs">
          <h1 className="m-0 text-page-title text-on-surface">{m.title}</h1>
          <p className="m-0 text-body-sm text-on-surface-muted">{m.subtitle}</p>
        </div>
        <div className="flex flex-wrap items-center gap-sm">
          {manageUrl ? (
            <a
              href={manageUrl}
              target="_blank"
              rel="noopener noreferrer"
              className="studio-transition-fast inline-flex h-btn-height items-center gap-sm rounded-sm border border-border-strong bg-surface px-md text-label text-on-surface no-underline hover:border-primary hover:text-primary focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-primary"
            >
              <span>{m.manageLinkLabel}</span>
              <ExternalLink className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
            </a>
          ) : (
            <span className="text-caption text-on-surface-muted">{m.manageLinkUnconfigured}</span>
          )}
        </div>
      </header>

      <SurfaceWell className="flex flex-wrap items-center gap-sm text-body-sm text-on-surface-body">
        <Info className="h-4 w-4 shrink-0 text-primary" aria-hidden="true" />
        <span>{m.unitNote}</span>
        {locale === "zh-CN" && balance?.unit_note ? (
          <NeutralBadge>{balance.unit_note}</NeutralBadge>
        ) : null}
      </SurfaceWell>

      {/* Top 3 equal-height KPI cards */}
      {!activeTenantId || balanceQuery.isLoading ? (
        <div className="grid grid-cols-1 gap-card-gap md:grid-cols-3">
          <SkeletonCard variant="list" />
          <SkeletonCard variant="list" />
          <SkeletonCard variant="list" />
        </div>
      ) : (
        <div className="grid grid-cols-1 gap-card-gap md:grid-cols-3">
          <Card data-testid="balance-available-card" className="flex flex-col justify-between gap-sm">
            <div className="flex items-center justify-between gap-sm">
              <span className="text-label text-on-surface-body">{m.availableCardTitle}</span>
              <Wallet className="h-4 w-4 shrink-0 text-primary" aria-hidden="true" />
            </div>
            {balanceQuery.isError || !balance ? (
              <div className="flex flex-col gap-sm">
                <p className="m-0 text-card-title text-risk">{m.balanceErrorValue}</p>
                <p className="m-0 text-caption text-on-surface-muted">{m.balanceErrorNote}</p>
                <div>
                  <SecondaryButton
                    size="sm"
                    variant="destructive"
                    onClick={() => void balanceQuery.refetch()}
                  >
                    {m.retry}
                  </SecondaryButton>
                </div>
              </div>
            ) : (
              <>
                <div className="flex items-baseline gap-xs">
                  <span className="text-kpi-xl text-on-surface tabular-nums">
                    {formatCredits(balance.available_credits, locale)}
                  </span>
                  <span className="text-label-sm text-on-surface-muted">
                    {formatCreditsUnit(locale, balance.available_credits)}
                  </span>
                </div>
                <p className="m-0 text-caption text-on-surface-muted">
                  {m.availableCardHint} {m.updatedLabel} {formatIsoDate(balance.updated_at)}
                </p>
              </>
            )}
          </Card>

          <Card data-testid="balance-reserved-card" className="flex flex-col justify-between gap-sm">
            <span className="text-label text-on-surface-body">{m.reservedCardTitle}</span>
            {balanceQuery.isError || !balance ? (
              <p className="m-0 text-card-title text-on-surface-muted">{m.balanceErrorValue}</p>
            ) : (
              <>
                <div className="flex items-baseline gap-xs">
                  <span className="text-kpi-xl text-on-surface tabular-nums">
                    {formatCredits(balance.reserved_credits, locale)}
                  </span>
                  <span className="text-label-sm text-on-surface-muted">
                    {formatCreditsUnit(locale, balance.reserved_credits)}
                  </span>
                </div>
                <p className="m-0 text-caption text-on-surface-muted">
                  {balance.reserved_credits > 0 ? m.reservedCardHint : m.reservedCardIdle}
                </p>
              </>
            )}
          </Card>

          <Card
            data-testid="balance-reconciling-card"
            className="flex flex-col justify-between gap-sm"
          >
            <div className="flex items-center justify-between gap-sm">
              <span className="text-label text-on-surface-body">{m.reconcilingCardTitle}</span>
              {balance && balance.reconciling_credits > 0 ? (
                <RiskBadge>{m.reconcilingBadge}</RiskBadge>
              ) : null}
            </div>
            {balanceQuery.isError || !balance ? (
              <p className="m-0 text-card-title text-on-surface-muted">{m.balanceErrorValue}</p>
            ) : (
              <>
                <div className="flex items-baseline gap-xs">
                  <span className="text-kpi-xl text-on-surface tabular-nums">
                    {formatCredits(balance.reconciling_credits, locale)}
                  </span>
                  <span className="text-label-sm text-on-surface-muted">
                    {formatCreditsUnit(locale, balance.reconciling_credits)}
                  </span>
                </div>
                <p className="m-0 text-caption text-on-surface-muted">
                  {balance.reconciling_credits > 0
                    ? m.reconcilingExplanation
                    : m.reconcilingCardIdle}
                </p>
              </>
            )}
          </Card>
        </div>
      )}

      {/* Cool-tone 3-shade horizontal distribution bar (no coral for categories) */}
      <Card>
        <CardHeader>
          <CardTitle>{m.distributionTitle}</CardTitle>
          <span className="text-caption text-on-surface-muted">{m.distributionCaption}</span>
        </CardHeader>
        <CardContent className="flex flex-col gap-md">
          {balance && totalDist > 0 ? (
            <>
              <div
                role="img"
                aria-label={m.distributionCaption}
                className="flex h-bar-height w-full overflow-hidden rounded-full bg-surface-soft"
              >
                <div ref={segAvailRef} className="studio-progress-fill h-full bg-ch-review" />
                <div ref={segReservedRef} className="studio-progress-fill h-full bg-ch-social" />
                <div ref={segReconRef} className="studio-progress-fill h-full bg-ch-ticket" />
              </div>
              <div className="flex flex-wrap items-center gap-lg text-caption text-on-surface-body">
                <span className="inline-flex items-center gap-xs tabular-nums">
                  <span className="inline-block h-2.5 w-2.5 rounded-full bg-ch-review" aria-hidden="true" />
                  {m.distributionAvailable} {formatCredits(balance.available_credits, locale)} ({availPct}%)
                </span>
                <span className="inline-flex items-center gap-xs tabular-nums">
                  <span className="inline-block h-2.5 w-2.5 rounded-full bg-ch-social" aria-hidden="true" />
                  {m.distributionReserved} {formatCredits(balance.reserved_credits, locale)} ({reservedPct}%)
                </span>
                <span className="inline-flex items-center gap-xs tabular-nums">
                  <span className="inline-block h-2.5 w-2.5 rounded-full bg-ch-ticket" aria-hidden="true" />
                  {m.distributionOther} {formatCredits(balance.reconciling_credits, locale)} ({reconPct}%)
                </span>
              </div>
            </>
          ) : (
            <p className="m-0 text-body-sm text-on-surface-muted">{m.distributionEmpty}</p>
          )}
        </CardContent>
      </Card>

      {/* Per-project usage */}
      <Card>
        <CardHeader>
          <CardTitle>{m.usageSectionTitle}</CardTitle>
          <CustomSelect
            ariaLabel={m.usageMonthLabel}
            options={monthOptions}
            value={monthFilter}
            onChange={setMonthFilter}
          />
        </CardHeader>
        <CardContent className="flex flex-col gap-md">
          {usageQuery.isError ? (
            <div
              role="alert"
              className="flex flex-wrap items-center justify-between gap-sm rounded-lg border border-risk-line bg-risk-soft px-md py-sm text-body-sm text-risk"
            >
              <span className="inline-flex items-center gap-sm">
                <AlertCircle className="h-4 w-4 shrink-0" aria-hidden="true" />
                <span>{m.usageError}</span>
              </span>
              <SecondaryButton
                size="sm"
                variant="destructive"
                onClick={() => void usageQuery.refetch()}
              >
                {m.retry}
              </SecondaryButton>
            </div>
          ) : (
            <DataTable
              columns={usageColumns}
              rows={filteredUsage}
              getRowKey={(row) => row.project_id}
              caption={m.usageTableCaption}
              loading={!activeTenantId || usageQuery.isLoading}
              emptyTitle={m.usageEmptyTitle}
              emptyDescription={m.usageEmptyDescription}
            />
          )}

          {usageQuery.hasNextPage ? (
            <div className="flex justify-center">
              <SecondaryButton
                size="sm"
                onClick={() => void usageQuery.fetchNextPage()}
                disabled={usageQuery.isFetchingNextPage}
              >
                {usageQuery.isFetchingNextPage ? m.loadingMore : m.usageLoadMore}
              </SecondaryButton>
            </div>
          ) : null}
        </CardContent>
      </Card>

      {/* Ledger entries */}
      <Card>
        <CardHeader>
          <CardTitle>{m.ledgerSectionTitle}</CardTitle>
          <div className="flex flex-wrap items-center gap-sm">
            <div className="max-w-full overflow-x-auto">
              <SegmentedControl<EntryTypeFilter>
                ariaLabel={m.ledgerTypeGroupLabel}
                value={entryTypeFilter}
                onChange={setEntryTypeFilter}
                options={[
                  { value: "all", label: m.ledgerTypeAll },
                  { value: "reserve", label: m.ledgerTypeReserve },
                  { value: "settle", label: m.ledgerTypeSettle },
                  { value: "release", label: m.ledgerTypeRelease },
                ]}
              />
            </div>
            <CustomSelect
              ariaLabel={m.ledgerProjectLabel}
              options={projectOptions}
              value={projectFilter}
              onChange={setProjectFilter}
            />
          </div>
        </CardHeader>
        <CardContent className="flex flex-col gap-md">
          <SurfaceWell className="flex flex-col gap-xs text-caption text-on-surface-body">
            <span className="font-semibold text-on-surface">{m.ledgerTypesLegendTitle}</span>
            <span>{m.ledgerLegendReserve}</span>
            <span>{m.ledgerLegendSettle}</span>
            <span>{m.ledgerLegendRelease}</span>
            <span>{m.ledgerLegendReconcile}</span>
          </SurfaceWell>

          {ledgerQuery.isError ? (
            <div
              role="alert"
              className="flex flex-wrap items-center justify-between gap-sm rounded-lg border border-risk-line bg-risk-soft px-md py-sm text-body-sm text-risk"
            >
              <span className="inline-flex items-center gap-sm">
                <AlertCircle className="h-4 w-4 shrink-0" aria-hidden="true" />
                <span>{m.ledgerError}</span>
              </span>
              <SecondaryButton
                size="sm"
                variant="destructive"
                onClick={() => void ledgerQuery.refetch()}
              >
                {m.retry}
              </SecondaryButton>
            </div>
          ) : (
            <DataTable
              columns={ledgerColumns}
              rows={filteredLedger}
              getRowKey={(row) => row.id}
              caption={m.ledgerTableCaption}
              loading={!activeTenantId || ledgerQuery.isLoading}
              emptyTitle={m.ledgerEmptyTitle}
              emptyDescription={m.ledgerEmptyDescription}
            />
          )}

          {ledgerQuery.hasNextPage ? (
            <div className="flex justify-center">
              <SecondaryButton
                size="sm"
                onClick={() => void ledgerQuery.fetchNextPage()}
                disabled={ledgerQuery.isFetchingNextPage}
              >
                {ledgerQuery.isFetchingNextPage ? m.loadingMore : m.ledgerLoadMore}
              </SecondaryButton>
            </div>
          ) : null}
        </CardContent>
      </Card>
    </div>
  );
}

export default BillingPage;
