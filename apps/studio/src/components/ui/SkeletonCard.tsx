import { useI18n } from "../../i18n/useI18n";
import { cn } from "../../lib/utils";

export type SkeletonCardVariant = "list" | "workspace" | "table";

export interface SkeletonCardProps {
  variant?: SkeletonCardVariant;
  label?: string;
  className?: string;
}

/**
 * Loading skeleton card (F0 G-03).
 * Uses studio-skeleton-pulse which zeroes duration under prefers-reduced-motion: reduce.
 */
export function SkeletonCard({ variant = "workspace", label, className }: SkeletonCardProps) {
  const { t } = useI18n();
  const ariaLabel = label ?? t("common.loading");

  if (variant === "list") {
    return (
      <div
        role="status"
        aria-busy="true"
        aria-label={ariaLabel}
        className={cn("grid gap-md rounded-xl border border-border bg-surface p-lg shadow-card", className)}
      >
        <div className="studio-skeleton-pulse h-lg w-1/3 rounded-sm bg-surface-soft" />
        <div className="studio-skeleton-pulse h-touch-target w-full rounded-sm bg-surface-soft" />
        <div className="studio-skeleton-pulse h-touch-target w-full rounded-sm bg-surface-soft" />
      </div>
    );
  }

  if (variant === "table") {
    return (
      <div
        role="status"
        aria-busy="true"
        aria-label={ariaLabel}
        className={cn("flex flex-col gap-sm rounded-xl border border-border bg-surface p-lg shadow-card", className)}
      >
        <div className="studio-skeleton-pulse h-xl w-full rounded-sm bg-surface-soft" />
        <div className="studio-skeleton-pulse h-touch-target w-full rounded-sm bg-surface-soft" />
        <div className="studio-skeleton-pulse h-touch-target w-full rounded-sm bg-surface-soft" />
        <div className="studio-skeleton-pulse h-touch-target w-full rounded-sm bg-surface-soft" />
      </div>
    );
  }

  return (
    <div
      role="status"
      aria-busy="true"
      aria-label={ariaLabel}
      className={cn("flex flex-col gap-md rounded-xl border border-border bg-surface p-card-padding shadow-card", className)}
    >
      <div className="studio-skeleton-pulse h-2xl w-1/2 rounded-sm bg-surface-soft" />
      <div className="studio-skeleton-pulse h-lg w-2/3 rounded-sm bg-surface-soft" />
      <div className="grid grid-cols-1 gap-md md:grid-cols-3">
        <div className="studio-skeleton-pulse h-top-card-height rounded-lg bg-surface-soft" />
        <div className="studio-skeleton-pulse h-top-card-height rounded-lg bg-surface-soft" />
        <div className="studio-skeleton-pulse h-top-card-height rounded-lg bg-surface-soft" />
      </div>
    </div>
  );
}
