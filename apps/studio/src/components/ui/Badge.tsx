import type { HTMLAttributes, ReactNode } from "react";

import { cn } from "../../lib/utils";

export interface BadgeProps extends HTMLAttributes<HTMLSpanElement> {
  children: ReactNode;
}

/**
 * Risk badge (source/DESIGN.md §4 components.badge-p0).
 * Reserved for failures, compliance blocks, insufficient credits, and destructive warnings.
 */
export function RiskBadge({ className, children, ...props }: BadgeProps) {
  return (
    <span
      role="status"
      className={cn(
        "inline-flex h-badge-height items-center gap-xs rounded-full border border-risk-line bg-risk-soft px-sm text-badge whitespace-nowrap text-risk",
        className,
      )}
      {...props}
    >
      {children}
    </span>
  );
}

/**
 * Neutral badge (source/DESIGN.md §4 components.badge-neutral).
 * Uses #334155 (on-surface-body) on #F3F4F6 (surface-soft) per F0 G-15 (9.41:1 WCAG AA).
 */
export function NeutralBadge({ className, children, ...props }: BadgeProps) {
  return (
    <span
      role="status"
      className={cn(
        "inline-flex h-badge-height items-center gap-xs rounded-full bg-surface-soft px-sm text-badge whitespace-nowrap text-on-surface-body",
        className,
      )}
      {...props}
    >
      {children}
    </span>
  );
}
