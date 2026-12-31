import type { HTMLAttributes, ReactNode } from "react";

import { cn } from "../../lib/utils";

export interface StickyBarProps extends HTMLAttributes<HTMLDivElement> {
  sticky?: boolean;
  children: ReactNode;
}

/**
 * 50px sticky toolbar / action bar (source/DESIGN.md §4 components.filter-bar & §5).
 */
export function StickyBar({ sticky = true, className, children, ...props }: StickyBarProps) {
  return (
    <div
      className={cn(
        "flex min-h-filter-bar-height flex-wrap items-center justify-between gap-sm rounded-xl border border-border bg-surface px-lg py-sm text-on-surface-body shadow-card",
        sticky && "sticky top-0 studio-z-sticky",
        className,
      )}
      {...props}
    >
      {children}
    </div>
  );
}
