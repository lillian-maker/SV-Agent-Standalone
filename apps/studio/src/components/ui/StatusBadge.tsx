import { AlertCircle, Check, Info } from "lucide-react";
import type { HTMLAttributes, ReactNode } from "react";

import { cn } from "../../lib/utils";

export type StatusBadgeVariant = "success" | "provisional" | "risk" | "neutral";

export interface StatusBadgeProps extends HTMLAttributes<HTMLSpanElement> {
  variant?: StatusBadgeVariant;
  showIcon?: boolean;
  children: ReactNode;
}

/**
 * Extended status badge (06-component-inventory.md §2, F0 G-14 & G-15).
 * Success and provisional states strictly use steel blue (#396397 on #EEF4FB) — zero green.
 * Neutral state uses on-surface-body (#334155) on surface-soft (#F3F4F6) for WCAG AA 9.41:1.
 */
export function StatusBadge({
  variant = "neutral",
  showIcon = true,
  className,
  children,
  ...props
}: StatusBadgeProps) {
  const styles =
    variant === "success" || variant === "provisional"
      ? "bg-primary-soft text-primary border border-chart-steel-tertiary"
      : variant === "risk"
        ? "bg-risk-soft text-risk border border-risk-line"
        : "bg-surface-soft text-on-surface-body border border-transparent";

  const icon =
    !showIcon ? null : variant === "success" ? (
      <Check className="h-3 w-3 shrink-0" aria-hidden="true" />
    ) : variant === "provisional" ? (
      <Info className="h-3 w-3 shrink-0" aria-hidden="true" />
    ) : variant === "risk" ? (
      <AlertCircle className="h-3 w-3 shrink-0" aria-hidden="true" />
    ) : null;

  return (
    <span
      role="status"
      className={cn(
        "inline-flex h-badge-height items-center gap-xs rounded-full px-sm text-badge whitespace-nowrap",
        styles,
        className,
      )}
      {...props}
    >
      {icon}
      {children}
    </span>
  );
}
