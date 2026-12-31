import { Archive, ArchiveRestore, Info } from "lucide-react";
import { Link } from "react-router-dom";

import type { StudioProjectItem } from "./listState";
import { NeutralBadge, RiskBadge } from "../../../components/ui/Badge";
import { SecondaryButton } from "../../../components/ui/Button";
import { Card } from "../../../components/ui/Card";
import { GlassTooltip } from "../../../components/ui/GlassTooltip";
import { ProgressBar } from "../../../components/ui/ProgressBar";
import { StatusBadge } from "../../../components/ui/StatusBadge";
import { formatCreditsUnit, pluralEn } from "../../shared/pluralize";
import { ProjectThumbnail } from "./ProjectThumbnail";
import { formatProjectDate, useProjectListMessages } from "./messages";
import { resolveProjectStatusBadge } from "./projectStatusBadge";

export interface ProjectCardProps {
  project: StudioProjectItem;
  onToggleArchive: (project: StudioProjectItem) => void;
  onNavigate?: () => void;
  isArchiving?: boolean;
}

export function ProjectCard({
  project,
  onToggleArchive,
  onNavigate,
  isArchiving = false,
}: ProjectCardProps) {
  const { locale, t, formatCredits } = useProjectListMessages();
  const badge = resolveProjectStatusBadge(project);
  const isArchived = Boolean(project.is_archived);
  const progressPercent =
    project.shot_count > 0
      ? Math.round((project.completed_shot_count / project.shot_count) * 100)
      : 0;

  return (
    <Card
      as="article"
      compact
      interactive
      data-testid={`project-card-${project.id}`}
      data-archived={isArchived ? "true" : "false"}
      className="flex h-full flex-col gap-sm"
    >
      <Link
        to={`/projects/${project.id}`}
        onClick={onNavigate}
        className="flex flex-1 flex-col gap-sm no-underline focus-visible:rounded-md focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-primary"
      >
        <div className="relative">
          <ProjectThumbnail
            src={project.thumbnail_url}
            alt={project.title}
            fallbackLabel={t("thumbnailFallbackLabel")}
            className="h-32 w-full"
          />
        </div>

        <div className="flex flex-1 flex-col gap-xs">
          <div className="flex flex-wrap items-start justify-between gap-xs">
            <h2 className="m-0 line-clamp-2 flex-1 text-card-title text-on-surface">
              {project.title}
            </h2>
            {badge.kind === "success" ? (
              <StatusBadge variant="success" className="shrink-0">
                {t(badge.labelKey)}
              </StatusBadge>
            ) : badge.kind === "risk" ? (
              <RiskBadge className="shrink-0">{t(badge.labelKey)}</RiskBadge>
            ) : (
              <NeutralBadge className="shrink-0">{t(badge.labelKey)}</NeutralBadge>
            )}
          </div>

          {project.product_title ? (
            <p className="m-0 truncate text-caption text-on-surface-muted">
              {t("productPrefix")}
              {project.product_title}
            </p>
          ) : null}

          <div className="flex flex-wrap items-center gap-xs">
            {project.fast_mode ? (
              <NeutralBadge>{t("fastModeBadge")}</NeutralBadge>
            ) : null}
            {isArchived ? (
              <StatusBadge variant="neutral" showIcon={false}>
                {t("archivedBadge")}
              </StatusBadge>
            ) : null}
          </div>

          <div className="mt-xs flex flex-wrap items-center gap-sm text-caption text-on-surface-body tabular-nums">
            <span>{t("durationTemplate", { n: project.target_duration_seconds })}</span>
            <span>{project.aspect_ratio}</span>
            <span>
              {t("shotsProgressTemplate", {
                done: project.completed_shot_count,
                total: project.shot_count,
                shotWord: pluralEn(project.shot_count, "shot"),
              })}
            </span>
          </div>

          {project.status === "running" ? (
            <ProgressBar
              value={progressPercent}
              label={t("progressLabelTemplate", { title: project.title })}
              className="mt-xs"
            />
          ) : null}

          {project.status === "cancelled" ? (
            <p className="m-0 text-caption text-on-surface-body">{t("cancelledNote")}</p>
          ) : null}

          <div className="mt-auto flex flex-wrap items-center justify-between gap-xs pt-xs text-caption text-on-surface-muted tabular-nums">
            <span className="inline-flex items-center gap-xs">
              <span>
                {t("creditsUsedTemplate", {
                  n: formatCredits(project.credits_used),
                  creditWord: formatCreditsUnit(locale, project.credits_used),
                })}
              </span>
              {project.provisional ? (
                <NeutralBadge>{t("provisionalBadge")}</NeutralBadge>
              ) : null}
            </span>
            <span>{formatProjectDate(project.updated_at)}</span>
          </div>
        </div>
      </Link>

      <div className="flex flex-wrap items-center justify-between gap-xs border-t border-border pt-sm">
        <div className="flex items-center gap-xs">
          {project.status === "pending_reconciliation" ? (
            <GlassTooltip content={t("reconcilingTooltip")}>
              <button
                type="button"
                aria-label={t("reconcilingLabel")}
                className="inline-flex h-7 w-7 items-center justify-center rounded-full border-0 bg-transparent text-on-surface-body cursor-pointer hover:bg-surface-soft hover:text-primary"
              >
                <Info className="h-3.5 w-3.5" aria-hidden="true" />
              </button>
            </GlassTooltip>
          ) : null}
          <Link
            to={`/projects/${project.id}`}
            onClick={onNavigate}
            className="text-label-sm font-semibold text-primary no-underline hover:underline"
          >
            {t("openProjectBtn")}
          </Link>
        </div>

        <SecondaryButton
          size="sm"
          disabled={isArchiving}
          onClick={() => onToggleArchive(project)}
        >
          {isArchived ? (
            <>
              <ArchiveRestore className="h-3.5 w-3.5" aria-hidden="true" />
              <span>{t("unarchiveBtn")}</span>
            </>
          ) : (
            <>
              <Archive className="h-3.5 w-3.5" aria-hidden="true" />
              <span>{t("archiveBtn")}</span>
            </>
          )}
        </SecondaryButton>
      </div>
    </Card>
  );
}
