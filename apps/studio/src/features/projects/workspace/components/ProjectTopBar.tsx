import { ArrowLeft, Film, Layers, Sparkles, XCircle } from "lucide-react";
import { Link } from "react-router-dom";

import { PrimaryButton, SecondaryButton } from "../../../../components/ui/Button";
import { StatusBadge } from "../../../../components/ui/StatusBadge";
import { StickyBar } from "../../../../components/ui/StickyBar";
import { useI18n } from "../../../../i18n/useI18n";
import { formatCredits, getProjectStatusVariant } from "../../shared/statusMap";
import { formatCreditsUnit, pluralEn } from "../../../shared/pluralize";
import type { CreditEstimateOutput, StudioProjectDetailOutput } from "../../shared/types";
import { interpolate, useWorkspaceMessages, type WorkspaceMessages } from "../workspaceMessages";

function projectStatusText(status: string, m: WorkspaceMessages): string {
  switch (status) {
    case "completed":
    case "succeeded":
      return m.statusCompleted;
    case "running":
    case "generating":
      return m.statusRunning;
    case "awaiting_gate":
      return m.statusAwaitingGate;
    case "failed":
      return m.statusFailed;
    case "cancelled":
      return m.statusCancelled;
    case "reconciling":
    case "pending_reconciliation":
      return m.statusReconciling;
    default:
      return m.statusDraft;
  }
}

export interface ProjectTopBarProps {
  project: StudioProjectDetailOutput;
  shotCount: number;
  totalDurationSeconds: number;
  estimate: CreditEstimateOutput | null;
  hasPendingOrFailedShots: boolean;
  allShotsSucceeded: boolean;
  isGenerating: boolean;
  isTerminal: boolean;
  streamStatus: string;
  onGenerateAll: () => void;
  onOpenAssemble: () => void;
  onOpenCancel: () => void;
  onOpenBudgetOverride: () => void;
}

