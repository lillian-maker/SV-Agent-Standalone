import { AlertCircle, ArrowLeft, ExternalLink, RefreshCw, ShieldAlert, Sparkles } from "lucide-react";
import { lazy, Suspense, useCallback, useEffect, useMemo, useRef, useState } from "react";
import { Link, useParams } from "react-router-dom";

import { ApiProblem } from "../../../api/http";
import { PrimaryButton, SecondaryButton } from "../../../components/ui/Button";
import { Card } from "../../../components/ui/Card";
import { EmptyStateBlock } from "../../../components/ui/EmptyStateBlock";
import { SkeletonCard } from "../../../components/ui/SkeletonCard";
import { useI18n } from "../../../i18n/useI18n";
import { cn } from "../../../lib/utils";
import { classifyWorkspaceFailure, formatCredits } from "../shared/statusMap";
import { formatCreditsUnit, pluralEn } from "../../shared/pluralize";
import { QuotaExceededAlert } from "../../shared/QuotaExceededAlert";
import { isQuotaErrorCode } from "../../shared/quotaErrors";
import type { GateKey, ShotOutput, ShotUpdateRequest } from "../shared/types";
import { FinalDeliverySection } from "./components/FinalDeliverySection";
import { GateStepper } from "./components/GateStepper";
import { ProjectTopBar } from "./components/ProjectTopBar";
import { ShotDetailDrawer } from "./components/ShotDetailDrawer";
import { StoryboardStrip } from "./components/StoryboardStrip";
import {
  AddShotDialog,
  AssembleDialog,
  BudgetOverrideDialog,
  DeliveryInfoDialog,
  GateReviseDialog,
  WorkspaceConfirmDialog,
} from "./components/WorkspaceDialogs";
import {
  mapDraftStoryboardErrorCode,
  useDraftStoryboardFlow,
} from "./hooks/useDraftStoryboardFlow";
import { isB9ErrorCode, mapB9Error } from "../../talent/errorMap";
import { useWorkspaceData } from "./hooks/useWorkspaceData";
import { interpolate, useWorkspaceMessages } from "./workspaceMessages";
import { readWorkspaceUiState, writeWorkspaceUiState } from "./workspaceStateStorage";

const StoryboardReviewSection = lazy(() => import("./components/StoryboardReviewSection"));
const MultiAspectDrawer = lazy(() =>
  import("./components/MultiAspectDrawer").then((mod) => ({ default: mod.MultiAspectDrawer })),
);

interface BannerNotice {
  text: string;
  tone: "info" | "risk";
  linkTo?: string;
  linkLabel?: string;
}

