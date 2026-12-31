import { useInfiniteQuery, useQueryClient } from "@tanstack/react-query";
import { AlertCircle, Link2, Package, Plus, Search } from "lucide-react";
import { useEffect, useMemo, useRef, useState } from "react";
import { Link, useNavigate } from "react-router-dom";

import { ApiProblem } from "../../api/client";
import { studioApi } from "../../api/studio";
import type { StudioMetadataOutput, StudioProductListOutput } from "../../api/types";
import { NeutralBadge, RiskBadge } from "../../components/ui/Badge";
import { PrimaryButton, SecondaryButton } from "../../components/ui/Button";
import { Card, CardContent, CardHeader, CardTitle } from "../../components/ui/Card";
import { EmptyStateBlock } from "../../components/ui/EmptyStateBlock";
import { ProgressBar } from "../../components/ui/ProgressBar";
import { SkeletonCard } from "../../components/ui/SkeletonCard";
import { StatusBadge } from "../../components/ui/StatusBadge";
import { StickyBar } from "../../components/ui/StickyBar";
import { Textarea, TextInput } from "../../components/ui/TextField";
import {
  MultiImageUploader,
  type ManagedUploadItem,
} from "../create/components/MultiImageUploader";
import { SafeThumbnail } from "../create/components/SafeThumbnail";
import { resolveImageUploadLimits } from "../create/directUpload";
import { classifyLinkImportError, isValidPublicHttpUrl } from "../create/inputDetection";
import { generateClientId } from "../operationRecovery";
import {
  createStudioProduct,
  getImportJob,
  importProductLink,
  listStudioProductsFiltered,
} from "./api";
import { formatProductsDate, useProductsMessages, type ProductsMessageKey } from "./messages";
import { useQuery } from "@tanstack/react-query";

const PAGE_LIMIT = 12;
const ACTIVE_IMPORT_STATES = new Set(["queued", "fetching", "parsing", "generating", "validating"]);

function importStateLabelKey(state: string): ProductsMessageKey {
  switch (state) {
    case "fetching":
      return "importStateFetching";
    case "parsing":
      return "importStateParsing";
    case "generating":
      return "importStateGenerating";
    case "validating":
      return "importStateValidating";
    case "succeeded":
      return "importStateSucceeded";
    case "failed":
    case "validation_failed":
      return "importStateFailed";
    default:
      return "importStateQueued";
  }
}

function importFailureKey(code?: string | null): ProductsMessageKey {
  const category = classifyLinkImportError(code);
  switch (category) {
    case "unsupported_data":
      return "importFailedUnsupported";
    case "security_blocked":
      return "importFailedBlocked";
    case "timeout":
      return "importFailedTimeout";
    default:
      return "importFailedGeneric";
  }
}

function dedupeProducts(pages: StudioProductListOutput[]) {
  const seen = new Set<string>();
  const out = [];
  for (const page of pages) {
    for (const item of page.items) {
      if (seen.has(item.product_id)) continue;
      seen.add(item.product_id);
      out.push(item);
    }
  }
  return out;
}

