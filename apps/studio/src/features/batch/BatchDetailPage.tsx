import { useQuery, useQueryClient } from "@tanstack/react-query";
import { AlertCircle, ArrowLeft, Layers } from "lucide-react";
import { useEffect, useMemo, useState } from "react";
import { Link, useParams } from "react-router-dom";

import { ApiProblem } from "../../api/http";
import { NeutralBadge } from "../../components/ui/Badge";
import { PrimaryButton, SecondaryButton } from "../../components/ui/Button";
import { Card, CardContent, CardHeader, CardTitle } from "../../components/ui/Card";
import { ConfirmDialog } from "../../components/ui/ConfirmDialog";
import { EmptyStateBlock } from "../../components/ui/EmptyStateBlock";
import { SkeletonCard } from "../../components/ui/SkeletonCard";
import { StatusBadge } from "../../components/ui/StatusBadge";
import { SurfaceWell } from "../../components/ui/SurfaceWell";
import { useI18n } from "../../i18n/useI18n";
import { useDocumentHidden, useRefetchOnVisible } from "../polling/useVisibilityPolling";
import { QuotaExceededAlert } from "../shared/QuotaExceededAlert";
import { isQuotaErrorCode } from "../shared/quotaErrors";
import { batchApi } from "./api";
import { BatchGate } from "./components/BatchGate";
import { VariantCardGrid } from "./components/VariantCardGrid";
import { VariantComparePanel } from "./components/VariantComparePanel";
import {
  BATCH_FALLBACK_POLL_INTERVAL_MS,
  useBatchEventStream,
} from "./hooks/useBatchEventStream";
import { getBatchMessages, localizeBatchError } from "./messages";
import { resolveBatchStatus } from "./statusMap";

