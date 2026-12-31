import {
  AlertCircle,
  ArrowLeft,
  ArrowRight,
  Film,
  Play,
  RefreshCw,
  SlidersHorizontal,
} from "lucide-react";
import { lazy, memo, Suspense, useEffect, useRef, useState, type KeyboardEvent } from "react";

import { PrimaryButton, SecondaryButton } from "../../../../components/ui/Button";
import { CustomCheckbox } from "../../../../components/ui/CustomCheckbox";
import { ProgressBar } from "../../../../components/ui/ProgressBar";
import { StatusBadge } from "../../../../components/ui/StatusBadge";
import { useI18n } from "../../../../i18n/useI18n";
import { cn } from "../../../../lib/utils";
import {
  classifyWorkspaceFailure,
  formatCredits,
  getShotStatusVariant,
} from "../../shared/statusMap";
import { formatCreditsUnit } from "../../../shared/pluralize";
import type { ShotOutput } from "../../shared/types";
import { interpolate, useWorkspaceMessages, type WorkspaceMessages } from "../workspaceMessages";
import { AuthorizedWorkspacePlayer } from "./AuthorizedWorkspacePlayer";
import type { ShotB9Fields } from "../../../talent/w4Fix2Compat";

const LazyShotKindBadge = lazy(() => import("../../../talent/components/ShotKindBadge"));

function shotStatusLabel(status: string, m: WorkspaceMessages): string {
  switch (status) {
    case "succeeded":
    case "completed":
      return m.statusSucceeded;
    case "generating":
    case "regenerating":
      return m.statusGenerating;
    case "queued":
      return m.statusQueued;
    case "failed":
      return m.statusFailed;
    case "reconciling":
    case "pending_reconciliation":
      return m.statusReconciling;
    case "cancelled":
      return m.statusCancelled;
    default:
      return m.statusPending;
  }
}

export interface StoryboardCardProps {
  shot: ShotOutput;
  index: number;
  total: number;
  selected: boolean;
  isDrawerActive: boolean;
  isLegacyReadOnly: boolean;
  isSubmitting: boolean;
  progressPercent?: number;
  estimatedCredits?: number | null;
  provisional?: boolean;
  showAvatarFeatures?: boolean;
  onToggleSelect: (shotId: string, checked: boolean) => void;
  onOpenDetail: (shotId: string, triggerEl: HTMLElement | null) => void;
  onGenerate: (shotId: string) => void;
  onRegenerate: (shotId: string) => void;
  onCancelShot: (shotId: string) => void;
  onMove: (shotId: string, direction: -1 | 1) => void;
  onDragStart: (shotId: string) => void;
  onDropOn: (targetShotId: string) => void;
}

/**
 * Memoized storyboard shot card (F0 G-02).
 * Only re-renders when THIS shot's own props change — regenerating shot 3
 * never flashes or resets sibling cards 1/2/4/5.
 */
