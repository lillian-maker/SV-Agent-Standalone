import {
  AlertCircle,
  Check,
  ExternalLink,
  RefreshCw,
  SlidersHorizontal,
  Sparkles,
  X,
} from "lucide-react";
import { useEffect, useMemo, useRef, useState } from "react";
import { Link } from "react-router-dom";

import { NeutralBadge, RiskBadge } from "../../../../components/ui/Badge";
import { PrimaryButton, SecondaryButton } from "../../../../components/ui/Button";
import { Card } from "../../../../components/ui/Card";
import { SkeletonCard } from "../../../../components/ui/SkeletonCard";
import { SurfaceWell } from "../../../../components/ui/SurfaceWell";
import { cn } from "../../../../lib/utils";
import { pluralEn } from "../../../shared/pluralize";
import type {
  StudioStoryboardGenerationDetailOutput,
  StudioStoryboardShotPreview,
} from "../../shared/types";
import { mapDraftStoryboardErrorCode } from "../hooks/useDraftStoryboardFlow";
import { interpolate, useWorkspaceMessages } from "../workspaceMessages";

export interface StoryboardReviewSectionProps {
  projectId: string;
  productId: string | null;
  jobDetail: StudioStoryboardGenerationDetailOutput | null;
  isStarting: boolean;
  isPromoting: boolean;
  flowErrorCode: string | null;
  onRegenerate: () => void;
  onApproveAndPromote: (storyboardId: string) => void;
}