function BatchDetailContent() {
  const { batchId = "" } = useParams();
  const { locale } = useI18n();
  const m = getBatchMessages(locale);
  const queryClient = useQueryClient();
  const numFmt = new Intl.NumberFormat(locale);

  const [selectedIds, setSelectedIds] = useState<string[]>([]);
  const [compareOpen, setCompareOpen] = useState(false);
  const [cancelOpen, setCancelOpen] = useState(false);
  const [actionBusy, setActionBusy] = useState(false);
  const [errorCode, setErrorCode] = useState<string | null>(null);
  const [retryAfterSeconds, setRetryAfterSeconds] = useState<number | undefined>(undefined);

  const detailQuery = useQuery({
    queryKey: ["studio", "batch", batchId],
    queryFn: ({ signal }) => batchApi.get(batchId, { signal }),
    enabled: Boolean(batchId),
    retry: false,
  });

  const hidden = useDocumentHidden();
  const batch = detailQuery.data;
  const batchStatus = batch ? resolveBatchStatus(batch.status, m) : null;
  const activeBatchId = batch?.id ?? null;
  const isTerminal = Boolean(batchStatus?.isTerminal);

  // Strictly 1 SSE connection per batch detail page.
  const stream = useBatchEventStream({
    batchId: activeBatchId,
    initialSequence: batch?.latest_event_sequence ?? 0,
    enabled: Boolean(activeBatchId && batchStatus && !isTerminal),
  });

  // Visibility-aware polling fallback when SSE hits error or reconnecting cooldown (W5-FIX5 / FU-W5-05).
  useEffect(() => {
    if (
      (stream.status !== "error" && stream.status !== "reconnecting") ||
      hidden ||
      !activeBatchId ||
      isTerminal
    ) {
      return;
    }
    const timer = setInterval(() => {
      void queryClient.invalidateQueries({ queryKey: ["studio", "batch", activeBatchId] });
    }, BATCH_FALLBACK_POLL_INTERVAL_MS);
    return () => clearInterval(timer);
  }, [stream.status, hidden, activeBatchId, isTerminal, queryClient]);

  useRefetchOnVisible(hidden, Boolean(activeBatchId && !isTerminal), () => {
    if (!activeBatchId) return;
    void queryClient.invalidateQueries({ queryKey: ["studio", "batch", activeBatchId] });
  });

  const selectedVariants = useMemo(
    () => (batch?.variants ?? []).filter((v) => selectedIds.includes(v.project_id)),
    [batch?.variants, selectedIds],
  );

  const handleToggleSelect = (projectId: string, checked: boolean) => {
    setSelectedIds((prev) => {
      if (checked) {
        if (prev.length >= 4 || prev.includes(projectId)) return prev;
        return [...prev, projectId];
      }
      return prev.filter((id) => id !== projectId);
    });
  };

  const handleCancel = async () => {
    if (!batch || actionBusy) return;
    setActionBusy(true);
    setErrorCode(null);
    try {
      await batchApi.cancel(batch.id);
      void queryClient.invalidateQueries({ queryKey: ["studio", "batch", batch.id] });
    } catch (err) {
      if (err instanceof ApiProblem) {
        setErrorCode(err.problem.code);
        setRetryAfterSeconds(err.problem.retry_after_seconds);
      } else {
        setErrorCode("GENERIC");
      }
    } finally {
      setActionBusy(false);
    }
  };

  const handleResume = async () => {
    if (!batch || actionBusy) return;
    setActionBusy(true);
    setErrorCode(null);
    try {
      await batchApi.resume(batch.id);
      void queryClient.invalidateQueries({ queryKey: ["studio", "batch", batch.id] });
    } catch (err) {
      if (err instanceof ApiProblem) {
        setErrorCode(err.problem.code);
        setRetryAfterSeconds(err.problem.retry_after_seconds);
      } else {
        setErrorCode("GENERIC");
      }
    } finally {
      setActionBusy(false);
    }
  };

  if (detailQuery.isLoading) {
    return (
      <div
        role="status"
        aria-busy="true"
        aria-label={m.loadingLabel}
        className="flex flex-col gap-md"
      >
        <SkeletonCard variant="list" />
        <SkeletonCard variant="list" />
      </div>
    );
  }

  if (detailQuery.isError || !batch || !batchStatus) {
    const status = detailQuery.error instanceof ApiProblem ? detailQuery.error.problem.status : null;
    return (
      <Card>
        <EmptyStateBlock
          icon={Layers}
          title={status === 403 ? m.forbiddenTitle : m.errorTitle}
          description={status === 403 ? m.forbiddenBody : m.errorFallback}
          actionLabel={m.retryBtn}
          onAction={() => void detailQuery.refetch()}
        />
      </Card>
    );
  }

  const isPaused = batch.status === "paused_insufficient_credits";
  const isPartial = batch.status === "partial_completed";
  const isReconciling = batch.status === "reconciling";
  const canCancel = !batchStatus.isTerminal && batch.status !== "cancelling";
  const succeededCount = batch.variants.filter((v) => v.status === "completed").length;
  const failedCount = batch.variants.filter((v) => v.status === "failed").length;
  const cancelledCount = batch.variants.filter((v) => v.status === "cancelled").length;

  const streamBadgeLabel =
    stream.status === "connected"
      ? m.streamConnected
      : stream.status === "connecting" || stream.status === "reconnecting"
        ? m.streamReconnecting
        : m.streamClosed;

  return (
    <div className="flex flex-col gap-lg" data-testid="batch-detail-page">
      <div className="flex flex-wrap items-center justify-between gap-md">
        <div className="flex flex-wrap items-center gap-sm">
          <Link
            to="/batches"
            className="inline-flex items-center gap-xs text-label-sm font-medium text-primary no-underline hover:underline"
          >
            <ArrowLeft className="h-3.5 w-3.5" aria-hidden="true" />
            <span>{m.backToList}</span>
          </Link>
          <h1 className="m-0 text-page-title text-on-surface">{batch.title}</h1>
          <StatusBadge variant={batchStatus.variant} data-testid="batch-status-badge">
            {batchStatus.label}
          </StatusBadge>
          <NeutralBadge data-testid="batch-stream-badge">{streamBadgeLabel}</NeutralBadge>
          {batch.provisional ? (
            <StatusBadge variant="provisional">{m.batchEstimateProvisional}</StatusBadge>
          ) : null}
        </div>

        <div className="flex flex-wrap items-center gap-sm">
          {isPaused ? (
            <PrimaryButton
              size="sm"
              loading={actionBusy}
              disabled={actionBusy}
              onClick={() => void handleResume()}
              data-testid="batch-resume-btn"
            >
              <span>{m.resumeBatchBtn}</span>
            </PrimaryButton>
          ) : null}

          {canCancel ? (
            <SecondaryButton
              size="sm"
              variant="destructive"
              disabled={actionBusy}
              onClick={() => setCancelOpen(true)}
              data-testid="batch-cancel-btn"
            >
              <span>{m.cancelBatchBtn}</span>
            </SecondaryButton>
          ) : null}

          <SecondaryButton
            size="sm"
            disabled={selectedIds.length < 2}
            onClick={() => setCompareOpen(true)}
            data-testid="batch-compare-btn"
          >
            <span>{`${m.compareBtn} (${selectedIds.length})`}</span>
          </SecondaryButton>
        </div>
      </div>

      {errorCode && isQuotaErrorCode(errorCode) ? (
        <QuotaExceededAlert code={errorCode} retryAfterSeconds={retryAfterSeconds} />
      ) : errorCode ? (
        <div
          role="alert"
          data-testid="batch-action-error"
          className="flex items-start gap-sm rounded-lg border border-risk-line bg-risk-soft px-md py-sm text-body-sm text-risk"
        >
          <AlertCircle className="mt-0.5 h-4 w-4 shrink-0 text-risk" aria-hidden="true" />
          <span>{localizeBatchError(errorCode, m)}</span>
        </div>
      ) : null}

      {isPaused ? (
        <div
          role="alert"
          data-testid="batch-paused-banner"
          className="flex flex-wrap items-center justify-between gap-md rounded-lg border border-risk-line bg-risk-soft px-md py-sm text-body-sm text-risk"
        >
          <div className="flex flex-col gap-xs">
            <strong className="text-label font-semibold text-risk">{m.pausedBannerTitle}</strong>
            <span className="text-on-surface-body">{m.pausedBannerBody}</span>
          </div>
          <Link to="/billing" className="text-label-sm font-medium text-primary hover:underline">
            {m.pausedBillingLink}
          </Link>
        </div>
      ) : null}

      {isPartial ? (
        <div
          role="status"
          data-testid="batch-partial-banner"
          className="flex flex-wrap items-center gap-sm rounded-lg border border-border-strong bg-surface px-md py-sm text-body-sm text-on-surface-body"
        >
          <strong className="text-label font-semibold text-on-surface">
            {m.partialBannerTitle}
          </strong>
          <span>{`${m.succeededLabel} ${numFmt.format(succeededCount)}`}</span>
          <span>{`${m.failedLabel} ${numFmt.format(failedCount)}`}</span>
          <span>{`${m.cancelledLabel} ${numFmt.format(cancelledCount)}`}</span>
        </div>
      ) : null}

      {isReconciling ? (
        <div
          role="status"
          className="flex flex-col gap-xs rounded-lg border border-risk-line bg-risk-soft px-md py-sm text-body-sm text-risk"
        >
          <strong className="text-label font-semibold text-risk">{m.reconcilingBannerTitle}</strong>
          <span className="text-on-surface-body">{m.reconcilingBannerBody}</span>
        </div>
      ) : null}

      <div className="grid grid-cols-1 gap-md md:grid-cols-3">
        <SurfaceWell>
          <span className="text-caption text-on-surface-muted">{m.estimatedLabel}</span>
          <span className="text-kpi-md text-on-surface">
            {`${numFmt.format(batch.estimated_credits)} ${m.batchCreditsUnit}`}
          </span>
        </SurfaceWell>
        <SurfaceWell>
          <span className="text-caption text-on-surface-muted">{m.settledLabel}</span>
          <span className="text-kpi-md text-on-surface">
            {`${numFmt.format(batch.credits_settled_total)} ${m.batchCreditsUnit}`}
          </span>
        </SurfaceWell>
        <SurfaceWell>
          <span className="text-caption text-on-surface-muted">{m.sharedArtifactsLabel}</span>
          <span className="text-kpi-md text-on-surface">
            {`${numFmt.format(batch.shared_artifact_count)} ${m.batchSharedUnit}`}
          </span>
        </SurfaceWell>
      </div>

      {compareOpen && selectedVariants.length >= 2 ? (
        <VariantComparePanel
          variants={selectedVariants}
          m={m}
          onClose={() => setCompareOpen(false)}
        />
      ) : null}

      <Card>
        <CardHeader>
          <CardTitle>{m.variantsProgressTitle}</CardTitle>
          <span className="text-caption text-on-surface-muted">{m.compareHint}</span>
        </CardHeader>
        <CardContent>
          <VariantCardGrid
            variants={batch.variants}
            selectedIds={selectedIds}
            onToggleSelect={handleToggleSelect}
            m={m}
          />
        </CardContent>
      </Card>

      <ConfirmDialog
        open={cancelOpen}
        onOpenChange={setCancelOpen}
        title={m.cancelDialogTitle}
        description={m.cancelDialogDesc}
        variant="destructive"
        confirmLabel={m.cancelBatchBtn}
        onConfirm={() => {
          void handleCancel();
        }}
      />
    </div>
  );
}

export function BatchDetailPage() {
  return (
    <BatchGate>
      <BatchDetailContent />
    </BatchGate>
  );
}

export default BatchDetailPage;
