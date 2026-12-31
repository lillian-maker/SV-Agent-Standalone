import { ChevronDown, ChevronUp, X } from "lucide-react";
import { useEffect, useId, useRef, useState, type KeyboardEvent } from "react";
import { Link } from "react-router-dom";

import { useI18n } from "../../i18n/useI18n";
import { cn } from "../../lib/utils";
import { GlassTooltip } from "./GlassTooltip";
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
  collapsed?: boolean;
  onCollapsedChange?: (next: boolean) => void;
  inlinePreview?: boolean;
  regionLabel?: string;
  className?: string;
}

const STATUS_PRIORITY: Record<GlobalTaskStatus, number> = {
  failed: 0,
  pending_reconciliation: 1,
  running: 2,
  completed: 3,
};

/**
 * Floating global background task status bar (F0 G-07).
 * Supports controlled collapse state so ShellLayout keeps expand/collapse consistent across routes.
 */
export function GlobalTaskBar({
  tasks,
  onDismiss,
  defaultCollapsed = false,
  collapsed: controlledCollapsed,
  onCollapsedChange,
  inlinePreview = false,
  regionLabel,
  className,
}: GlobalTaskBarProps) {
  const { t } = useI18n();
  const panelId = useId();
  const pillRef = useRef<HTMLButtonElement>(null);
  const panelRef = useRef<HTMLDivElement>(null);
  const liveRegionRef = useRef<HTMLDivElement>(null);
  const prevFailedIdsRef = useRef<Set<string>>(new Set());

  const [uncontrolledCollapsed, setUncontrolledCollapsed] = useState(defaultCollapsed);
  const isControlled = typeof controlledCollapsed === "boolean";
  const isCollapsed = isControlled ? controlledCollapsed : uncontrolledCollapsed;

  const setCollapsed = (next: boolean) => {
    if (!isControlled) {
      setUncontrolledCollapsed(next);
    }
    onCollapsedChange?.(next);
  };

  const collapseAndRestoreFocus = () => {
    setCollapsed(true);
    queueMicrotask(() => {
      pillRef.current?.focus();
    });
  };

  // Politely announce once whenever a task newly enters failed state while collapsed.
  useEffect(() => {
    const failedTasks = tasks.filter((task) => task.status === "failed");
    const nextFailedIds = new Set(failedTasks.map((task) => task.id));
    const newlyFailed = failedTasks.filter((task) => !prevFailedIdsRef.current.has(task.id));
    prevFailedIdsRef.current = nextFailedIds;

    if (!liveRegionRef.current) return;
    if (!isCollapsed) {
      liveRegionRef.current.textContent = "";
      return;
    }
    if (newlyFailed.length > 0) {
      const titles = newlyFailed.map((task) => task.title).join(t("common.listSeparator"));
      liveRegionRef.current.textContent = t("common.taskBarFailedAnnouncement").replace(
        "{title}",
        titles,
      );
    }
  }, [tasks, isCollapsed, t]);

  const resolvedRegionLabel = regionLabel ?? t("common.taskBarRegionLabel");

  if (tasks.length === 0) return null;

  const failedCount = tasks.filter((task) => task.status === "failed").length;
  const hasRisk = tasks.some(
    (task) => task.status === "failed" || task.status === "pending_reconciliation",
  );
  const sortedBySeverity = [...tasks].sort(
    (a, b) => STATUS_PRIORITY[a.status] - STATUS_PRIORITY[b.status],
  );
  const lead = sortedBySeverity[0];
  const extraCount = tasks.length - 1;

  const pillStatusLabel =
    failedCount > 1
      ? t("common.taskBarPillFailedMany").replace("{count}", String(failedCount))
      : failedCount === 1
        ? t("common.taskBarPillFailed")
        : lead.status === "pending_reconciliation"
          ? t("common.taskBarPillReconciliation")
          : lead.status === "completed"
            ? t("common.taskBarPillCompleted")
            : t("common.taskBarPillRunning");

  const wrapperClass = inlinePreview
    ? cn("w-full max-w-80", className)
    : cn(
        "studio-max-w-taskbar studio-z-toast fixed right-xl bottom-xl flex w-full flex-col gap-sm",
        className,
      );

  const handlePanelKeyDown = (event: KeyboardEvent<HTMLDivElement>) => {
    if (event.key !== "Escape") return;
    if (!panelRef.current?.contains(event.target as Node)) return;
    event.stopPropagation();
    collapseAndRestoreFocus();
  };

  return (
    <section aria-label={resolvedRegionLabel} className={wrapperClass}>
      <div
        ref={liveRegionRef}
        role="status"
        aria-live="polite"
        aria-atomic="true"
        className="sr-only"
      />

      {isCollapsed ? (
        <GlassTooltip content={lead.title} side="top" triggerClassName="w-full">
          <button
            ref={pillRef}
            type="button"
            aria-expanded={false}
            aria-controls={panelId}
            onClick={() => setCollapsed(false)}
            className={cn(
              "flex w-full items-center justify-between gap-sm rounded-full border border-border bg-surface px-md py-sm text-label-sm text-on-surface shadow-card cursor-pointer focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-primary",
              hasRisk ? "border-l-4 border-l-risk-fill" : "border-l-4 border-l-primary",
            )}
          >
            <span className="flex min-w-0 items-center gap-xs">
              <span
                className={cn(
                  "shrink-0 font-semibold whitespace-nowrap",
                  hasRisk ? "text-risk" : "text-primary",
                )}
              >
                {pillStatusLabel}
              </span>
              <span aria-hidden="true" className="shrink-0 text-on-surface-muted">
                ·
              </span>
              <span className="truncate">{lead.title}</span>
              {extraCount > 0 ? (
                <span className="shrink-0 rounded-full bg-surface-soft px-1.5 py-0.5 text-caption font-semibold text-on-surface-body tabular-nums">
                  {`+${extraCount}`}
                </span>
              ) : null}
            </span>
            <span className="inline-flex shrink-0 items-center gap-xs text-primary whitespace-nowrap">
              <span>{t("common.taskBarExpand")}</span>
              <ChevronUp className="h-3.5 w-3.5" aria-hidden="true" />
            </span>
          </button>
        </GlassTooltip>
      ) : (
        <div
          ref={panelRef}
          id={panelId}
          onKeyDown={handlePanelKeyDown}
          className="flex flex-col gap-sm"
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
                  <div className="flex min-w-0 flex-1 flex-wrap items-center gap-xs">
                    <GlassTooltip
                      content={task.title}
                      side="top"
                      triggerClassName="min-w-0 max-w-full"
                    >
                      <span
                        tabIndex={0}
                        className="line-clamp-2 break-words text-label font-semibold text-on-surface focus-visible:rounded-xs focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-primary"
                      >
                        {task.title}
                      </span>
                    </GlassTooltip>
                    <StatusBadge variant={badgeVariant}>{badgeLabel}</StatusBadge>
                  </div>
                  <div className="flex shrink-0 items-center gap-0.5">
                    <button
                      type="button"
                      aria-expanded={true}
                      aria-controls={panelId}
                      aria-label={t("common.taskBarCollapse")}
                      onClick={collapseAndRestoreFocus}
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
        </div>
      )}
    </section>
  );
}