export function ProjectTopBar({
  project,
  shotCount,
  totalDurationSeconds,
  estimate,
  hasPendingOrFailedShots,
  allShotsSucceeded,
  isGenerating,
  isTerminal,
  streamStatus,
  onGenerateAll,
  onOpenAssemble,
  onOpenCancel,
  onOpenBudgetOverride,
}: ProjectTopBarProps) {
  const { locale } = useI18n();
  const m = useWorkspaceMessages();

  const estimatedLabel = estimate
    ? `${formatCredits(locale, estimate.estimated_credits)} ${formatCreditsUnit(locale, estimate.estimated_credits)}`
    : null;

  const streamNotice =
    streamStatus === "reconnecting"
      ? m.streamReconnecting
      : streamStatus === "error"
        ? m.streamFallbackPolling
        : streamStatus === "paused_hidden"
          ? m.streamPausedHidden
          : m.streamLive;

  return (
    <div className="flex flex-col gap-sm">
      <div className="flex flex-wrap items-center justify-between gap-md">
        <div className="flex min-w-0 flex-wrap items-center gap-sm">
          <Link
            to="/projects"
            className="studio-transition-fast inline-flex h-select-height shrink-0 items-center gap-xs rounded-sm border border-border-strong bg-surface px-sm text-label-sm font-medium text-on-surface no-underline hover:bg-surface-soft focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-primary"
          >
            <ArrowLeft className="h-3.5 w-3.5" aria-hidden="true" />
            <span>{m.backToProjects}</span>
          </Link>
          <h1 className="m-0 truncate text-page-title text-on-surface">
            {project.title || m.untitledProject}
          </h1>
          <StatusBadge variant={getProjectStatusVariant(project.status)}>
            {projectStatusText(project.status, m)}
          </StatusBadge>
          {project.fast_mode ? (
            <StatusBadge variant="provisional" data-testid="fast-mode-badge">
              {m.fastModeBadge}
            </StatusBadge>
          ) : null}
          {project.is_archived ? (
            <StatusBadge variant="neutral" showIcon={false}>
              {m.archivedBadge}
            </StatusBadge>
          ) : null}
        </div>

        <span
          className="text-caption text-on-surface-muted"
          role="status"
          data-testid="stream-status-label"
        >
          {streamNotice}
        </span>
      </div>

      {project.is_legacy_single_clip ? (
        <div
          role="status"
          className="rounded-lg border border-chart-steel-tertiary bg-primary-soft px-md py-sm text-body-sm text-primary"
        >
          {m.legacySingleClipNotice}
        </div>
      ) : null}

      <StickyBar className="h-auto min-h-filter-bar-height flex-wrap gap-md py-sm">
        <div className="flex flex-wrap items-center gap-sm">
          <span className="inline-flex items-center gap-xs text-body-sm font-medium text-on-surface tabular-nums">
            <Film className="h-3.5 w-3.5 text-primary" aria-hidden="true" />
            <span>{`${totalDurationSeconds}${m.secondsUnit} · ${project.aspect_ratio} · ${interpolate(m.shotCountLabel, { count: shotCount, shotWord: pluralEn(shotCount, "shot") })}`}</span>
          </span>

          <span className="inline-flex flex-wrap items-center gap-xs rounded-full bg-surface-soft px-sm py-0.5 text-caption font-medium text-on-surface-body tabular-nums">
            <span>
              {interpolate(m.creditsSummaryReserved, {
                value: formatCredits(locale, project.credits_reserved),
              })}
            </span>
            <span aria-hidden="true">·</span>
            <span>
              {interpolate(m.creditsSummarySettled, {
                value: formatCredits(locale, project.credits_settled),
              })}
            </span>
            <span aria-hidden="true">·</span>
            <span>
              {interpolate(m.creditsSummaryReleased, {
                value: formatCredits(locale, project.credits_released),
              })}
            </span>
            <span>{formatCreditsUnit(locale, project.credits_released)}</span>
          </span>

          {project.provisional ? (
            <StatusBadge variant="provisional" showIcon={false}>
              {m.provisionalBadge}
            </StatusBadge>
          ) : null}
        </div>

        <div className="flex flex-wrap items-center gap-sm">
          {!project.is_legacy_single_clip && !isTerminal && hasPendingOrFailedShots ? (
            <PrimaryButton
              size="sm"
              loading={isGenerating}
              disabled={isGenerating}
              onClick={onGenerateAll}
              data-testid="btn-generate-all"
            >
              <Sparkles className="h-3.5 w-3.5" aria-hidden="true" />
              <span>
                {estimatedLabel
                  ? `${m.generateAllButton} (${estimatedLabel}${estimate?.provisional ? ` · ${m.provisionalBadge}` : ""})`
                  : m.generateAllButton}
              </span>
            </PrimaryButton>
          ) : null}

          {!project.is_legacy_single_clip && allShotsSucceeded && project.status !== "completed" ? (
            <PrimaryButton
              size="sm"
              onClick={onOpenAssemble}
              data-testid="btn-assemble-video"
            >
              <Layers className="h-3.5 w-3.5" aria-hidden="true" />
              <span>{m.assembleButton}</span>
            </PrimaryButton>
          ) : null}

          {!isTerminal && !project.is_legacy_single_clip ? (
            <SecondaryButton
              size="sm"
              onClick={onOpenBudgetOverride}
              data-testid="btn-budget-override"
            >
              {m.budgetOverrideButton}
            </SecondaryButton>
          ) : null}

          {!isTerminal ? (
            <SecondaryButton
              size="sm"
              variant="destructive"
              onClick={onOpenCancel}
              data-testid="btn-cancel-project"
            >
              <XCircle className="h-3.5 w-3.5" aria-hidden="true" />
              <span>{m.cancelProjectButton}</span>
            </SecondaryButton>
          ) : null}
        </div>
      </StickyBar>
    </div>
  );
}
