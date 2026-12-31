import { ChevronDown, ChevronUp, X } from "lucide-react";
import { useState } from "react";
import { Link } from "react-router-dom";

import { useI18n } from "../../i18n/useI18n";
import { cn } from "../../lib/utils";
import { ProgressBar } from "./ProgressBar";
import { StatusBadge } from "./StatusBadge";

export type GlobalTaskStatus =
  | "running"
  | "completed"
  | "failed"
  | "pending_reconciliation";

export interface GlobalTaskItem {
  id: string;
  projectId: string;
  title: string;
  summary: string;
  progress?: number;
  status: GlobalTaskStatus;
}

export interface GlobalTaskBarProps {
  tasks: GlobalTaskItem[];
  onDismiss?: (taskId: string) => void;
  defaultCollapsed?: boolean;
  inlinePreview?: boolean;
  regionLabel?: string;
  className?: string;
}

/**
 * Floating global background task status bar (F0 G-07).
 * Persists across routes at bottom-right so users can navigate away during long runs.
 */
export function GlobalTaskBar({
  tasks,
  onDismiss,
  defaultCollapsed = false,
  inlinePreview = false,
  regionLabel,
  className,
}: GlobalTaskBarProps) {
  const { t } = useI18n();
  const [collapsed, setCollapsed] = useState(defaultCollapsed);
  const resolvedRegionLabel = regionLabel ?? t("common.taskBarRegionLabel");

  if (tasks.length === 0) return null;

  const hasRisk = tasks.some(
    (task) => task.status === "failed" || task.status === "pending_reconciliation",
  );
  const lead = tasks[0];

  const wrapperClass = inlinePreview
    ? cn("w-full max-w-80", className)
    : cn(
        "studio-max-w-taskbar studio-z-toast fixed right-xl bottom-xl flex w-full flex-col gap-sm",
        className,
      );

  if (collapsed) {
    return (
      <section aria-label={resolvedRegionLabel} className={wrapperClass}>
        <button
          type="button"
          onClick={() => setCollapsed(false)}
          className={cn(
            "flex w-full items-center justify-between gap-sm rounded-full border border-border bg-surface px-md py-sm text-label-sm text-on-surface shadow-card cursor-pointer focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-primary",
            hasRisk ? "border-l-4 border-l-risk-fill" : "border-l-4 border-l-primary",
          )}
        >
          <span className="truncate">{lead.title}</span>
          <span className="inline-flex shrink-0 items-center gap-xs text-primary">
            <span>{t("common.taskBarExpand")}</span>
            <ChevronUp className="h-3.5 w-3.5" aria-hidden="true" />
          </span>
        </button>
      </section>
    );
  }

  return (
    <section
      aria-label={resolvedRegionLabel}
      className={wrapperClass}
    >
      {tasks.map((task) => {
        const isRisk =
          task.status === "failed" || task.status === "pending_reconciliation";
        const badgeVariant = isRisk
          ? "risk"
          : task.status === "completed"
            ? "success"
            : "provisional";
        const badgeLabel =
          task.status === "completed"
            ? t("common.taskBarCompletedBadge")
            : task.status === "failed"
              ? t("common.taskBarFailedBadge")
              : task.status === "pending_reconciliation"
                ? t("common.taskBarReconciliationBadge")
                : t("common.taskBarRunningBadge");

        return (
          <div
            key={task.id}
            role={isRisk ? "alert" : "status"}
            className={cn(
              "flex flex-col gap-1.5 rounded-lg border border-border border-l-4 bg-surface px-md py-well-py shadow-card",
              isRisk ? "border-l-risk-fill" : "border-l-primary",
            )}
          >
            <div className="flex items-start justify-between gap-sm">
              <div className="flex min-w-0 flex-wrap items-center gap-xs">
                <span className="truncate text-label font-semibold text-on-surface">
                  {task.title}
                </span>
                <StatusBadge variant={badgeVariant}>{badgeLabel}</StatusBadge>
              </div>
              <div className="flex shrink-0 items-center gap-0.5">
                <button
                  type="button"
                  aria-label={t("common.taskBarCollapse")}
                  onClick={() => setCollapsed(true)}
                  className="inline-flex h-6 w-6 items-center justify-center rounded-sm border-0 bg-transparent text-on-surface-body cursor-pointer hover:bg-surface-soft hover:text-on-surface focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-primary"
                >
                  <ChevronDown className="h-3.5 w-3.5" aria-hidden="true" />
                </button>
                {onDismiss ? (
                  <button
                    type="button"
                    aria-label={t("common.taskBarDismiss")}
                    onClick={() => onDismiss(task.id)}
                    className="inline-flex h-6 w-6 items-center justify-center rounded-sm border-0 bg-transparent text-on-surface-body cursor-pointer hover:bg-surface-soft hover:text-on-surface focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-primary"
                  >
                    <X className="h-3.5 w-3.5" aria-hidden="true" />
                  </button>
                ) : null}
              </div>
            </div>

            <p className={cn("m-0 text-label-sm", isRisk ? "text-risk" : "text-on-surface-body")}>
              {task.summary}
            </p>

            {typeof task.progress === "number" && task.status === "running" ? (
              <ProgressBar value={task.progress} label={task.title} />
            ) : null}

            <div className="flex items-center justify-end">
              <Link
                to={`/projects/${encodeURIComponent(task.projectId)}`}
                className="text-label-sm font-medium text-primary no-underline hover:underline focus-visible:rounded-xs focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-primary"
              >
                {t("common.taskBarViewProject")}
              </Link>
            </div>
          </div>
        );
      })}
    </section>
  );
}
