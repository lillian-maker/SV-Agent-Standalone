import type { HTMLAttributes, ReactNode } from "react";

import { cn } from "../../lib/utils";

export interface SurfaceWellProps extends HTMLAttributes<HTMLDivElement> {
  children: ReactNode;
}

/**
 * Shallow secondary surface well (source/DESIGN.md §4 components.surface-well).
 * No hard border, no shadow.
 */
export function SurfaceWell({ className, children, ...props }: SurfaceWellProps) {
  return (
    <div
      className={cn(
        "min-w-0 rounded-lg bg-surface-canvas px-well-px py-well-py text-on-surface-body",
        className,
      )}
      {...props}
    >
      {children}
    </div>
  );
}
