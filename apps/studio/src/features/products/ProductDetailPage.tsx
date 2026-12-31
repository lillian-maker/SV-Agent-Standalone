import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { AlertCircle, ArrowLeft, ArrowRight, Check, Lock, Plus, RefreshCw, Sparkles, X } from "lucide-react";
import { lazy, Suspense, useEffect, useMemo, useRef, useState } from "react";
import { Link, useLocation, useNavigate, useParams, useSearchParams } from "react-router-dom";

import { ApiProblem } from "../../api/client";
import { studioApi } from "../../api/studio";
import type { FactStatus, StudioProductDetailOutput } from "../../api/types";
import { NeutralBadge } from "../../components/ui/Badge";
import { PrimaryButton, SecondaryButton } from "../../components/ui/Button";
import { Card, CardContent, CardHeader, CardTitle } from "../../components/ui/Card";
import { ConfirmDialog } from "../../components/ui/ConfirmDialog";
import { CustomCheckbox, type CheckboxState } from "../../components/ui/CustomCheckbox";
import { CustomSelect } from "../../components/ui/CustomSelect";
import { EmptyStateBlock } from "../../components/ui/EmptyStateBlock";
import { SegmentedControl } from "../../components/ui/SegmentedControl";
import { SkeletonCard } from "../../components/ui/SkeletonCard";
import { StickyBar } from "../../components/ui/StickyBar";
import { SurfaceWell } from "../../components/ui/SurfaceWell";
import { Textarea, TextInput } from "../../components/ui/TextField";
import { SafeThumbnail } from "../create/components/SafeThumbnail";
import { generateClientId } from "../operationRecovery";
import { pluralEn } from "../shared/pluralize";
import {
  batchUpdateProductFactStatus,
  createProductFact,
  getStudioProduct,
  transitionProductFact,
} from "./api";
import { SellingPointRow, type StudioFactItem } from "./components/SellingPointRow";
import { formatProductsDate, useProductsMessages } from "./messages";

const LazyFactTranslationsTab = lazy(() =>
  import("../locales/components/FactTranslationsTab").then((mod) => ({
    default: mod.FactTranslationsTab,
  })),
);

type FactFilter = "all" | FactStatus;

interface PendingDialogState {
  kind: "single_reject" | "batch";
  targetStatus: FactStatus;
  factIds: string[];
  impactedProjects: Array<{ project_id: string; title: string }>;
  impactedExtraCount: number;
}

const MAX_DISPLAYED_PROJECTS = 5;

function collectImpactedProjects(facts: StudioFactItem[]): {
  projects: Array<{ project_id: string; title: string }>;
  extraCount: number;
} {
  const seen = new Map<string, string>();
  let totalReported = 0;
  for (const fact of facts) {
    const refs = fact.referenced_projects ?? [];
    for (const ref of refs) {
      if (!seen.has(ref.project_id)) {
        seen.set(ref.project_id, ref.title);
      }
    }
    const count = fact.referenced_project_count ?? refs.length;
    totalReported = Math.max(totalReported, seen.size, count);
  }
  const all = [...seen.entries()].map(([project_id, title]) => ({ project_id, title }));
  const shown = all.slice(0, MAX_DISPLAYED_PROJECTS);
  const extraCount = Math.max(0, totalReported - shown.length, all.length - shown.length);
  return { projects: shown, extraCount };
}