function StoryboardCardInner({
  shot,
  index,
  total,
  selected,
  isDrawerActive,
  isLegacyReadOnly,
  isSubmitting,
  progressPercent,
  estimatedCredits,
  provisional = true,
  showAvatarFeatures = false,
  onToggleSelect,
  onOpenDetail,
  onGenerate,
  onRegenerate,
  onCancelShot,
  onMove,
  onDragStart,
  onDropOn,
}: StoryboardCardProps) {
  const { locale } = useI18n();
  const m = useWorkspaceMessages();
  const cardRef = useRef<HTMLElement>(null);
  const [inView, setInView] = useState(typeof IntersectionObserver === "undefined");
  const [imgFailed, setImgFailed] = useState(false);
  const [previewOpen, setPreviewOpen] = useState(false);

  useEffect(() => {
    const node = cardRef.current;
    if (!node || typeof IntersectionObserver === "undefined") {
      return;
    }
    const observer = new IntersectionObserver(
      (entries) => {
        const visible = entries.some((entry) => entry.isIntersecting);
        setInView(visible);
        if (!visible) {
          setPreviewOpen(false);
        }
      },
      { rootMargin: "80px" },
    );
    observer.observe(node);
    return () => observer.disconnect();
  }, []);

  const position = index + 1;
  const isFailed = shot.status === "failed";
  const isReconciling =
    shot.status === "reconciling" || shot.status === "pending_reconciliation";
  const isGenerating = shot.status === "generating" || shot.status === "regenerating";
  const isQueued = shot.status === "queued";
  const isSucceeded = shot.status === "succeeded" || shot.status === "completed";
  const isCancelled = shot.status === "cancelled";

  const failureHeadline =
    isFailed || shot.latest_error_code || shot.latest_user_message
      ? classifyWorkspaceFailure(
          shot.latest_error_code,
          shot.latest_user_message,
          m,
          locale,
        ).headline
      : null;
  const hasKeyframe = Boolean(shot.keyframe_url && inView && !imgFailed);

  const handleCardKeyDown = (event: KeyboardEvent<HTMLElement>) => {
    if (isLegacyReadOnly) return;
    if (event.altKey && event.key === "ArrowLeft" && index > 0) {
      event.preventDefault();
      onMove(shot.id, -1);
    } else if (event.altKey && event.key === "ArrowRight" && index < total - 1) {
      event.preventDefault();
      onMove(shot.id, 1);
    }
  };

  return (
    <article
      ref={cardRef}
      draggable={!isLegacyReadOnly && !isGenerating && !isQueued}
      onDragStart={() => onDragStart(shot.id)}
      onDragOver={(event) => {
        if (!isLegacyReadOnly) event.preventDefault();
      }}
      onDrop={(event) => {
        event.preventDefault();
        if (!isLegacyReadOnly) onDropOn(shot.id);
      }}
      onKeyDown={handleCardKeyDown}
      data-testid={`shot-card-${shot.id}`}
      data-shot-position={String(position)}
      data-shot-status={shot.status}
      className={cn(
        "studio-transition-fast flex w-72 shrink-0 flex-col gap-sm rounded-xl border bg-surface p-md shadow-card snap-start",
        isFailed || isReconciling
          ? "border-risk-line"
          : isDrawerActive
            ? "border-primary"
            : "border-border",
      )}
    >
      {/* Header row */}
      <div className="flex items-center justify-between gap-xs">
        <div className="flex min-w-0 items-center gap-xs">
          {!isLegacyReadOnly ? (
            <CustomCheckbox
              checked={selected}
              onChange={(next) => onToggleSelect(shot.id, next)}
              ariaLabel={interpolate(m.shotSelectLabel, { position })}
            />
          ) : null}
          <span className="truncate text-label font-semibold text-on-surface tabular-nums">
            {`${interpolate(m.shotTitle, { position })} · ${interpolate(m.shotVersionTag, { version: shot.current_version })}`}
          </span>
        </div>

        <div className="flex items-center gap-xs">
          {showAvatarFeatures ? (
            <Suspense fallback={null}>
              <LazyShotKindBadge shotKind={(shot as ShotOutput & ShotB9Fields).shot_kind} />
            </Suspense>
          ) : null}
          <StatusBadge variant={getShotStatusVariant(shot.status)} showIcon={false}>
            {shotStatusLabel(shot.status, m)}
          </StatusBadge>
        </div>
      </div>

      {/* Keyframe preview area (lazy-loaded only when intersecting viewport) */}
      <div
        className={cn(
          "relative flex h-32 w-full items-center justify-center overflow-hidden rounded-lg border",
          isFailed || isReconciling
            ? "border-risk-line bg-risk-soft"
            : isSucceeded
              ? "border-chart-steel-tertiary bg-primary-soft"
              : "border-border bg-surface-canvas",
        )}
      >
        {hasKeyframe ? (
          <img
            src={shot.keyframe_url ?? undefined}
            alt={interpolate(m.shotTitle, { position })}
            loading="lazy"
            onError={() => setImgFailed(true)}
            className="h-full w-full object-cover"
          />
        ) : isFailed || isReconciling ? (
          <AlertCircle className="h-6 w-6 text-risk" aria-hidden="true" />
        ) : (
          <div
            className={cn(
              "flex flex-col items-center gap-xs",
              isSucceeded ? "text-primary" : "text-on-surface-muted",
            )}
          >
            <Film className="h-5 w-5" aria-hidden="true" />
            <span className="text-caption">{m.shotKeyframePlaceholder}</span>
          </div>
        )}

        <span className="pointer-events-none absolute right-sm bottom-sm rounded-xs border border-border bg-surface px-1.5 py-0.5 text-micro text-on-surface tabular-nums">
          {`${shot.duration_seconds}${m.secondsUnit}`}
        </span>
      </div>

      {/* Optional inline clip preview — auto-unmounts when card scrolls out of view */}
      {previewOpen && shot.clip_url && inView ? (
        <AuthorizedWorkspacePlayer
          resourcePath={shot.clip_url}
          aspectRatio="16:9"
          durationSeconds={shot.duration_seconds}
          captionText={shot.caption_text}
          active={inView && previewOpen}
        />
      ) : null}

      {/* Progress bar when generating */}
      {isGenerating ? (
        <ProgressBar
          value={progressPercent ?? 45}
          label={interpolate(m.shotProgressLabel, { position })}
        />
      ) : null}

      {/* Voiceover snippet (data-verbatim preserves exact user copy) */}
      <p
        data-verbatim="true"
        className="m-0 line-clamp-2 min-h-10 text-body-sm text-on-surface-body"
      >
        {shot.voiceover_text || shot.visual_prompt}
      </p>

      {/* Downstream invalidation note */}
      {shot.invalidated_downstream ? (
        <p className="m-0 rounded-sm bg-primary-soft px-sm py-xs text-caption font-medium text-primary">
          {m.shotInvalidatedHint}
        </p>
      ) : null}

      {/* Failure or reconciliation explanation */}
      {isFailed ? (
        <div
          role="alert"
          className="flex flex-col gap-0.5 rounded-sm border border-risk-line bg-risk-soft px-sm py-xs text-caption text-risk"
        >
          <span className="font-semibold">{failureHeadline ?? m.failShotHeadline}</span>
          <span>{m.shotFailedReleasedHint}</span>
        </div>
      ) : null}

      {isReconciling ? (
        <div
          role="alert"
          className="flex flex-col gap-0.5 rounded-sm border border-risk-line bg-risk-soft px-sm py-xs text-caption text-risk"
        >
          <span className="font-semibold">{m.statusReconciling}</span>
          <span>{m.reconcilingShotExplain}</span>
        </div>
      ) : null}

      {/* Meta footer */}
      <div className="flex items-center justify-between gap-xs text-caption text-on-surface-muted tabular-nums">
        <span>{`${formatCredits(locale, shot.credits_used)} ${formatCreditsUnit(locale, shot.credits_used)}`}</span>
        {shot.clip_url && inView ? (
          <button
            type="button"
            onClick={() => setPreviewOpen((prev) => !prev)}
            className="inline-flex items-center gap-xs border-0 bg-transparent p-0 text-caption font-medium text-primary cursor-pointer hover:underline focus-visible:rounded-xs focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-primary"
          >
            <Play className="h-3 w-3" aria-hidden="true" />
            <span>{previewOpen ? m.shotPreviewClipClose : m.shotPreviewClipToggle}</span>
          </button>
        ) : null}
      </div>

      {/* Action buttons */}
      <div className="flex flex-wrap items-center justify-between gap-xs border-t border-border pt-sm">
        <div className="flex flex-wrap items-center gap-xs">
          <SecondaryButton
            size="sm"
            onClick={(event) => onOpenDetail(shot.id, event.currentTarget)}
            data-testid={`shot-edit-${shot.id}`}
          >
            <SlidersHorizontal className="h-3.5 w-3.5" aria-hidden="true" />
            <span>{m.shotEditButton}</span>
          </SecondaryButton>

          {!isLegacyReadOnly && (isGenerating || isQueued) ? (
            <SecondaryButton
              size="sm"
              variant="destructive"
              onClick={() => onCancelShot(shot.id)}
              data-testid={`shot-cancel-${shot.id}`}
            >
              {m.shotCancelButton}
            </SecondaryButton>
          ) : null}

          {!isLegacyReadOnly && !isGenerating && !isQueued && !isReconciling ? (
            isFailed || isSucceeded || isCancelled ? (
              <PrimaryButton
                size="sm"
                loading={isSubmitting}
                disabled={isSubmitting}
                onClick={() => onRegenerate(shot.id)}
                data-testid={`shot-regen-${shot.id}`}
              >
                <RefreshCw className="h-3.5 w-3.5" aria-hidden="true" />
                <span>{m.shotRegenerateButton}</span>
              </PrimaryButton>
            ) : (
              <PrimaryButton
                size="sm"
                loading={isSubmitting}
                disabled={isSubmitting}
                onClick={() => onGenerate(shot.id)}
                data-testid={`shot-gen-${shot.id}`}
              >
                <span>
                  {typeof estimatedCredits === "number"
                    ? `${m.shotGenerateButton} (${formatCredits(locale, estimatedCredits)}${provisional ? ` · ${m.provisionalBadge}` : ""})`
                    : m.shotGenerateButton}
                </span>
              </PrimaryButton>
            )
          ) : null}
        </div>

        {!isLegacyReadOnly ? (
          <div className="flex items-center gap-xs">
            <button
              type="button"
              disabled={index === 0 || isGenerating || isQueued}
              aria-label={interpolate(m.shotMovePrevLabel, { position })}
              onClick={() => onMove(shot.id, -1)}
              data-testid={`shot-move-prev-${shot.id}`}
              className="studio-transition-fast inline-flex h-7 w-7 items-center justify-center rounded-sm border border-border-strong bg-surface text-on-surface cursor-pointer hover:bg-surface-soft disabled:cursor-not-allowed disabled:opacity-45 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-primary"
            >
              <ArrowLeft className="h-3.5 w-3.5" aria-hidden="true" />
            </button>
            <button
              type="button"
              disabled={index >= total - 1 || isGenerating || isQueued}
              aria-label={interpolate(m.shotMoveNextLabel, { position })}
              onClick={() => onMove(shot.id, 1)}
              data-testid={`shot-move-next-${shot.id}`}
              className="studio-transition-fast inline-flex h-7 w-7 items-center justify-center rounded-sm border border-border-strong bg-surface text-on-surface cursor-pointer hover:bg-surface-soft disabled:cursor-not-allowed disabled:opacity-45 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-primary"
            >
              <ArrowRight className="h-3.5 w-3.5" aria-hidden="true" />
            </button>
          </div>
        ) : null}
      </div>
    </article>
  );
}

export const StoryboardCard = memo(StoryboardCardInner);
