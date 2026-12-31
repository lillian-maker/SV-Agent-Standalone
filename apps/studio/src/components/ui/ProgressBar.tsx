import { useLayoutEffect, useRef } from "react";

import { cn } from "../../lib/utils";

export interface ProgressBarProps {
  value: number;
  max?: number;
  variant?: "default" | "risk";
  label: string;
  className?: string;
}

/**
 * 5px progress bar (source/DESIGN.md §5 bar-height, 06-component-inventory.md §2).
 * Uses CSS custom property via ref to avoid inline style visual literals.
 */
export function ProgressBar({
  value,
  max = 100,
  variant = "default",
  label,
  className,
}: ProgressBarProps) {
  const safeMax = max > 0 ? max : 100;
  const clamped = Math.max(0, Math.min(safeMax, value));
  const percent = (clamped / safeMax) * 100;
  const fillRef = useRef<HTMLDivElement>(null);

  useLayoutEffect(() => {
    fillRef.current?.style.setProperty("--studio-progress", `${percent}%`);
  }, [percent]);

  return (
    <div
      role="progressbar"
      aria-label={label}
      aria-valuemin={0}
      aria-valuemax={safeMax}
      aria-valuenow={Math.round(clamped)}
      className={cn("h-bar-height w-full overflow-hidden rounded-full bg-comp-neutral-soft", className)}
    >
      <div
        ref={fillRef}
        className={cn(
          "studio-progress-fill studio-transition-base h-full rounded-full transition-all",
          variant === "risk" ? "bg-risk-fill" : "bg-chart-steel-primary",
        )}
      />
    </div>
  );
}