export function ProjectWorkspacePage() {
  const { projectId = "" } = useParams<{ projectId: string }>();
  const { locale } = useI18n();
  const m = useWorkspaceMessages();
  const data = useWorkspaceData(projectId);
  const draftFlow = useDraftStoryboardFlow({
    project: data.project,
    shotsCount: data.shots.length,
  });

  const initialUi = useMemo(() => readWorkspaceUiState(projectId), [projectId]);
  const [selectedShotId, setSelectedShotId] = useState<string | null>(initialUi.selectedShotId);
  const [drawerOpen, setDrawerOpen] = useState<boolean>(initialUi.drawerOpen);
  const [selectedShotIds, setSelectedShotIds] = useState<string[]>(initialUi.selectedShotIds);
  const [liveAnnouncement, setLiveAnnouncement] = useState("");
  const [notice, setNotice] = useState<BannerNotice | null>(null);

  const [reviseGateKey, setReviseGateKey] = useState<GateKey | null>(null);
  const [assembleOpen, setAssembleOpen] = useState(false);
  const [cancelOpen, setCancelOpen] = useState(false);
  const [addShotOpen, setAddShotOpen] = useState(false);
  const [budgetOpen, setBudgetOpen] = useState(false);
  const [deliveryInfoOpen, setDeliveryInfoOpen] = useState(false);
  const [multiAspectOpen, setMultiAspectOpen] = useState(false);
  const [quotaError, setQuotaError] = useState<{ code: string; retryAfter?: number } | null>(null);
  const [deleteTarget, setDeleteTarget] = useState<ShotOutput | null>(null);
  const [batchDeleteOpen, setBatchDeleteOpen] = useState(false);

  const drawerTriggerRef = useRef<HTMLElement | null>(null);
  const shotsRef = useRef<ShotOutput[]>(data.shots);
  useEffect(() => {
    shotsRef.current = data.shots;
  }, [data.shots]);

  const {
    shots: workspaceShots,
    reorderShotsMutation,
    generateShot: generateShotFn,
    regenerateShot: regenerateShotFn,
    cancelShot: cancelShotFn,
    generateAll: generateAllFn,
    updateShotMutation,
    pendingInflight: recoveredInflight,
    assembleVideo: assembleVideoFn,
  } = data;

  // Persist selected shot and drawer state so leaving and returning restores context.
  useEffect(() => {
    if (!projectId) return;
    writeWorkspaceUiState(projectId, {
      selectedShotId,
      drawerOpen,
      selectedShotIds,
    });
  }, [projectId, selectedShotId, drawerOpen, selectedShotIds]);

  const showFailureNotice = useCallback(
    (err: unknown) => {
      const code = err instanceof ApiProblem ? err.problem.code : "UNKNOWN_ERROR";
      const detail = err instanceof ApiProblem ? err.problem.detail : null;
      if (isQuotaErrorCode(code)) {
        setQuotaError({
          code,
          retryAfter: err instanceof ApiProblem ? err.problem.retry_after_seconds : undefined,
        });
        setNotice(null);
        return;
      }
      setQuotaError(null);
      if (isB9ErrorCode(code)) {
        const mapped = mapB9Error(
          code,
          locale,
          err instanceof ApiProblem ? err.problem.retry_after_seconds : undefined,
        );
        setNotice({
          text: `${mapped.headline} ${mapped.action}`,
          tone: "risk",
          linkTo: code === "INSUFFICIENT_CREDITS" ? "/billing" : undefined,
          linkLabel: code === "INSUFFICIENT_CREDITS" ? m.goBillingLink : undefined,
        });
        return;
      }
      const failure = classifyWorkspaceFailure(code, detail, m, locale);
      setNotice({
        text: `${failure.headline} · ${failure.creditImpact} ${failure.nextAction}`,
        tone: "risk",
        linkTo: failure.requiresBilling ? "/billing" : undefined,
        linkLabel: failure.requiresBilling ? m.goBillingLink : undefined,
      });
    },
    [locale, m],
  );

  const handleOpenDetail = useCallback((shotId: string, triggerEl: HTMLElement | null) => {
    drawerTriggerRef.current = triggerEl;
    setSelectedShotId(shotId);
    setDrawerOpen(true);
  }, []);

  const handleCloseDrawer = useCallback(() => {
    setDrawerOpen(false);
    const trigger = drawerTriggerRef.current;
    if (trigger && typeof trigger.focus === "function") {
      setTimeout(() => trigger.focus(), 0);
    }
  }, []);

  const handleToggleSelect = useCallback((shotId: string, checked: boolean) => {
    setSelectedShotIds((prev) =>
      checked
        ? prev.includes(shotId)
          ? prev
          : [...prev, shotId]
        : prev.filter((id) => id !== shotId),
    );
  }, []);

  const handleToggleSelectAll = useCallback(
    (checked: boolean) => {
      setSelectedShotIds(checked ? shotsRef.current.map((s) => s.id) : []);
    },
    [],
  );

  const handleMoveShot = useCallback(
    (shotId: string, direction: -1 | 1) => {
      const list = shotsRef.current;
      const idx = list.findIndex((item) => item.id === shotId);
      const nextIdx = idx + direction;
      if (idx === -1 || nextIdx < 0 || nextIdx >= list.length) return;
      const nextOrder = [...list];
      const [moved] = nextOrder.splice(idx, 1);
      nextOrder.splice(nextIdx, 0, moved);
      setLiveAnnouncement(
        interpolate(m.shotMovedAnnouncement, { position: nextIdx + 1 }),
      );
      reorderShotsMutation.mutate(
        nextOrder.map((item) => item.id),
        { onError: showFailureNotice },
      );
    },
    [reorderShotsMutation, m, showFailureNotice],
  );

  const handleReorderDrag = useCallback(
    (sourceId: string, targetId: string) => {
      const list = shotsRef.current;
      const fromIdx = list.findIndex((item) => item.id === sourceId);
      const toIdx = list.findIndex((item) => item.id === targetId);
      if (fromIdx === -1 || toIdx === -1 || fromIdx === toIdx) return;
      const nextOrder = [...list];
      const [moved] = nextOrder.splice(fromIdx, 1);
      nextOrder.splice(toIdx, 0, moved);
      setLiveAnnouncement(
        interpolate(m.shotMovedAnnouncement, { position: toIdx + 1 }),
      );
      reorderShotsMutation.mutate(
        nextOrder.map((item) => item.id),
        { onError: showFailureNotice },
      );
    },
    [reorderShotsMutation, m, showFailureNotice],
  );

  const handleGenerateShot = useCallback(
    (shotId: string) => {
      void generateShotFn(shotId).catch(showFailureNotice);
    },
    [generateShotFn, showFailureNotice],
  );

  const handleRegenerateShot = useCallback(
    (shotId: string, reason?: string) => {
      const shotPos = shotsRef.current.find((s) => s.id === shotId)?.position ?? 1;
      void regenerateShotFn(shotId, reason)
        .then((res) => {
          if (res) {
            setNotice({
              text: interpolate(m.actionSuccessShotRegen, { position: shotPos }),
              tone: "info",
            });
          }
        })
        .catch(showFailureNotice);
    },
    [regenerateShotFn, m, showFailureNotice],
  );

  const handleRegenerateShotFromCard = useCallback(
    (shotId: string) => {
      handleRegenerateShot(shotId);
    },
    [handleRegenerateShot],
  );

  const handleCancelShot = useCallback(
    (shotId: string) => {
      void cancelShotFn(shotId).catch(showFailureNotice);
    },
    [cancelShotFn, showFailureNotice],
  );

  const handleGenerateAll = useCallback(() => {
    void generateAllFn()
      .then((res) => {
        if (res) setNotice({ text: m.actionSuccessGeneratedAll, tone: "info" });
      })
      .catch(showFailureNotice);
  }, [generateAllFn, m, showFailureNotice]);

  const handleSaveShot = useCallback(
    async (shotId: string, patch: ShotUpdateRequest) => {
      await updateShotMutation.mutateAsync({ shotId, patch });
    },
    [updateShotMutation],
  );

  const handleRetryInflight = useCallback(() => {
    const rec = recoveredInflight;
    if (!rec) return;
    if (rec.action === "generate_all") {
      void generateAllFn(rec.idempotencyKey).catch(showFailureNotice);
    } else if (rec.action === "generate_shot" && rec.shotId) {
      void generateShotFn(rec.shotId, rec.idempotencyKey).catch(showFailureNotice);
    } else if (rec.action === "regenerate_shot" && rec.shotId) {
      void regenerateShotFn(rec.shotId, undefined, rec.idempotencyKey).catch(showFailureNotice);
    } else if (rec.action === "assemble") {
      void assembleVideoFn({}, rec.idempotencyKey).catch(showFailureNotice);
    }
  }, [recoveredInflight, generateAllFn, generateShotFn, regenerateShotFn, assembleVideoFn, showFailureNotice]);

  const activeShot = useMemo(
    () => workspaceShots.find((item) => item.id === selectedShotId) ?? null,
    [workspaceShots, selectedShotId],
  );

  const singleShotEstimate = useMemo(() => {
    if (!data.estimate || data.shots.length === 0) return null;
    const shotItem = data.estimate.breakdown.find((item) => item.item_key === "shots");
    if (shotItem) return Math.round(shotItem.credits / data.shots.length);
    return null;
  }, [data.estimate, data.shots.length]);

  // Error, 403, 404, and loading states.
  if (data.isLoading) {
    return (
      <div className="flex flex-col gap-lg" data-testid="workspace-loading">
        <SkeletonCard variant="workspace" label={m.loadingTitle} />
        <div className="grid grid-cols-1 gap-md sm:grid-cols-2 lg:grid-cols-4">
          <SkeletonCard variant="list" />
          <SkeletonCard variant="list" />
          <SkeletonCard variant="list" />
          <SkeletonCard variant="list" />
        </div>
      </div>
    );
  }

  const loadErr = data.projectError ?? data.shotsError;
  if (loadErr) {
    const status = loadErr instanceof ApiProblem ? loadErr.problem.status : 0;
    if (status === 403) {
      return (
        <Card data-testid="workspace-forbidden">
          <EmptyStateBlock
            icon={ShieldAlert}
            title={m.forbiddenTitle}
            description={m.forbiddenDesc}
            actionSlot={
              <Link
                to="/projects"
                className="inline-flex h-btn-height items-center gap-xs rounded-sm border border-border-strong bg-surface px-md text-label font-medium text-on-surface no-underline hover:bg-surface-soft"
              >
                <ArrowLeft className="h-4 w-4" aria-hidden="true" />
                <span>{m.backToProjects}</span>
              </Link>
            }
          />
        </Card>
      );
    }
    if (status === 404) {
      return (
        <Card data-testid="workspace-not-found">
          <EmptyStateBlock
            icon={AlertCircle}
            title={m.notFoundTitle}
            description={m.notFoundDesc}
            actionSlot={
              <Link
                to="/projects"
                className="inline-flex h-btn-height items-center gap-xs rounded-sm border border-border-strong bg-surface px-md text-label font-medium text-on-surface no-underline hover:bg-surface-soft"
              >
                <ArrowLeft className="h-4 w-4" aria-hidden="true" />
                <span>{m.backToProjects}</span>
              </Link>
            }
          />
        </Card>
      );
    }

    return (
      <Card data-testid="workspace-error">
        <EmptyStateBlock
          icon={AlertCircle}
          title={m.errorLoadTitle}
          description={m.errorLoadDesc}
          actionSlot={
            <div className="flex flex-wrap items-center gap-sm">
              <PrimaryButton size="sm" onClick={data.refetchAll}>
                <RefreshCw className="h-3.5 w-3.5" aria-hidden="true" />
                <span>{m.retryLoadButton}</span>
              </PrimaryButton>
              <Link
                to="/projects"
                className="inline-flex h-select-height items-center gap-xs rounded-sm border border-border-strong bg-surface px-sm text-label-sm font-medium text-on-surface no-underline hover:bg-surface-soft"
              >
                <span>{m.backToProjects}</span>
              </Link>
            </div>
          }
        />
      </Card>
    );
  }

  const project = data.project;
  if (!project) return null;

  const completedShots = data.shots.filter(
    (s) => s.status === "succeeded" || s.status === "completed",
  );
  const failedShots = data.shots.filter((s) => s.status === "failed");
  const reconcilingShots = data.shots.filter(
    (s) => s.status === "reconciling" || s.status === "pending_reconciliation",
  );
  const cancelledShots = data.shots.filter((s) => s.status === "cancelled");
  const hasPendingOrFailedShots = data.shots.some(
    (s) => s.status === "pending" || s.status === "failed" || s.status === "cancelled",
  );
  const allShotsSucceeded =
    data.shots.length > 0 && completedShots.length === data.shots.length;
  const showFinalSection = Boolean(
    project.final_video_url || project.status === "completed" || data.review,
  );

  const isCancelledProject = project.status === "cancelled" || data.cancelSummary !== null;
  const cancelledDisplay = data.cancelSummary ?? {
    completedCount: completedShots.length,
    cancelledCount: cancelledShots.length,
    reconcilingCount: reconcilingShots.length,
    creditsReleasedTotal: project.credits_released,
  };

  return (
    <div className="flex flex-col gap-lg" data-testid="project-workspace-page">
      <ProjectTopBar
        project={project}
        shotCount={data.shots.length}
        totalDurationSeconds={data.totalDurationSeconds}
        estimate={data.estimate}
        hasPendingOrFailedShots={hasPendingOrFailedShots}
        allShotsSucceeded={allShotsSucceeded}
        isGenerating={data.isGeneratingAll}
        isTerminal={data.isTerminal}
        streamStatus={data.streamStatus}
        onGenerateAll={handleGenerateAll}
        onOpenAssemble={() => setAssembleOpen(true)}
        onOpenCancel={() => setCancelOpen(true)}
        onOpenBudgetOverride={() => setBudgetOpen(true)}
      />

      {/* Action feedback notice */}
      {quotaError ? (
        <QuotaExceededAlert
          code={quotaError.code}
          retryAfterSeconds={quotaError.retryAfter}
        />
      ) : null}
      {notice ? (
        <div
          role={notice.tone === "risk" ? "alert" : "status"}
          data-testid="workspace-notice"
          className={cn(
            "flex flex-wrap items-center justify-between gap-sm rounded-lg border px-md py-sm text-body-sm",
            notice.tone === "risk"
              ? "border-risk-line bg-risk-soft text-risk"
              : "border-chart-steel-tertiary bg-primary-soft text-primary",
          )}
        >
          <span>{notice.text}</span>
          {notice.linkTo && notice.linkLabel ? (
            <Link
              to={notice.linkTo}
              className="text-label-sm font-semibold text-primary no-underline hover:underline"
            >
              {notice.linkLabel}
            </Link>
          ) : null}
        </div>
      ) : null}

      {/* Recovered inflight submission banner */}
      {data.pendingInflight && !data.isGeneratingAll ? (
        <div
          role="status"
          data-testid="inflight-recover-banner"
          className="flex flex-wrap items-center justify-between gap-sm rounded-lg border border-chart-steel-tertiary bg-primary-soft px-md py-sm text-body-sm text-primary"
        >
          <span>{m.inflightRecoverNotice}</span>
          <div className="flex items-center gap-sm">
            <PrimaryButton size="sm" onClick={handleRetryInflight}>
              {m.inflightRecoverRetry}
            </PrimaryButton>
            <SecondaryButton size="sm" onClick={data.dismissInflight}>
              {m.inflightRecoverDismiss}
            </SecondaryButton>
          </div>
        </div>
      ) : null}

      {/* Cancelled three-bucket summary */}
      {isCancelledProject ? (
        <div
          role="status"
          data-testid="cancelled-summary-banner"
          className="rounded-lg border border-border-strong bg-surface-soft px-md py-sm text-body-sm text-on-surface-body"
        >
          {interpolate(m.cancelledBanner, {
            completed: formatCredits(locale, cancelledDisplay.completedCount),
            cancelled: formatCredits(locale, cancelledDisplay.cancelledCount),
            released: formatCredits(locale, cancelledDisplay.creditsReleasedTotal ?? 0),
            creditWord: formatCreditsUnit(locale, cancelledDisplay.creditsReleasedTotal ?? 0),
            reconciling: formatCredits(locale, cancelledDisplay.reconcilingCount),
          })}
        </div>
      ) : null}

      {/* Reconciliation warning */}
      {reconcilingShots.length > 0 ? (
        <div
          role="alert"
          data-testid="reconciling-banner"
          className="rounded-lg border border-risk-line bg-risk-soft px-md py-sm text-body-sm text-risk"
        >
          {interpolate(m.reconcilingBanner, {
            count: formatCredits(locale, reconcilingShots.length),
            shotWord: pluralEn(reconcilingShots.length, "shot"),
            beVerb: reconcilingShots.length === 1 ? "is" : "are",
          })}
        </div>
      ) : null}

      {/* Partial failure banner */}
      {!isCancelledProject && failedShots.length > 0 ? (
        <div
          role="alert"
          data-testid="partial-failure-banner"
          className="rounded-lg border border-risk-line bg-risk-soft px-md py-sm text-body-sm text-risk"
        >
          {interpolate(m.partialFailureBanner, {
            failed: formatCredits(locale, failedShots.length),
            failedShotWord: pluralEn(failedShots.length, "shot"),
            completed: formatCredits(locale, completedShots.length),
            completedShotWord: pluralEn(completedShots.length, "shot"),
            remainVerb: completedShots.length === 1 ? "remains" : "remain",
          })}
        </div>
      ) : null}

      {/* Four-gate progress stepper */}
      <GateStepper
        gates={project.gates}
        disabled={data.isTerminal}
        onApprove={(gateKey) => {
          void data
            .decideGate(gateKey, "approved")
            .then(() => {
              const label =
                gateKey === "script"
                  ? m.gateScript
                  : gateKey === "keyframes"
                    ? m.gateKeyframes
                    : gateKey === "clips"
                      ? m.gateClips
                      : m.gateFinal;
              setNotice({
                text: interpolate(m.actionSuccessGateApproved, { gate: label }),
                tone: "info",
              });
            })
            .catch(showFailureNotice);
        }}
        onRequestRevise={(gateKey) => setReviseGateKey(gateKey)}
      />

      {/* Horizontal storyboard strip or draft storyboard review */}
      {draftFlow.isDraftWithoutShots && (draftFlow.activeJobId || draftFlow.isStarting) ? (
        <Suspense fallback={<SkeletonCard variant="workspace" />}>
          <StoryboardReviewSection
            projectId={project.id}
            productId={project.product_id ?? null}
            jobDetail={draftFlow.jobDetail}
            isStarting={draftFlow.isStarting}
            isPromoting={draftFlow.isPromoting}
            flowErrorCode={draftFlow.flowErrorCode}
            onRegenerate={draftFlow.regenerateStoryboard}
            onApproveAndPromote={draftFlow.approveAndPromote}
          />
        </Suspense>
      ) : (
        <StoryboardStrip
          shots={data.shots}
          totalDurationSeconds={data.totalDurationSeconds}
          selectedShotIds={selectedShotIds}
          activeDrawerShotId={drawerOpen ? selectedShotId : null}
          isLegacyReadOnly={project.is_legacy_single_clip}
          submittingShotIds={data.submittingShotIds}
          shotProgress={data.shotProgress}
          liveAnnouncement={liveAnnouncement}
          onToggleSelect={handleToggleSelect}
          onToggleSelectAll={handleToggleSelectAll}
          onOpenDetail={handleOpenDetail}
          showAvatarFeatures={Boolean(data.metadata?.feature_flags?.avatar_dubbing)}
          onGenerateShot={handleGenerateShot}
          onRegenerateShot={handleRegenerateShotFromCard}
          onCancelShot={handleCancelShot}
          onMoveShot={handleMoveShot}
          onReorderDrag={handleReorderDrag}
          onOpenAddShot={() => setAddShotOpen(true)}
          emptyDescription={
            draftFlow.isDraftWithoutShots && project.product_id
              ? m.draftEmptyWithProductDesc
              : undefined
          }
          emptyActionSlot={
            draftFlow.isDraftWithoutShots && project.product_id ? (
              <div className="flex flex-col items-center gap-sm">
                <div className="flex flex-wrap items-center justify-center gap-sm">
                  <PrimaryButton
                    size="sm"
                    loading={draftFlow.isStarting}
                    onClick={() => draftFlow.startGeneration()}
                    data-testid="btn-draft-generate-storyboard"
                  >
                    <Sparkles className="h-3.5 w-3.5" aria-hidden="true" />
                    <span>{m.draftGenerateStoryboardBtn}</span>
                  </PrimaryButton>
                  <SecondaryButton asChild size="sm">
                    <Link
                      to={`/products/${project.product_id}?projectId=${encodeURIComponent(project.id)}`}
                      className="no-underline"
                    >
                      <span>{m.draftReviewSellingPointsLink}</span>
                      <ExternalLink className="h-3.5 w-3.5" aria-hidden="true" />
                    </Link>
                  </SecondaryButton>
                </div>
                {draftFlow.flowErrorCode ? (
                  <p role="alert" className="m-0 text-label-sm text-risk">
                    {mapDraftStoryboardErrorCode(draftFlow.flowErrorCode, m)}
                  </p>
                ) : null}
              </div>
            ) : undefined
          }
          onBatchGenerate={() => {
            for (const id of selectedShotIds) {
              const target = data.shots.find((s) => s.id === id);
              if (!target) continue;
              if (target.status === "failed" || target.status === "succeeded") {
                handleRegenerateShot(id);
              } else if (target.status === "pending" || target.status === "cancelled") {
                handleGenerateShot(id);
              }
            }
          }}
          onOpenBatchDelete={() => setBatchDeleteOpen(true)}
        />
      )}

      {/* Final video delivery & 13-check quality review */}
      {showFinalSection ? (
        <FinalDeliverySection
          project={project}
          review={data.review}
          envelope={data.envelope}
          captionText={data.shots[0]?.caption_text}
          onOpenDeliveryInfo={() => setDeliveryInfoOpen(true)}
          onNotify={(text, tone = "info") => setNotice({ text, tone })}
          showMultiAspectButton={Boolean(data.metadata?.feature_flags?.multi_aspect_ratio)}
          onOpenMultiAspect={() => setMultiAspectOpen(true)}
          showAvatarFeatures={Boolean(data.metadata?.feature_flags?.avatar_dubbing)}
        />
      ) : null}

      {multiAspectOpen && data.metadata?.feature_flags?.multi_aspect_ratio ? (
        <Suspense fallback={null}>
          <MultiAspectDrawer
            open={multiAspectOpen}
            onClose={() => setMultiAspectOpen(false)}
            sourceProject={project}
            shotCount={data.shots.length}
            onNotify={(text, tone = "info") => setNotice({ text, tone })}
          />
        </Suspense>
      ) : null}

      {/* Shot detail drawer */}
      <ShotDetailDrawer
        key={drawerOpen && activeShot ? activeShot.id : "drawer-closed"}
        projectId={projectId}
        productId={project.product_id}
        shot={activeShot}
        open={drawerOpen}
        hasFinalVideo={Boolean(project.final_video_url)}
        isLegacyReadOnly={project.is_legacy_single_clip}
        metadata={data.metadata}
        singleShotEstimate={singleShotEstimate}
        provisional={data.estimate?.provisional ?? project.provisional}
        isSaving={data.updateShotMutation.isPending}
        isSubmittingRegen={Boolean(activeShot && data.submittingShotIds[activeShot.id])}
        saveError={data.updateShotMutation.error}
        onClose={handleCloseDrawer}
        onSave={handleSaveShot}
        onRegenerate={handleRegenerateShot}
        onGenerate={handleGenerateShot}
        onRequestDelete={(shot) => setDeleteTarget(shot)}
      />

      {/* Dialogs */}
      <WorkspaceConfirmDialog
        open={cancelOpen}
        onOpenChange={setCancelOpen}
        title={m.cancelDialogTitle}
        description={m.cancelDialogDesc}
        variant="destructive"
        confirmLabel={m.cancelDialogConfirm}
        cancelLabel={m.goBackLabel}
        onConfirm={() => {
          setCancelOpen(false);
          void data
            .cancelProject()
            .then(() => setNotice({ text: m.actionSuccessCancel, tone: "info" }))
            .catch(showFailureNotice);
        }}
      />

      <WorkspaceConfirmDialog
        open={Boolean(deleteTarget)}
        onOpenChange={(next) => {
          if (!next) setDeleteTarget(null);
        }}
        title={interpolate(m.deleteShotDialogTitle, {
          position: deleteTarget?.position ?? 1,
        })}
        description={m.deleteShotDialogDesc}
        variant="destructive"
        confirmLabel={m.deleteShotDialogConfirm}
        cancelLabel={m.goBackLabel}
        onConfirm={() => {
          const target = deleteTarget;
          setDeleteTarget(null);
          if (!target) return;
          if (selectedShotId === target.id) setDrawerOpen(false);
          data.deleteShotMutation.mutate(target.id, { onError: showFailureNotice });
        }}
      />

      <WorkspaceConfirmDialog
        open={batchDeleteOpen}
        onOpenChange={setBatchDeleteOpen}
        title={interpolate(m.batchDeleteDialogTitle, {
          count: selectedShotIds.length,
          shotWord: pluralEn(selectedShotIds.length, "shot"),
        })}
        description={m.batchDeleteDialogDesc}
        variant="destructive"
        confirmLabel={m.deleteShotDialogConfirm}
        cancelLabel={m.goBackLabel}
        onConfirm={() => {
          const ids = [...selectedShotIds];
          setBatchDeleteOpen(false);
          setSelectedShotIds([]);
          for (const id of ids) {
            data.deleteShotMutation.mutate(id, { onError: showFailureNotice });
          }
        }}
      />

      <GateReviseDialog
        gateKey={reviseGateKey}
        open={Boolean(reviseGateKey)}
        onOpenChange={(next) => {
          if (!next) setReviseGateKey(null);
        }}
        onSubmit={(gateKey, rationale) => {
          void data
            .decideGate(gateKey, "revise", rationale)
            .then(() => {
              const label =
                gateKey === "script"
                  ? m.gateScript
                  : gateKey === "keyframes"
                    ? m.gateKeyframes
                    : gateKey === "clips"
                      ? m.gateClips
                      : m.gateFinal;
              setNotice({
                text: interpolate(m.actionSuccessGateRevised, { gate: label }),
                tone: "info",
              });
            })
            .catch(showFailureNotice);
        }}
      />

      <AssembleDialog
        open={assembleOpen}
        metadata={data.metadata}
        onOpenChange={setAssembleOpen}
        onConfirm={(input) => {
          void data
            .assembleVideo(input)
            .then((res) => {
              if (res) setNotice({ text: m.actionSuccessAssemble, tone: "info" });
            })
            .catch(showFailureNotice);
        }}
      />

      <AddShotDialog
        open={addShotOpen}
        position={data.shots.length + 1}
        metadata={data.metadata}
        onOpenChange={setAddShotOpen}
        onSubmit={(input) => {
          data.createShotMutation.mutate(input, { onError: showFailureNotice });
        }}
      />

      <BudgetOverrideDialog
        open={budgetOpen}
        onOpenChange={setBudgetOpen}
        onSubmit={(input) => {
          void data
            .overrideBudget(input)
            .then(() => setNotice({ text: m.actionSuccessBudget, tone: "info" }))
            .catch(showFailureNotice);
        }}
      />

      <DeliveryInfoDialog
        open={deliveryInfoOpen}
        envelope={data.envelope}
        onOpenChange={setDeliveryInfoOpen}
      />
    </div>
  );
}

export default ProjectWorkspacePage;