export function ProductDetailPage() {
  const { productId = "" } = useParams();
  const location = useLocation();
  const navigate = useNavigate();
  const [searchParams, setSearchParams] = useSearchParams();
  const queryClient = useQueryClient();
  const { locale, t, formatCount } = useProductsMessages();

  const routerState = (location.state ?? null) as {
    fromProjectId?: string | null;
    fastModePaused?: boolean;
  } | null;
  const fromProjectId = routerState?.fromProjectId ?? searchParams.get("projectId");
  const fastModePaused = routerState?.fastModePaused === true;

  const [statusFilter, setStatusFilter] = useState<FactFilter>("all");
  // Hard rule: proposed facts MUST default unchecked — never auto-select pending facts.
  const [selectedIds, setSelectedIds] = useState<Set<string>>(() => new Set());
  const [pendingDialog, setPendingDialog] = useState<PendingDialogState | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [errorBanner, setErrorBanner] = useState<{ message: string; isConflict: boolean } | null>(
    null,
  );

  // Add selling point form state
  const [claimType, setClaimType] = useState("feature");
  const [claimText, setClaimText] = useState("");
  const [evidenceText, setEvidenceText] = useState("");
  const [addFactError, setAddFactError] = useState<string | null>(null);
  const [addFactSuccess, setAddFactSuccess] = useState<string | null>(null);
  const [generateDialogOpen, setGenerateDialogOpen] = useState(false);
  const [genDuration, setGenDuration] = useState<"15" | "30">("15");
  const [genAspect, setGenAspect] = useState<"9:16" | "16:9" | "1:1">("9:16");
  const [generateError, setGenerateError] = useState<string | null>(null);

  const detailQueryKey = ["studio", "products", "detail", productId] as const;

  const metadataQuery = useQuery({
    queryKey: ["studio", "metadata"],
    queryFn: ({ signal }) => studioApi.getMetadata({ signal }),
    staleTime: 5 * 60_000,
  });
  const avatarEnabled = metadataQuery.data?.feature_flags?.avatar_dubbing === true;
  const activeTab: "facts" | "translations" =
    avatarEnabled && searchParams.get("tab") === "translations" ? "translations" : "facts";

  const detailQuery = useQuery<StudioProductDetailOutput>({
    queryKey: detailQueryKey,
    queryFn: ({ signal }) => getStudioProduct(productId, { signal }),
    enabled: Boolean(productId),
    staleTime: 10_000,
  });

  const highlightedFactId = useMemo(() => {
    const hash = location.hash || "";
    const match = hash.match(/^#fact-(.+)$/);
    return match ? decodeURIComponent(match[1]) : null;
  }, [location.hash]);

  const highlightedRowRef = useRef<HTMLDivElement | null>(null);
  useEffect(() => {
    if (!highlightedFactId || !detailQuery.data || !highlightedRowRef.current) return;
    const reducedMotion =
      typeof window.matchMedia === "function" &&
      window.matchMedia("(prefers-reduced-motion: reduce)").matches;
    highlightedRowRef.current.scrollIntoView?.({
      behavior: reducedMotion ? "auto" : "smooth",
      block: "center",
    });
    highlightedRowRef.current.focus();
  }, [highlightedFactId, detailQuery.data]);

  const allFacts = useMemo(() => detailQuery.data?.facts ?? [], [detailQuery.data?.facts]);
  const confirmedEligibleCount = useMemo(
    () =>
      allFacts.filter(
        (fact) =>
          (fact.status === "confirmed" || fact.status === "locked") &&
          fact.claim_type !== "promotion",
      ).length,
    [allFacts],
  );
  const mapStoryboardErrorCode = (code: string | undefined): string => {
    switch (code) {
      case "FACTS_NOT_READY":
        return t("generateStoryboardErrFactsNotReady");
      case "QUOTA_DAILY_CREDITS_EXCEEDED":
        return t("generateStoryboardErrQuotaDaily");
      case "QUOTA_MONTHLY_CREDITS_EXCEEDED":
        return t("generateStoryboardErrQuotaMonthly");
      case "QUOTA_SINGLE_RUN_CREDITS_EXCEEDED":
        return t("generateStoryboardErrQuotaSingle");
      case "STUDIO_RATE_LIMITED":
        return t("generateStoryboardErrRateLimited");
      case "DRAFT_PROJECT_ALREADY_PROMOTED":
        return t("generateStoryboardErrPromoted");
      case "PROJECT_CANCELLED":
      case "PROJECT_ARCHIVED":
        return t("generateStoryboardErrInactive");
      default:
        return t("generateStoryboardErrGeneric");
    }
  };
  const generateStoryboardMutation = useMutation({
    mutationFn: (input: {
      projectId: string | null;
      durationSeconds: 15 | 30;
      aspectRatio: "9:16" | "16:9" | "1:1";
    }) =>
      studioApi.createStoryboardGeneration(
        {
          product_id: productId,
          project_id: input.projectId,
          target_duration_seconds: input.durationSeconds,
          aspect_ratio: input.aspectRatio,
          language: locale === "en-US" ? "en" : "zh-CN",
        },
        {
          idempotencyKey: `sb-gen-${productId}-${generateClientId()}`,
        },
      ),
    onMutate: () => {
      setGenerateError(null);
    },
    onSuccess: (res) => {
      setGenerateDialogOpen(false);
      void queryClient.invalidateQueries({ queryKey: ["studio", "project", res.project_id] });
      navigate(`/projects/${res.project_id}`);
    },
    onError: (err) => {
      if (err instanceof ApiProblem) {
        if (
          err.problem.code === "DRAFT_PROJECT_ALREADY_PROMOTED" &&
          err.problem.promoted_to_project_id
        ) {
          setGenerateDialogOpen(false);
          navigate(`/projects/${err.problem.promoted_to_project_id}`, { replace: true });
          return;
        }
        setGenerateError(mapStoryboardErrorCode(err.problem.code));
        return;
      }
      setGenerateError(t("generateStoryboardErrGeneric"));
    },
  });
  const handleStartGenerateClick = () => {
    if (confirmedEligibleCount === 0 || generateStoryboardMutation.isPending) return;
    if (fromProjectId) {
      generateStoryboardMutation.mutate({
        projectId: fromProjectId,
        durationSeconds: 15,
        aspectRatio: "9:16",
      });
      return;
    }
    setGenerateError(null);
    setGenerateDialogOpen(true);
  };
  const visibleFacts = useMemo(() => {
    if (statusFilter === "all") return allFacts;
    return allFacts.filter((fact) => fact.status === statusFilter);
  }, [allFacts, statusFilter]);

  const selectableVisibleFacts = useMemo(
    () => visibleFacts.filter((fact) => fact.status !== "locked"),
    [visibleFacts],
  );
  const selectedVisibleIds = useMemo(
    () => selectableVisibleFacts.filter((fact) => selectedIds.has(fact.id)).map((fact) => fact.id),
    [selectableVisibleFacts, selectedIds],
  );

  const selectAllState: CheckboxState =
    selectableVisibleFacts.length === 0 || selectedVisibleIds.length === 0
      ? false
      : selectedVisibleIds.length === selectableVisibleFacts.length
        ? true
        : "indeterminate";

  const handleToggleSelectAllVisible = (checked: boolean) => {
    setSelectedIds((prev) => {
      const next = new Set(prev);
      for (const fact of selectableVisibleFacts) {
        if (checked) {
          next.add(fact.id);
        } else {
          next.delete(fact.id);
        }
      }
      return next;
    });
  };

  const handleToggleRow = (factId: string, checked: boolean) => {
    setSelectedIds((prev) => {
      const next = new Set(prev);
      if (checked) next.add(factId);
      else next.delete(factId);
      return next;
    });
  };

  const singleTransitionMutation = useMutation({
    mutationFn: ({ factId, status }: { factId: string; status: FactStatus }) =>
      transitionProductFact(productId, factId, status),
    onMutate: async ({ factId, status }) => {
      setErrorBanner(null);
      setNotice(null);
      await queryClient.cancelQueries({ queryKey: detailQueryKey });
      const previous = queryClient.getQueryData<StudioProductDetailOutput>(detailQueryKey);
      if (previous) {
        queryClient.setQueryData<StudioProductDetailOutput>(detailQueryKey, {
          ...previous,
          facts: previous.facts.map((fact) =>
            fact.id === factId ? { ...fact, status } : fact,
          ),
        });
      }
      return { previous };
    },
    onSuccess: (updated) => {
      setNotice(t("actionUpdatedNotice"));
      setSelectedIds((prev) => {
        const next = new Set(prev);
        if (updated.status === "locked") next.delete(updated.id);
        return next;
      });
      void queryClient.invalidateQueries({ queryKey: detailQueryKey });
      void queryClient.invalidateQueries({ queryKey: ["studio", "products", "list"] });
    },
    onError: (err, _vars, context) => {
      if (context?.previous) {
        queryClient.setQueryData(detailQueryKey, context.previous);
      }
      const isConflict = err instanceof ApiProblem && err.problem.status === 409;
      const detail = err instanceof ApiProblem ? err.problem.detail : t("errorFallback");
      setErrorBanner({
        message: t("actionRollbackError", { detail }),
        isConflict,
      });
    },
  });

  const batchMutation = useMutation({
    mutationFn: ({ factIds, status }: { factIds: string[]; status: FactStatus }) =>
      batchUpdateProductFactStatus(productId, factIds, status),
    onMutate: async ({ factIds, status }) => {
      setErrorBanner(null);
      setNotice(null);
      await queryClient.cancelQueries({ queryKey: detailQueryKey });
      const previous = queryClient.getQueryData<StudioProductDetailOutput>(detailQueryKey);
      const idSet = new Set(factIds);
      if (previous) {
        queryClient.setQueryData<StudioProductDetailOutput>(detailQueryKey, {
          ...previous,
          facts: previous.facts.map((fact) =>
            idSet.has(fact.id) ? { ...fact, status } : fact,
          ),
        });
      }
      return { previous };
    },
    onSuccess: (result, vars) => {
      setSelectedIds((prev) => {
        const next = new Set(prev);
        for (const id of vars.factIds) next.delete(id);
        return next;
      });
      const impactedCount = result.impacted_project_ids.length;
      setNotice(
        impactedCount > 0
          ? t("batchUpdatedImpactedNotice", {
              n: formatCount(result.updated_count),
              pointWord: pluralEn(result.updated_count, "selling point"),
              m: formatCount(impactedCount),
              projectWord: pluralEn(impactedCount, "project"),
            })
          : t("batchUpdatedNotice", {
              n: formatCount(result.updated_count),
              pointWord: pluralEn(result.updated_count, "selling point"),
            }),
      );
      void queryClient.invalidateQueries({ queryKey: detailQueryKey });
      void queryClient.invalidateQueries({ queryKey: ["studio", "products", "list"] });
    },
    onError: (err, _vars, context) => {
      if (context?.previous) {
        queryClient.setQueryData(detailQueryKey, context.previous);
      }
      const isConflict = err instanceof ApiProblem && err.problem.status === 409;
      const detail = err instanceof ApiProblem ? err.problem.detail : t("errorFallback");
      setErrorBanner({
        message: t("actionRollbackError", { detail }),
        isConflict,
      });
    },
  });

  const addFactMutation = useMutation({
    mutationFn: () =>
      createProductFact(productId, {
        claim_type: claimType,
        claim: claimText.trim(),
        value: {},
        evidence_excerpt: evidenceText.trim(),
      }),
    onSuccess: () => {
      setClaimText("");
      setEvidenceText("");
      setAddFactError(null);
      setAddFactSuccess(t("addFactSuccess"));
      void queryClient.invalidateQueries({ queryKey: detailQueryKey });
      void queryClient.invalidateQueries({ queryKey: ["studio", "products", "list"] });
    },
    onError: (err) => {
      setAddFactSuccess(null);
      setAddFactError(
        t("addFactError", {
          detail: err instanceof ApiProblem ? err.problem.detail : t("errorFallback"),
        }),
      );
    },
  });

  const handleRequestSingleTransition = (fact: StudioFactItem, nextStatus: FactStatus) => {
    const refCount = fact.referenced_project_count ?? fact.referenced_projects?.length ?? 0;
    if (nextStatus === "rejected" && refCount > 0) {
      const { projects, extraCount } = collectImpactedProjects([fact]);
      setPendingDialog({
        kind: "single_reject",
        targetStatus: "rejected",
        factIds: [fact.id],
        impactedProjects: projects,
        impactedExtraCount: extraCount,
      });
      return;
    }
    singleTransitionMutation.mutate({ factId: fact.id, status: nextStatus });
  };

  const handleRequestBatch = (targetStatus: FactStatus) => {
    if (selectedVisibleIds.length === 0) return;
    const selectedFacts = allFacts.filter((fact) => selectedVisibleIds.includes(fact.id));
    const { projects, extraCount } =
      targetStatus === "rejected"
        ? collectImpactedProjects(selectedFacts)
        : { projects: [], extraCount: 0 };
    setPendingDialog({
      kind: "batch",
      targetStatus,
      factIds: selectedVisibleIds,
      impactedProjects: projects,
      impactedExtraCount: extraCount,
    });
  };

  const handleDialogConfirm = () => {
    if (!pendingDialog) return;
    if (pendingDialog.kind === "single_reject") {
      singleTransitionMutation.mutate({
        factId: pendingDialog.factIds[0],
        status: pendingDialog.targetStatus,
      });
    } else {
      batchMutation.mutate({
        factIds: pendingDialog.factIds,
        status: pendingDialog.targetStatus,
      });
    }
    setPendingDialog(null);
  };

  const handleAddFactSubmit = () => {
    setAddFactError(null);
    setAddFactSuccess(null);
    if (!claimText.trim()) {
      setAddFactError(t("addFactClaimRequired"));
      return;
    }
    if (!evidenceText.trim()) {
      setAddFactError(t("addFactEvidenceRequired"));
      return;
    }
    addFactMutation.mutate();
  };

  const errorStatus = detailQuery.error instanceof ApiProblem ? detailQuery.error.problem.status : null;
  const isBusy = singleTransitionMutation.isPending || batchMutation.isPending;

  if (detailQuery.isLoading) {
    return (
      <div className="flex flex-col gap-lg" data-testid="product-detail-page">
        <SkeletonCard variant="workspace" />
        <SkeletonCard variant="table" />
      </div>
    );
  }

  if (detailQuery.isError || !detailQuery.data) {
    return (
      <div className="flex flex-col gap-lg" data-testid="product-detail-page">
        <Link
          to="/products"
          className="inline-flex w-fit items-center gap-xs text-label-sm font-semibold text-primary no-underline hover:underline"
        >
          <ArrowLeft className="h-3.5 w-3.5" aria-hidden="true" />
          <span>{t("detailBackToProducts")}</span>
        </Link>
        <Card>
          {errorStatus === 403 ? (
            <EmptyStateBlock
              icon={AlertCircle}
              title={t("forbiddenTitle")}
              description={t("forbiddenBody")}
            />
          ) : (
            <EmptyStateBlock
              icon={AlertCircle}
              title={t("detailNotFoundTitle")}
              description={
                detailQuery.error instanceof ApiProblem
                  ? detailQuery.error.problem.detail
                  : t("errorFallback")
              }
              actionLabel={t("retryBtn")}
              onAction={() => void detailQuery.refetch()}
            />
          )}
        </Card>
      </div>
    );
  }

  const product = detailQuery.data;

  return (
    <div className="flex flex-col gap-lg" data-testid="product-detail-page">
      <div aria-live="polite" className="sr-only">
        {notice ?? ""}
      </div>

      <div className="flex flex-wrap items-center justify-between gap-sm">
        <Link
          to="/products"
          className="inline-flex items-center gap-xs text-label-sm font-semibold text-primary no-underline hover:underline"
        >
          <ArrowLeft className="h-3.5 w-3.5" aria-hidden="true" />
          <span>{t("detailBackToProducts")}</span>
        </Link>

        <div className="flex flex-wrap items-center gap-sm">
          {fromProjectId ? (
            <SecondaryButton asChild size="sm">
              <Link to={`/projects/${fromProjectId}`} className="no-underline">
                <span>{t("detailBackToProject")}</span>
                <ArrowRight className="h-3.5 w-3.5" aria-hidden="true" />
              </Link>
            </SecondaryButton>
          ) : null}
          <PrimaryButton
            size="sm"
            disabled={confirmedEligibleCount === 0}
            loading={generateStoryboardMutation.isPending}
            onClick={handleStartGenerateClick}
            data-testid="btn-generate-storyboard"
          >
            <Sparkles className="h-3.5 w-3.5" aria-hidden="true" />
            <span>
              {generateStoryboardMutation.isPending
                ? t("generateStoryboardSubmitting")
                : t("generateStoryboardBtn")}
            </span>
          </PrimaryButton>
        </div>
      </div>

      {confirmedEligibleCount === 0 ? (
        <div
          role="status"
          data-testid="generate-storyboard-disabled-hint"
          className="rounded-md border border-risk-line bg-risk-soft px-md py-sm text-label-sm text-risk"
        >
          {t("generateStoryboardNeedConfirmedHint")}
        </div>
      ) : null}

      {generateError ? (
        <div
          role="alert"
          data-testid="generate-storyboard-error"
          className="rounded-md border border-risk-line bg-risk-soft px-md py-sm text-label-sm text-risk"
        >
          {generateError}
        </div>
      ) : null}

      <Card>
        <div className="flex flex-wrap items-start gap-lg">
          <SafeThumbnail
            src={product.images[0] ?? null}
            alt={product.title}
            fallbackLabel={t("thumbnailFallbackLabel")}
            className="h-24 w-24 shrink-0"
          />
          <div className="flex min-w-0 flex-1 flex-col gap-xs">
            <h1 className="m-0 text-page-title text-on-surface">{product.title}</h1>
            {product.description ? (
              <p className="m-0 text-body-sm text-on-surface-body">{product.description}</p>
            ) : null}
            <p className="m-0 text-caption text-on-surface-muted tabular-nums">
              {t("updatedAtPrefix")}
              {formatProductsDate(product.updated_at)}
            </p>
          </div>
        </div>
      </Card>

      {avatarEnabled ? (
        <SegmentedControl<"facts" | "translations">
          ariaLabel={t("detailBackToProducts")}
          value={activeTab}
          options={[
            { value: "facts", label: t("factsListHeading") },
            { value: "translations", label: t("translationsTabLabel") },
          ]}
          onChange={(next) => {
            const nextParams = new URLSearchParams(searchParams);
            if (next === "translations") nextParams.set("tab", "translations");
            else nextParams.delete("tab");
            setSearchParams(nextParams, { replace: true });
          }}
        />
      ) : null}

      {activeTab === "translations" ? (
        <Suspense fallback={<SkeletonCard variant="table" />}>
          <LazyFactTranslationsTab
            productId={productId}
            sourceClaimsById={Object.fromEntries(allFacts.map((f) => [f.id, f.claim]))}
            fromProjectId={fromProjectId}
          />
        </Suspense>
      ) : (
        <>
      {fastModePaused ? (
        <div
          role="status"
          className="rounded-lg border border-chart-steel-tertiary bg-primary-soft px-lg py-md text-label-sm text-primary"
        >
          {t("detailFastModePaused")}
        </div>
      ) : null}

      <SurfaceWell className="flex items-center gap-sm text-label-sm text-on-surface-body">
        <AlertCircle className="h-4 w-4 shrink-0 text-primary" aria-hidden="true" />
        <span>{t("detailRedlineBanner")}</span>
      </SurfaceWell>

      {notice ? (
        <div
          role="status"
          data-testid="facts-action-notice"
          className="rounded-md border border-chart-steel-tertiary bg-primary-soft px-md py-sm text-label-sm text-primary"
        >
          {notice}
        </div>
      ) : null}

      {errorBanner ? (
        <div
          role="alert"
          data-testid="facts-error-banner"
          className="flex flex-wrap items-center justify-between gap-sm rounded-md border border-risk-line bg-risk-soft px-md py-sm text-label-sm text-risk"
        >
          <div className="flex flex-col gap-xs">
            <span>{errorBanner.message}</span>
            {errorBanner.isConflict ? (
              <span className="text-caption text-on-surface-body">{t("actionConflictHint")}</span>
            ) : null}
          </div>
          {errorBanner.isConflict ? (
            <SecondaryButton size="sm" onClick={() => void detailQuery.refetch()}>
              <RefreshCw className="h-3.5 w-3.5" aria-hidden="true" />
              <span>{t("detailRefreshBtn")}</span>
            </SecondaryButton>
          ) : null}
        </div>
      ) : null}

      <StickyBar className="gap-md">
        <div className="flex flex-wrap items-center gap-md">
          <CustomCheckbox
            id="facts-select-all-visible"
            checked={selectAllState}
            onChange={handleToggleSelectAllVisible}
            disabled={selectableVisibleFacts.length === 0}
            label={t("selectAllVisibleLabel", {
              selected: formatCount(selectedVisibleIds.length),
              total: formatCount(selectableVisibleFacts.length),
            })}
          />
          <SegmentedControl<FactFilter>
            ariaLabel={t("filterGroupLabel")}
            value={statusFilter}
            onChange={(next) => setStatusFilter(next)}
            options={[
              { value: "all", label: t("filterAll") },
              { value: "proposed", label: t("filterProposed") },
              { value: "confirmed", label: t("filterConfirmed") },
              { value: "locked", label: t("filterLocked") },
              { value: "rejected", label: t("filterRejected") },
            ]}
          />
        </div>

        <div className="flex flex-wrap items-center gap-xs">
          <PrimaryButton
            size="sm"
            disabled={selectedVisibleIds.length === 0 || isBusy}
            onClick={() => handleRequestBatch("confirmed")}
          >
            <Check className="h-3.5 w-3.5" aria-hidden="true" />
            <span>{t("batchConfirmBtn")}</span>
          </PrimaryButton>
          <SecondaryButton
            size="sm"
            disabled={selectedVisibleIds.length === 0 || isBusy}
            onClick={() => handleRequestBatch("locked")}
          >
            <Lock className="h-3.5 w-3.5" aria-hidden="true" />
            <span>{t("batchLockBtn")}</span>
          </SecondaryButton>
          <SecondaryButton
            size="sm"
            variant="destructive"
            disabled={selectedVisibleIds.length === 0 || isBusy}
            onClick={() => handleRequestBatch("rejected")}
          >
            <X className="h-3.5 w-3.5" aria-hidden="true" />
            <span>{t("batchRejectBtn")}</span>
          </SecondaryButton>
        </div>
      </StickyBar>

      {visibleFacts.length === 0 ? (
        <Card>
          <EmptyStateBlock
            icon={Plus}
            title={t("detailEmptyFactsTitle")}
            description={t("detailEmptyFactsDescription")}
          />
        </Card>
      ) : (
        <section aria-label={t("factsRegionLabel")} className="flex flex-col gap-sm">
          {visibleFacts.map((fact) => {
            const isHighlighted = highlightedFactId === fact.id;
            return (
              <SellingPointRow
                key={fact.id}
                fact={fact}
                selected={selectedIds.has(fact.id)}
                highlighted={isHighlighted}
                busy={isBusy}
                rowRef={isHighlighted ? highlightedRowRef : undefined}
                onSelectChange={(checked) => handleToggleRow(fact.id, checked)}
                onRequestTransition={handleRequestSingleTransition}
              />
            );
          })}
        </section>
      )}

      <Card>
        <CardHeader>
          <CardTitle as="h2">{t("addFactTitle")}</CardTitle>
          <NeutralBadge>{t("sourceUserBadge")}</NeutralBadge>
        </CardHeader>
        <CardContent className="flex flex-col gap-md">
          <p className="m-0 text-caption text-on-surface-muted">{t("addFactHint")}</p>
          <div className="grid grid-cols-1 gap-md md:grid-cols-3">
            <div className="flex flex-col gap-1.5">
              <label htmlFor="add-fact-type" className="text-label text-on-surface-body">
                {t("addFactTypeLabel")}
              </label>
              <CustomSelect
                id="add-fact-type"
                ariaLabel={t("addFactTypeLabel")}
                value={claimType}
                onChange={setClaimType}
                options={[
                  { value: "feature", label: t("addFactTypeFeature") },
                  { value: "material", label: t("addFactTypeMaterial") },
                  { value: "specification", label: t("addFactTypeSpec") },
                  { value: "scene", label: t("addFactTypeScene") },
                ]}
              />
            </div>
            <div className="md:col-span-2">
              <TextInput
                id="add-fact-claim"
                label={t("addFactClaimLabel")}
                placeholder={t("addFactClaimPlaceholder")}
                value={claimText}
                onChange={(event) => {
                  setClaimText(event.target.value);
                  setAddFactError(null);
                }}
              />
            </div>
          </div>

          <Textarea
            id="add-fact-evidence"
            label={t("addFactEvidenceLabel")}
            placeholder={t("addFactEvidencePlaceholder")}
            value={evidenceText}
            onChange={(event) => {
              setEvidenceText(event.target.value);
              setAddFactError(null);
            }}
            rows={2}
          />

          {addFactError ? (
            <p role="alert" className="m-0 text-label-sm text-risk">
              {addFactError}
            </p>
          ) : null}
          {addFactSuccess ? (
            <p role="status" className="m-0 text-label-sm text-primary">
              {addFactSuccess}
            </p>
          ) : null}

          <div className="flex justify-end">
            <PrimaryButton
              loading={addFactMutation.isPending}
              onClick={handleAddFactSubmit}
            >
              <Plus className="h-4 w-4" aria-hidden="true" />
              <span>{t("addFactSubmitBtn")}</span>
            </PrimaryButton>
          </div>
        </CardContent>
      </Card>
        </>
      )}

      <ConfirmDialog
        open={Boolean(pendingDialog)}
        onOpenChange={(open) => {
          if (!open) setPendingDialog(null);
        }}
        variant={pendingDialog?.targetStatus === "rejected" ? "destructive" : "default"}
        title={
          pendingDialog?.kind === "single_reject"
            ? t("actionRejectDialogTitle")
            : pendingDialog?.targetStatus === "confirmed"
              ? t("batchConfirmDialogTitle")
              : pendingDialog?.targetStatus === "locked"
                ? t("batchLockDialogTitle")
                : t("batchRejectDialogTitle")
        }
        description={
          pendingDialog?.kind === "single_reject"
            ? t("actionRejectDialogDesc")
            : pendingDialog?.targetStatus === "confirmed"
              ? t("batchConfirmDialogDesc", {
                  count: formatCount(pendingDialog?.factIds.length ?? 0),
                  pointWord: pluralEn(pendingDialog?.factIds.length ?? 0, "selling point"),
                })
              : pendingDialog?.targetStatus === "locked"
                ? t("batchLockDialogDesc", {
                    count: formatCount(pendingDialog?.factIds.length ?? 0),
                    pointWord: pluralEn(pendingDialog?.factIds.length ?? 0, "selling point"),
                  })
                : t("batchRejectDialogDesc", {
                    count: formatCount(pendingDialog?.factIds.length ?? 0),
                    pointWord: pluralEn(pendingDialog?.factIds.length ?? 0, "selling point"),
                  })
        }
        confirmLabel={
          pendingDialog?.targetStatus === "confirmed"
            ? t("actionConfirm")
            : pendingDialog?.targetStatus === "locked"
              ? t("actionLock")
              : t("actionReject")
        }
        onConfirm={handleDialogConfirm}
      >
        {pendingDialog && pendingDialog.impactedProjects.length > 0 ? (
          <div className="flex flex-col gap-xs rounded-md bg-risk-soft px-md py-sm">
            <strong className="text-caption font-semibold text-risk">
              {t("batchRejectImpactedHeading")}
            </strong>
            <ul className="m-0 flex list-disc flex-col gap-xs pl-lg text-caption text-on-surface-body">
              {pendingDialog.impactedProjects.map((proj) => (
                <li key={proj.project_id}>{proj.title}</li>
              ))}
              {pendingDialog.impactedExtraCount > 0 ? (
                <li>
                  {t("referencedMoreTemplate", {
                    n: formatCount(pendingDialog.impactedExtraCount),
                    projectWord: pluralEn(pendingDialog.impactedExtraCount, "project"),
                  })}
                </li>
              ) : null}
            </ul>
          </div>
        ) : null}
      </ConfirmDialog>

      <ConfirmDialog
        open={generateDialogOpen}
        onOpenChange={(open) => {
          if (!generateStoryboardMutation.isPending) setGenerateDialogOpen(open);
        }}
        title={t("generateStoryboardDialogTitle")}
        description={t("generateStoryboardDialogDesc")}
        confirmLabel={t("generateStoryboardConfirmBtn")}
        onConfirm={() => {
          generateStoryboardMutation.mutate({
            projectId: null,
            durationSeconds: genDuration === "30" ? 30 : 15,
            aspectRatio: genAspect,
          });
        }}
      >
        <div className="flex flex-col gap-md">
          <div className="flex flex-col gap-xs">
            <span className="text-label text-on-surface-body">
              {t("generateStoryboardDurationLabel")}
            </span>
            <SegmentedControl<"15" | "30">
              ariaLabel={t("generateStoryboardDurationLabel")}
              value={genDuration}
              onChange={setGenDuration}
              options={[
                { value: "15", label: "15s" },
                { value: "30", label: "30s" },
              ]}
            />
          </div>
          <div className="flex flex-col gap-xs">
            <span className="text-label text-on-surface-body">
              {t("generateStoryboardAspectLabel")}
            </span>
            <SegmentedControl<"9:16" | "16:9" | "1:1">
              ariaLabel={t("generateStoryboardAspectLabel")}
              value={genAspect}
              onChange={setGenAspect}
              options={[
                { value: "9:16", label: "9:16" },
                { value: "16:9", label: "16:9" },
                { value: "1:1", label: "1:1" },
              ]}
            />
          </div>
        </div>
      </ConfirmDialog>
    </div>
  );
}

export default ProductDetailPage;