export function StoryboardReviewSection({
  projectId,
  productId,
  jobDetail,
  isStarting,
  isPromoting,
  flowErrorCode,
  onRegenerate,
  onApproveAndPromote,
}: StoryboardReviewSectionProps) {
  const m = useWorkspaceMessages();
  const [drawerShotPosition, setDrawerShotPosition] = useState<number | null>(null);
  const drawerTriggerRef = useRef<HTMLElement | null>(null);
  const closeBtnRef = useRef<HTMLButtonElement | null>(null);

  const effectiveProductId = jobDetail?.product_id ?? productId;
  const storyboard = jobDetail?.storyboard ?? null;
  const isStale = storyboard?.approval_status === "stale";
  const staleFactIdSet = useMemo(
    () => new Set(storyboard?.stale_fact_ids ?? []),
    [storyboard?.stale_fact_ids],
  );

  const activeShot: StudioStoryboardShotPreview | null = useMemo(() => {
    if (!storyboard || drawerShotPosition === null) return null;
    return storyboard.shots.find((s) => s.position === drawerShotPosition) ?? null;
  }, [storyboard, drawerShotPosition]);

  useEffect(() => {
    if (!activeShot) return;
    closeBtnRef.current?.focus();
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === "Escape") {
        event.preventDefault();
        setDrawerShotPosition(null);
        drawerTriggerRef.current?.focus?.();
      }
    };
    document.addEventListener("keydown", onKeyDown);
    return () => document.removeEventListener("keydown", onKeyDown);
  }, [activeShot]);

  const state = jobDetail?.state;
  const isGeneratingState =
    isStarting || !jobDetail || state === "queued" || state === "generating" || state === "validating";

  if (isGeneratingState) {
    const stateLabel =
      state === "generating"
        ? m.sbStateGenerating
        : state === "validating"
          ? m.sbStateValidating
          : m.sbStateQueued;
    return (
      <Card
        className="flex flex-col gap-md"
        as="section"
        data-testid="storyboard-review-generating"
      >
        <div className="flex flex-wrap items-center justify-between gap-sm">
          <div className="flex flex-wrap items-center gap-sm">
            <Sparkles className="h-4 w-4 text-primary" aria-hidden="true" />
            <h2 className="m-0 text-card-title text-on-surface">{m.sbGeneratingTitle}</h2>
            <NeutralBadge>{stateLabel}</NeutralBadge>
          </div>
          <NeutralBadge>{m.sbReviewZeroCreditBadge}</NeutralBadge>
        </div>
        <p className="m-0 text-body-sm text-on-surface-body">{m.sbGeneratingZeroCreditNotice}</p>
        <div className="grid grid-cols-1 gap-md sm:grid-cols-2 lg:grid-cols-4">
          <SkeletonCard variant="list" />
          <SkeletonCard variant="list" />
          <SkeletonCard variant="list" />
          <SkeletonCard variant="list" />
        </div>
      </Card>
    );
  }

  if (state === "failed" || state === "validation_failed") {
    const errorMessage = mapDraftStoryboardErrorCode(jobDetail?.error_code, m);
    const needsFactsLink = jobDetail?.error_code === "FACTS_NOT_READY" && Boolean(effectiveProductId);
    return (
      <Card
        className="flex flex-col gap-md"
        as="section"
        data-testid="storyboard-review-failed"
      >
        <div className="flex items-start gap-sm rounded-lg border border-risk-line bg-risk-soft px-md py-md text-risk">
          <AlertCircle className="mt-0.5 h-5 w-5 shrink-0" aria-hidden="true" />
          <div className="flex flex-col gap-xs">
            <h2 className="m-0 text-card-title text-risk">{m.sbFailedTitle}</h2>
            <p className="m-0 text-body-sm text-risk" data-testid="storyboard-review-error-text">
              {errorMessage}
            </p>
          </div>
        </div>
        <div className="flex flex-wrap items-center gap-sm">
          <PrimaryButton
            size="sm"
            loading={isStarting}
            onClick={onRegenerate}
            data-testid="btn-retry-storyboard"
          >
            <RefreshCw className="h-3.5 w-3.5" aria-hidden="true" />
            <span>{m.sbFailedRetryBtn}</span>
          </PrimaryButton>
          {needsFactsLink ? (
            <SecondaryButton asChild size="sm">
              <Link
                to={`/products/${effectiveProductId}?projectId=${encodeURIComponent(projectId)}`}
                className="no-underline"
              >
                <span>{m.draftReviewSellingPointsLink}</span>
                <ExternalLink className="h-3.5 w-3.5" aria-hidden="true" />
              </Link>
            </SecondaryButton>
          ) : null}
        </div>
      </Card>
    );
  }

  if (!storyboard) {
    return null;
  }

  const totalSeconds = storyboard.shots.reduce((sum, s) => sum + s.duration_seconds, 0);
  const inlineFlowError = flowErrorCode ? mapDraftStoryboardErrorCode(flowErrorCode, m) : null;

  return (
    <Card
      className="flex flex-col gap-md"
      as="section"
      aria-labelledby="storyboard-review-heading"
      data-testid="storyboard-review-section"
    >
      <div className="flex flex-wrap items-center justify-between gap-sm">
        <div className="flex flex-wrap items-center gap-sm">
          <h2 id="storyboard-review-heading" className="m-0 text-card-title text-on-surface">
            {m.sbReviewHeading}
          </h2>
          <span className="text-caption text-on-surface-muted tabular-nums">
            {interpolate(m.sbReviewSubheading, {
              count: storyboard.shots.length,
              shotWord: pluralEn(storyboard.shots.length, "shot"),
              seconds: totalSeconds,
            })}
          </span>
          <NeutralBadge>{m.sbReviewZeroCreditBadge}</NeutralBadge>
        </div>

        <div className="flex flex-wrap items-center gap-sm">
          {effectiveProductId ? (
            <SecondaryButton asChild size="sm">
              <Link
                to={`/products/${effectiveProductId}?projectId=${encodeURIComponent(projectId)}`}
                className="no-underline"
              >
                <span>{m.draftReviewSellingPointsLink}</span>
                <ExternalLink className="h-3.5 w-3.5" aria-hidden="true" />
              </Link>
            </SecondaryButton>
          ) : null}
          <SecondaryButton
            size="sm"
            loading={isStarting}
            onClick={onRegenerate}
            data-testid="btn-regenerate-storyboard"
            className="hidden md:inline-flex"
          >
            <RefreshCw className="h-3.5 w-3.5" aria-hidden="true" />
            <span>{m.sbReviewRegenerateBtn}</span>
          </SecondaryButton>
          <PrimaryButton
            size="sm"
            disabled={isStale}
            loading={isPromoting}
            onClick={() => onApproveAndPromote(storyboard.id)}
            data-testid="btn-approve-storyboard"
            className="hidden md:inline-flex"
          >
            <Check className="h-3.5 w-3.5" aria-hidden="true" />
            <span>{isPromoting ? m.sbReviewApprovingBtn : m.sbReviewApproveBtn}</span>
          </PrimaryButton>
        </div>
      </div>

      <p className="m-0 rounded-md bg-surface-soft px-md py-sm text-caption text-on-surface-body md:hidden">
        {m.sbReviewMobileReadOnlyNotice}
      </p>

      {isStale ? (
        <div
          role="alert"
          data-testid="storyboard-stale-banner"
          className="flex items-start gap-sm rounded-lg border border-risk-line bg-risk-soft px-md py-sm text-risk"
        >
          <AlertCircle className="mt-0.5 h-4 w-4 shrink-0" aria-hidden="true" />
          <div className="flex flex-col gap-xs">
            <strong className="text-label-sm font-semibold text-risk">{m.sbStaleBannerTitle}</strong>
            <span className="text-caption text-on-surface-body">{m.sbStaleBannerDesc}</span>
          </div>
        </div>
      ) : null}

      {inlineFlowError ? (
        <div
          role="alert"
          data-testid="storyboard-flow-error"
          className="rounded-md border border-risk-line bg-risk-soft px-md py-sm text-label-sm text-risk"
        >
          {inlineFlowError}
        </div>
      ) : null}

      <div
        className="flex flex-row gap-md overflow-x-auto pb-sm snap-x snap-mandatory"
        data-testid="storyboard-preview-strip"
      >
        {storyboard.shots.map((shot) => {
          const shotHasStale = shot.bound_facts.some(
            (f) => f.status === "rejected" || f.status === "proposed" || staleFactIdSet.has(f.fact_id),
          );
          return (
            <article
              key={shot.position}
              className={cn(
                "flex min-w-64 max-w-72 shrink-0 snap-start flex-col gap-sm rounded-lg border bg-surface p-md",
                drawerShotPosition === shot.position
                  ? "border-primary shadow-card"
                  : shotHasStale
                    ? "border-risk-line"
                    : "border-border",
              )}
              data-testid={`storyboard-preview-card-${shot.position}`}
            >
              <div className="flex items-center justify-between gap-xs">
                <span className="text-label font-semibold text-on-surface">
                  {interpolate(m.sbReviewShotLabel, { position: shot.position })}
                </span>
                <NeutralBadge className="tabular-nums">
                  {`${shot.duration_seconds}${m.secondsUnit}`}
                </NeutralBadge>
              </div>
              <p className="m-0 line-clamp-2 text-body-sm text-on-surface-body">
                {shot.visual_prompt}
              </p>
              <SurfaceWell className="flex flex-col gap-xs p-sm">
                <span className="text-caption text-on-surface-muted">{m.sbReviewDrawerVoiceoverLabel}</span>
                <p className="m-0 line-clamp-2 text-body-sm text-on-surface">{shot.voiceover_text}</p>
              </SurfaceWell>
              <div className="mt-auto flex items-center justify-between gap-xs pt-xs">
                {shotHasStale ? (
                  <RiskBadge>{m.statusFactRejected}</RiskBadge>
                ) : (
                  <NeutralBadge>
                    {interpolate(m.sbReviewShotFactsCount, {
                      count: shot.bound_facts.length,
                      pointWord: pluralEn(shot.bound_facts.length, "point"),
                    })}
                  </NeutralBadge>
                )}
                <SecondaryButton
                  size="sm"
                  data-testid={`btn-open-preview-shot-${shot.position}`}
                  onClick={(event) => {
                    drawerTriggerRef.current = event.currentTarget;
                    setDrawerShotPosition(shot.position);
                  }}
                >
                  <SlidersHorizontal className="h-3.5 w-3.5" aria-hidden="true" />
                  <span>{m.sbReviewShotOpenDrawer}</span>
                </SecondaryButton>
              </div>
            </article>
          );
        })}
      </div>

      {activeShot ? (
        <div className="studio-z-drawer fixed inset-0 flex justify-end overflow-hidden">
          <div
            aria-hidden="true"
            className="studio-backdrop absolute inset-0"
            onClick={() => {
              setDrawerShotPosition(null);
              drawerTriggerRef.current?.focus?.();
            }}
          />
          <div
            role="dialog"
            aria-modal="true"
            aria-labelledby="storyboard-preview-drawer-title"
            data-testid="storyboard-preview-drawer"
            className="relative flex h-full max-h-full min-h-0 w-full max-w-100 flex-col overflow-hidden border-l border-border bg-surface shadow-card"
          >
            <div className="flex items-center justify-between gap-sm border-b border-border px-lg py-md">
              <h3
                id="storyboard-preview-drawer-title"
                className="m-0 text-card-title text-on-surface"
              >
                {interpolate(m.sbReviewDrawerTitle, { position: activeShot.position })}
              </h3>
              <button
                ref={closeBtnRef}
                type="button"
                aria-label={m.sbReviewDrawerCloseLabel}
                onClick={() => {
                  setDrawerShotPosition(null);
                  drawerTriggerRef.current?.focus?.();
                }}
                className="inline-flex h-8 w-8 shrink-0 items-center justify-center rounded-sm border-0 bg-transparent text-on-surface-body cursor-pointer hover:bg-surface-soft hover:text-on-surface focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-primary"
              >
                <X className="h-4 w-4" aria-hidden="true" />
              </button>
            </div>

            <div className="flex flex-1 flex-col gap-md overflow-y-auto px-lg py-md">
              <div className="flex flex-col gap-xs">
                <span className="text-label text-on-surface-body">{m.sbReviewDrawerVisualLabel}</span>
                <SurfaceWell className="p-sm text-body-sm text-on-surface">
                  {activeShot.visual_prompt}
                </SurfaceWell>
              </div>
              <div className="flex flex-col gap-xs">
                <span className="text-label text-on-surface-body">{m.sbReviewDrawerVoiceoverLabel}</span>
                <SurfaceWell className="p-sm text-body-sm text-on-surface">
                  {activeShot.voiceover_text}
                </SurfaceWell>
              </div>
              <div className="flex flex-col gap-xs">
                <span className="text-label text-on-surface-body">{m.sbReviewDrawerCaptionLabel}</span>
                <SurfaceWell className="p-sm text-body-sm text-on-surface">
                  {activeShot.caption_text}
                </SurfaceWell>
              </div>
              <div className="flex flex-col gap-xs">
                <span className="text-label text-on-surface-body">{m.sbReviewDrawerFactsLabel}</span>
                {activeShot.bound_facts.length === 0 ? (
                  <p className="m-0 text-caption text-on-surface-muted">
                    {m.sbReviewDrawerFactsEmpty}
                  </p>
                ) : (
                  <ul className="m-0 flex list-none flex-col gap-xs p-0">
                    {activeShot.bound_facts.map((fact) => {
                      const factStale =
                        fact.status === "rejected" ||
                        fact.status === "proposed" ||
                        staleFactIdSet.has(fact.fact_id);
                      return (
                        <li
                          key={fact.fact_id}
                          className={cn(
                            "flex flex-col gap-xs rounded-md border p-sm",
                            factStale
                              ? "border-risk-line bg-risk-soft"
                              : "border-border bg-surface-soft",
                          )}
                        >
                          <div className="flex items-start justify-between gap-sm">
                            <span className="text-body-sm text-on-surface">{fact.claim}</span>
                            {factStale ? (
                              <RiskBadge>
                                {fact.status === "rejected"
                                  ? m.statusFactRejected
                                  : m.statusFactProposed}
                              </RiskBadge>
                            ) : (
                              <NeutralBadge>
                                {fact.status === "locked"
                                  ? m.statusFactLocked
                                  : m.statusFactConfirmed}
                              </NeutralBadge>
                            )}
                          </div>
                          {effectiveProductId ? (
                            <Link
                              to={`/products/${effectiveProductId}#fact-${encodeURIComponent(fact.fact_id)}`}
                              data-testid={`fact-jump-link-${fact.fact_id}`}
                              className="inline-flex w-fit items-center gap-xs text-caption font-semibold text-primary no-underline hover:underline"
                            >
                              <span>{m.sbReviewDrawerFactJump}</span>
                              <ExternalLink className="h-3 w-3" aria-hidden="true" />
                            </Link>
                          ) : null}
                        </li>
                      );
                    })}
                  </ul>
                )}
              </div>
            </div>
          </div>
        </div>
      ) : null}
    </Card>
  );
}

export default StoryboardReviewSection;
