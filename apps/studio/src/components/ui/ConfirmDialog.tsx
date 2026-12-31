import { X } from "lucide-react";
import { useEffect, useId, useRef, type ReactNode } from "react";
import { createPortal } from "react-dom";

import { useI18n } from "../../i18n/useI18n";
import { PrimaryButton, SecondaryButton } from "./Button";

export interface ConfirmDialogProps {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  title: string;
  description: string;
  variant?: "default" | "destructive";
  confirmLabel?: string;
  cancelLabel?: string;
  onConfirm: () => void;
  children?: ReactNode;
}

const FOCUSABLE_SELECTOR =
  'button:not([disabled]), [href], input:not([disabled]), textarea:not([disabled]), [tabindex]:not([tabindex="-1"])';

/**
 * Confirmation modal dialog (06-component-inventory.md §2, F0 G-16).
 * Uses independent #0F172A opacity backdrop layer, focus trap, Escape close, and focus restoration.
 */
export function ConfirmDialog({
  open,
  onOpenChange,
  title,
  description,
  variant = "default",
  confirmLabel,
  cancelLabel,
  onConfirm,
  children,
}: ConfirmDialogProps) {
  const { t } = useI18n();
  const titleId = useId();
  const descId = useId();
  const dialogRef = useRef<HTMLDivElement>(null);
  const previousFocusRef = useRef<HTMLElement | null>(null);

  useEffect(() => {
    if (!open) return;
    previousFocusRef.current =
      document.activeElement instanceof HTMLElement ? document.activeElement : null;

    const focusFirst = () => {
      const first = dialogRef.current?.querySelector<HTMLElement>(FOCUSABLE_SELECTOR);
      first?.focus();
    };
    const timer = window.setTimeout(focusFirst, 0);

    const handleKeyDown = (event: KeyboardEvent) => {
      if (event.key === "Escape") {
        event.preventDefault();
        onOpenChange(false);
        return;
      }
      if (event.key === "Tab" && dialogRef.current) {
        const focusables = [...dialogRef.current.querySelectorAll<HTMLElement>(FOCUSABLE_SELECTOR)];
        if (focusables.length === 0) return;
        const first = focusables[0];
        const last = focusables[focusables.length - 1];
        if (event.shiftKey && document.activeElement === first) {
          event.preventDefault();
          last.focus();
        } else if (!event.shiftKey && document.activeElement === last) {
          event.preventDefault();
          first.focus();
        }
      }
    };

    document.addEventListener("keydown", handleKeyDown);
    return () => {
      window.clearTimeout(timer);
      document.removeEventListener("keydown", handleKeyDown);
      previousFocusRef.current?.focus();
    };
  }, [open, onOpenChange]);

  if (!open || typeof document === "undefined") {
    return null;
  }

  return createPortal(
    <div className="studio-z-modal fixed inset-0 flex items-center justify-center p-xl">
      <div
        aria-hidden="true"
        className="studio-backdrop fixed inset-0"
        onClick={() => onOpenChange(false)}
      />
      <div
        ref={dialogRef}
        role="dialog"
        aria-modal="true"
        aria-labelledby={titleId}
        aria-describedby={descId}
        className="relative z-10 flex w-full max-w-md flex-col gap-md rounded-xl border border-border bg-surface p-xl shadow-card"
      >
        <div className="flex items-start justify-between gap-sm">
          <h2 id={titleId} className="m-0 text-card-title text-on-surface">
            {title}
          </h2>
          <button
            type="button"
            aria-label={t("common.dialogCloseLabel")}
            onClick={() => onOpenChange(false)}
            className="inline-flex h-8 w-8 shrink-0 items-center justify-center rounded-sm border-0 bg-transparent text-on-surface-body cursor-pointer hover:bg-surface-soft hover:text-on-surface focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-primary"
          >
            <X className="h-lg w-lg" aria-hidden="true" />
          </button>
        </div>

        <p id={descId} className="m-0 text-body-sm text-on-surface-body">
          {description}
        </p>

        {children}

        <div className="mt-xs flex flex-wrap items-center justify-end gap-sm">
          <SecondaryButton onClick={() => onOpenChange(false)}>
            {cancelLabel ?? t("common.cancel")}
          </SecondaryButton>
          {variant === "destructive" ? (
            <SecondaryButton
              variant="destructive"
              onClick={() => {
                onConfirm();
                onOpenChange(false);
              }}
            >
              {confirmLabel ?? t("common.confirm")}
            </SecondaryButton>
          ) : (
            <PrimaryButton
              onClick={() => {
                onConfirm();
                onOpenChange(false);
              }}
            >
              {confirmLabel ?? t("common.confirm")}
            </PrimaryButton>
          )}
        </div>
      </div>
    </div>,
    document.body,
  );
}