export function ProductsPage() {
  const { t, formatCount } = useProductsMessages();
  const navigate = useNavigate();
  const queryClient = useQueryClient();

  const [searchDraft, setSearchDraft] = useState("");
  const [queryText, setQueryText] = useState("");
  const [openPanel, setOpenPanel] = useState<"none" | "import" | "manual">("none");

  // Link import state
  const [importUrl, setImportUrl] = useState("");
  const [importError, setImportError] = useState<string | null>(null);
  const [importJobId, setImportJobId] = useState<string | null>(null);
  const [importJobState, setImportJobState] = useState<string | null>(null);
  const [isStartingImport, setIsStartingImport] = useState(false);
  const pollTimerRef = useRef<number | null>(null);

  // Manual create state
  const [manualTitle, setManualTitle] = useState("");
  const [manualDesc, setManualDesc] = useState("");
  const [manualClaim, setManualClaim] = useState("");
  const [manualEvidence, setManualEvidence] = useState("");
  const [manualUploads, setManualUploads] = useState<ManagedUploadItem[]>([]);
  const [manualError, setManualError] = useState<string | null>(null);
  const [isCreatingManual, setIsCreatingManual] = useState(false);

  useEffect(() => {
    const timer = window.setTimeout(() => {
      setQueryText(searchDraft.trim());
    }, 250);
    return () => window.clearTimeout(timer);
  }, [searchDraft]);

  useEffect(() => {
    return () => {
      if (pollTimerRef.current !== null) {
        window.clearTimeout(pollTimerRef.current);
      }
    };
  }, []);

  const metadataQuery = useQuery<StudioMetadataOutput>({
    queryKey: ["studio", "metadata"],
    queryFn: ({ signal }) => studioApi.getMetadata({ signal }),
    staleTime: 60_000,
    enabled: openPanel === "manual",
  });

  const uploadLimits = useMemo(
    () => resolveImageUploadLimits(metadataQuery.data),
    [metadataQuery.data],
  );

  const listQuery = useInfiniteQuery({
    queryKey: ["studio", "products", "list", { q: queryText }],
    queryFn: ({ pageParam, signal }) =>
      listStudioProductsFiltered(
        { cursor: pageParam || undefined, limit: PAGE_LIMIT, q: queryText || undefined },
        { signal },
      ),
    initialPageParam: "",
    getNextPageParam: (last) => (last.has_more ? (last.next_cursor ?? undefined) : undefined),
    staleTime: 10_000,
  });

  const products = useMemo(() => {
    const deduped = dedupeProducts(listQuery.data?.pages ?? []);
    if (!queryText) return deduped;
    const needle = queryText.toLowerCase();
    return deduped.filter((item) => item.title.toLowerCase().includes(needle));
  }, [listQuery.data?.pages, queryText]);

  const stopPolling = () => {
    if (pollTimerRef.current !== null) {
      window.clearTimeout(pollTimerRef.current);
      pollTimerRef.current = null;
    }
  };

  const pollJob = async (jobId: string, attempts = 0) => {
    try {
      const job = await getImportJob(jobId);
      setImportJobState(job.state);
      if (job.state === "succeeded" && job.result_id) {
        stopPolling();
        setImportJobId(null);
        await queryClient.invalidateQueries({ queryKey: ["studio", "products"] });
        navigate(`/products/${job.result_id}`);
        return;
      }
      if (job.state === "failed" || job.state === "validation_failed") {
        stopPolling();
        setImportJobId(null);
        setImportError(t(importFailureKey(job.error_code)));
        return;
      }
      if (ACTIVE_IMPORT_STATES.has(job.state) && attempts < 20) {
        pollTimerRef.current = window.setTimeout(() => {
          void pollJob(jobId, attempts + 1);
        }, 1000);
        return;
      }
      stopPolling();
      setImportJobId(null);
      setImportError(t("importFailedTimeout"));
    } catch (err) {
      stopPolling();
      setImportJobId(null);
      setImportError(
        err instanceof ApiProblem ? t(importFailureKey(err.problem.code)) : t("importFailedGeneric"),
      );
    }
  };

  const handleImportSubmit = async () => {
    setImportError(null);
    const trimmed = importUrl.trim();
    if (!trimmed || !isValidPublicHttpUrl(trimmed)) {
      setImportError(t("importFailedUnsupported"));
      return;
    }
    setIsStartingImport(true);
    try {
      const res = await importProductLink(trimmed, generateClientId());
      setImportJobId(res.id);
      setImportJobState(res.state);
      void pollJob(res.id, 0);
    } catch (err) {
      setImportError(
        err instanceof ApiProblem
          ? `${t(importFailureKey(err.problem.code))} ${err.problem.detail}`
          : t("importFailedGeneric"),
      );
    } finally {
      setIsStartingImport(false);
    }
  };

  const handleManualSubmit = async () => {
    setManualError(null);
    const trimmedTitle = manualTitle.trim();
    if (!trimmedTitle) {
      setManualError(t("manualTitleRequired"));
      return;
    }
    if (manualUploads.some((item) => item.status === "uploading")) {
      setManualError(t("manualUploadingError"));
      return;
    }
    const uploadIds = manualUploads
      .filter((item) => item.status === "uploaded" && item.uploadId)
      .map((item) => item.uploadId as string);
    const facts = manualClaim.trim()
      ? [
          {
            claim_type: "feature",
            claim: manualClaim.trim(),
            evidence_excerpt: manualEvidence.trim() || manualTitle.trim(),
          },
        ]
      : [];

    setIsCreatingManual(true);
    try {
      const created = await createStudioProduct(
        {
          title: trimmedTitle,
          description: manualDesc.trim() || null,
          upload_ids: uploadIds,
          facts,
        },
        { idempotencyKey: generateClientId() },
      );
      await queryClient.invalidateQueries({ queryKey: ["studio", "products"] });
      navigate(`/products/${created.product_id}`);
    } catch (err) {
      setManualError(
        err instanceof ApiProblem ? err.problem.detail : t("manualCreateError"),
      );
    } finally {
      setIsCreatingManual(false);
    }
  };

  const errorStatus = listQuery.error instanceof ApiProblem ? listQuery.error.problem.status : null;

  return (
    <div className="flex flex-col gap-lg" data-testid="products-page">
      <StickyBar className="gap-md">
        <div className="flex flex-wrap items-center gap-md">
          <h1 className="m-0 text-page-title text-on-surface">{t("pageTitle")}</h1>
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
        </div>

        <div className="flex flex-wrap items-center gap-sm">
          <SecondaryButton
            size="sm"
            onClick={() => setOpenPanel(openPanel === "import" ? "none" : "import")}
          >
            <Link2 className="h-3.5 w-3.5" aria-hidden="true" />
            <span>{t("importLinkBtn")}</span>
          </SecondaryButton>
          <PrimaryButton
            size="sm"
            onClick={() => setOpenPanel(openPanel === "manual" ? "none" : "manual")}
          >
            <Plus className="h-lg w-lg" aria-hidden="true" />
            <span>{t("manualAddBtn")}</span>
          </PrimaryButton>
        </div>
      </StickyBar>

      {openPanel === "import" ? (
        <Card data-testid="product-import-panel">
          <CardHeader>
            <CardTitle as="h2">{t("importCardTitle")}</CardTitle>
            <SecondaryButton size="sm" onClick={() => setOpenPanel("none")}>
              {t("closePanelBtn")}
            </SecondaryButton>
          </CardHeader>
          <CardContent className="flex flex-col gap-md">
            <TextInput
              id="product-import-url"
              label={t("importUrlLabel")}
              placeholder={t("importUrlPlaceholder")}
              hint={t("importUrlHint")}
              value={importUrl}
              onChange={(event) => {
                setImportUrl(event.target.value);
                setImportError(null);
              }}
              inputMode="url"
            />

            {importJobId && importJobState ? (
              <div
                role="status"
                className="flex flex-col gap-xs rounded-md bg-primary-soft px-md py-sm text-primary"
              >
                <strong className="text-label">{t("importPollingTitle")}</strong>
                <span className="text-caption">
                  {t("importPollingStatusTemplate", {
                    state: t(importStateLabelKey(importJobState)),
                  })}
                </span>
                <ProgressBar value={50} label={t("importPollingTitle")} />
              </div>
            ) : null}

            {importError ? (
              <div
                role="alert"
                data-testid="product-import-error"
                className="flex flex-wrap items-center justify-between gap-sm rounded-md border border-risk-line bg-risk-soft px-md py-sm text-label-sm text-risk"
              >
                <div className="flex items-start gap-xs">
                  <AlertCircle className="mt-0.5 h-4 w-4 shrink-0" aria-hidden="true" />
                  <span>{importError}</span>
                </div>
                <SecondaryButton
                  size="sm"
                  onClick={() => {
                    setOpenPanel("manual");
                    setImportError(null);
                  }}
                >
                  {t("switchManualBtn")}
                </SecondaryButton>
              </div>
            ) : null}

            <div className="flex justify-end">
              <PrimaryButton
                loading={isStartingImport || Boolean(importJobId)}
                onClick={() => void handleImportSubmit()}
              >
                {t("importSubmitBtn")}
              </PrimaryButton>
            </div>
          </CardContent>
        </Card>
      ) : null}

      {openPanel === "manual" ? (
        <Card data-testid="product-manual-panel">
          <CardHeader>
            <CardTitle as="h2">{t("manualCardTitle")}</CardTitle>
            <SecondaryButton size="sm" onClick={() => setOpenPanel("none")}>
              {t("closePanelBtn")}
            </SecondaryButton>
          </CardHeader>
          <CardContent className="flex flex-col gap-md">
            <TextInput
              id="manual-product-title"
              label={t("manualTitleLabel")}
              placeholder={t("manualTitlePlaceholder")}
              value={manualTitle}
              onChange={(event) => {
                setManualTitle(event.target.value);
                setManualError(null);
              }}
            />
            <Textarea
              id="manual-product-desc"
              label={t("manualDescLabel")}
              placeholder={t("manualDescPlaceholder")}
              value={manualDesc}
              onChange={(event) => setManualDesc(event.target.value)}
              rows={2}
            />
            <div className="flex flex-col gap-xs">
              <span className="text-label text-on-surface-body">{t("manualImagesLabel")}</span>
              <MultiImageUploader
                items={manualUploads}
                onChange={setManualUploads}
                limits={uploadLimits}
                purpose="product_image"
              />
            </div>
            <div className="grid grid-cols-1 gap-md md:grid-cols-2">
              <TextInput
                id="manual-product-claim"
                label={t("manualFirstFactLabel")}
                placeholder={t("manualFirstFactPlaceholder")}
                value={manualClaim}
                onChange={(event) => setManualClaim(event.target.value)}
              />
              <TextInput
                id="manual-product-evidence"
                label={t("evidencePrefix")}
                placeholder={t("manualFirstFactEvidencePlaceholder")}
                value={manualEvidence}
                onChange={(event) => setManualEvidence(event.target.value)}
              />
            </div>
            {manualError ? (
              <p role="alert" className="m-0 text-label-sm text-risk">
                {manualError}
              </p>
            ) : null}
            <div className="flex justify-end">
              <PrimaryButton
                loading={isCreatingManual}
                onClick={() => void handleManualSubmit()}
              >
                {isCreatingManual ? t("manualSubmittingBtn") : t("manualSubmitBtn")}
              </PrimaryButton>
            </div>
          </CardContent>
        </Card>
      ) : null}

      {listQuery.isError ? (
        errorStatus === 403 ? (
          <Card>
            <EmptyStateBlock
              icon={Package}
              title={t("forbiddenTitle")}
              description={t("forbiddenBody")}
            />
          </Card>
        ) : (
          <div
            role="alert"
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
        </div>
      ) : products.length === 0 && !listQuery.isError ? (
        <Card>
          {queryText ? (
            <EmptyStateBlock
              icon={Package}
              title={t("filteredEmptyTitle")}
              description={t("filteredEmptyDescription")}
              actionLabel={t("resetSearchBtn")}
              onAction={() => {
                setSearchDraft("");
                setQueryText("");
              }}
            />
          ) : (
            <EmptyStateBlock
              icon={Package}
              title={t("emptyTitle")}
              description={t("emptyDescription")}
              actionLabel={t("manualAddBtn")}
              onAction={() => setOpenPanel("manual")}
            />
          )}
        </Card>
      ) : products.length > 0 ? (
        <>
          <section
            aria-label={t("listRegionLabel")}
            className="grid grid-cols-1 gap-card-gap md:grid-cols-2 xl:grid-cols-3"
          >
            {products.map((product) => {
              const proposed = product.fact_counts.proposed ?? 0;
              const confirmed = product.fact_counts.confirmed ?? 0;
              const rejected = product.fact_counts.rejected ?? 0;
              const locked = product.fact_counts.locked ?? 0;

              return (
                <Link
                  key={product.product_id}
                  to={`/products/${product.product_id}`}
                  className="block min-w-0 no-underline focus-visible:rounded-xl focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-primary"
                >
                  <Card as="article" compact interactive className="flex h-full flex-col gap-sm">
                    <SafeThumbnail
                      src={product.thumbnail_url}
                      alt={product.title}
                      fallbackLabel={t("thumbnailFallbackLabel")}
                      className="h-32 w-full"
                    />
                    <h2 className="m-0 line-clamp-2 text-card-title text-on-surface">
                      {product.title}
                    </h2>
                    <div className="flex flex-wrap items-center gap-xs tabular-nums">
                      <NeutralBadge>
                        {t("factCountProposed", { n: formatCount(proposed) })}
                      </NeutralBadge>
                      <StatusBadge variant="success" showIcon={false}>
                        {t("factCountConfirmed", { n: formatCount(confirmed) })}
                      </StatusBadge>
                      <StatusBadge variant="provisional" showIcon={false}>
                        {t("factCountLocked", { n: formatCount(locked) })}
                      </StatusBadge>
                      {rejected > 0 ? (
                        <RiskBadge>
                          {t("factCountRejected", { n: formatCount(rejected) })}
                        </RiskBadge>
                      ) : null}
                    </div>
                    <p className="m-0 mt-auto pt-xs text-caption text-on-surface-muted tabular-nums">
                      {t("updatedAtPrefix")}
                      {formatProductsDate(product.updated_at)}
                    </p>
                  </Card>
                </Link>
              );
            })}
          </section>

          {listQuery.hasNextPage ? (
            <div className="flex justify-center pt-sm">
              <SecondaryButton
                loading={listQuery.isFetchingNextPage}
                onClick={() => void listQuery.fetchNextPage()}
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

export default ProductsPage;
