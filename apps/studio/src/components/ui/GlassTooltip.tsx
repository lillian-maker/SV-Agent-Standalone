import {
  useCallback,
  useEffect,
  useId,
  useLayoutEffect,
  useRef,
  useState,
  type ReactNode,
} from "react";
import { createPortal } from "react-dom";

import { cn } from "../../lib/utils";

export interface GlassTooltipProps {
  content: ReactNode;
  children: ReactNode;
  side?: "top" | "bottom" | "right";
  className?: string;
  triggerClassName?: string;
}

/**
 * Portal-rendered frosted porcelain tooltip (source/DESIGN.md §4 components.tooltip-glass & §7).
 * Triggered on hover and keyboard focus; auto-flips near viewport edges; dismisses on Escape.
 */
export function GlassTooltip({
  content,
  children,
  side = "top",
  className,
  triggerClassName,
}: GlassTooltipProps) {
  const tooltipId = useId();
  const [open, setOpen] = useState(false);
  const triggerRef = useRef<HTMLSpanElement | null>(null);
  const tipRef = useRef<HTMLDivElement | null>(null);

  const show = useCallback(() => setOpen(true), []);
  const hide = useCallback(() => setOpen(false), []);

  useLayoutEffect(() => {
    if (!open || !triggerRef.current || !tipRef.current) return;
    const anchor = triggerRef.current.getBoundingClientRect();
    const tip = tipRef.current.getBoundingClientRect();
    const margin = 8;

    let top = anchor.top - tip.height - margin;
    let left = anchor.left + anchor.width / 2 - tip.width / 2;

    if (side === "right") {
      top = anchor.top + anchor.height / 2 - tip.height / 2;
      left = anchor.right + margin;
      if (left + tip.width > window.innerWidth - margin) {
        left = Math.max(margin, anchor.left - tip.width - margin);
      }
    } else if (side === "bottom") {
      top = anchor.bottom + margin;
      if (top + tip.height > window.innerHeight - margin) {
        top = Math.max(margin, anchor.top - tip.height - margin);
      }
    } else if (top < margin) {
      top = anchor.bottom + margin;
    }

    const clampedLeft = Math.max(margin, Math.min(left, window.innerWidth - tip.width - margin));
    const clampedTop = Math.max(margin, Math.min(top, window.innerHeight - tip.height - margin));

    tipRef.current.style.setProperty("--studio-popover-top", `${Math.round(clampedTop)}px`);
    tipRef.current.style.setProperty("--studio-popover-left", `${Math.round(clampedLeft)}px`);
  }, [open, side, content]);

  useEffect(() => {
    if (!open) return;
    const onGlobalKey = (event: globalThis.KeyboardEvent) => {
      if (event.key === "Escape") {
        setOpen(false);
      }
    };
    window.addEventListener("keydown", onGlobalKey);
    return () => window.removeEventListener("keydown", onGlobalKey);
  }, [open]);

  return (
    <>
      <span
        ref={triggerRef}
        aria-describedby={open ? tooltipId : undefined}
        onMouseEnter={show}
        onMouseLeave={hide}
        onFocus={show}
        onBlur={hide}
        onKeyDown={(event) => {
          if (event.key === "Escape") {
            hide();
          }
        }}
        className={cn("inline-flex", triggerClassName)}
      >
        {children}
      </span>
      {open && typeof document !== "undefined"
        ? createPortal(
            <div
              ref={tipRef}
              id={tooltipId}
              role="tooltip"
              className={cn(
                "studio-popover-pos studio-z-popover pointer-events-none fixed max-w-64 rounded-md border border-border bg-surface px-tooltip-px py-tooltip-py text-caption text-on-surface shadow-card",
                className,
              )}
            >
              {content}
            </div>,
            document.body,
          )
        : null}
    </>
  );
}
