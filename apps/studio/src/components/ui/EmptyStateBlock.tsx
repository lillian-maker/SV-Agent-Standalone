import type { LucideIcon } from "lucide-react";
import type { ReactNode } from "react";

import { cn } from "../../lib/utils";
import { PrimaryButton } from "./Button";

export interface EmptyStateBlockProps {
  icon: LucideIcon;
  title: string;
  description: string;
  actionLabel?: string;
  onAction?: () => void;
  actionSlot?: ReactNode;
  className?: string;
}

/**
 * Empty state block (F0 G-08): 40px neutral icon circle + linear icon + description + optional single CTA.
 */
export function EmptyStateBlock({
  icon: Icon,
  title,
  description,
  actionLabel,
  onAction,
  actionSlot,
  className,
}: EmptyStateBlockProps) {
  return (
    <div className={cn("flex flex-col items-center gap-sm px-xl py-2xl text-center", className)}>
      <span className="inline-flex h-10 w-10 shrink-0 items-center justify-center rounded-full bg-surface-soft text-on-surface-body">
        <Icon className="h-5 w-5" aria-hidden="true" />
      </span>
      <h2 className="m-0 text-section-title text-on-surface">{title}</h2>
      <p className="m-0 max-w-md text-body-sm text-on-surface-muted">{description}</p>
      {actionSlot ? (
        <div className="mt-xs">{actionSlot}</div>
      ) : actionLabel && onAction ? (
        <div className="mt-xs">
          <PrimaryButton onClick={onAction}>{actionLabel}</PrimaryButton>
        </div>
      ) : null}
    </div>
  );
}
