import { useEffect, useId, useRef, useState } from "react";

import { ApiProblem } from "../../api/http";
import { PrimaryButton, SecondaryButton } from "../../components/ui/Button";
import { SegmentedControl } from "../../components/ui/SegmentedControl";
import { TextInput } from "../../components/ui/TextField";
import type { AssetsMessages } from "./messages";
import type { ReuseAssetPayload } from "./assetsApi";

interface ReuseAssetDialogProps {
  open: boolean;
  defaultTitle: string;
  defaultAspectRatio?: string | null;
  m: AssetsMessages;
  submitting: boolean;
  error: unknown;
  onClose: () => void;
  onSubmit: (payload: ReuseAssetPayload) => void;
}

const FOCUSABLE_SELECTOR =
  'button:not([disabled]), [href], input:not([disabled]), textarea:not([disabled]), [tabindex]:not([tabindex="-1"])';

function toValidAspectRatio(raw: string | null | undefined): "9:16" | "16:9" | "1:1" {
  if (raw === "16:9" || raw === "1:1" || raw === "9:16") return raw;
  return "9:16";
}

export function ReuseAssetDialog({
  open,
  defaultTitle,
  defaultAspectRatio,
  m,
  submitting,
  error,
  onClose,
  onSubmit,
}: ReuseAssetDialogProps) {
  const titleId = useId();
  const descId = useId();
  const dialogRef = useRef<HTMLDivElement>(null);
  const prevFocusRef = useRef<HTMLElement | null>(null);

  const [title, setTitle] = useState(defaultTitle);
  const [duration, setDuration] = useState<"15" | "30">("15");
  const [aspectRatio, setAspectRatio] = useState<"9:16" | "16:9" | "1:1">(
    toValidAspectRatio(defaultAspectRatio),
  );
  const [validationError, setValidationError] = useState<string | null>(null);

  useEffect(() => {
    if (!open) return;
    prevFocusRef.current =
      document.activeElement instanceof HTMLElement ? document.activeElement : null;

    const timer = window.setTimeout(() => {
      const first = dialogRef.current?.querySelector<HTMLElement>(FOCUSABLE_SELECTOR);
      first?.focus();
    }, 0);

    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === "Escape") {
        event.preventDefault();
        event.stopPropagation();
        onClose();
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

    document.addEventListener("keydown", onKeyDown);
    return () => {
      window.clearTimeout(timer);
      document.removeEventListener("keydown", onKeyDown);
      prevFocusRef.current?.focus();
    };
  }, [open, onClose]);

  if (!open) return null;

  const isBlocked =
    error instanceof ApiProblem &&
    (error.problem.status === 403 || error.problem.status === 409);

  const handleSubmit = () => {
    const trimmed = title.trim();
    if (!trimmed) {
      setValidationError(m.reuseTitleRequired);
      return;
    }
    setValidationError(null);
    onSubmit({
      title: trimmed,
      target_duration_seconds: duration === "30" ? 30 : 15,
      aspect_ratio: aspectRatio,
    });
  };

  return (
    <div className="studio-z-modal fixed inset-0 flex items-center justify-center p-xl">
      <div
        aria-hidden="true"
        className="studio-backdrop fixed inset-0"
        onClick={onClose}
      />
      <div
        ref={dialogRef}
        role="dialog"
        aria-modal="true"
        aria-labelledby={titleId}
        aria-describedby={descId}
        className="relative z-10 flex w-full max-w-md flex-col gap-md rounded-xl border border-border bg-surface p-xl shadow-card"
      >
        <div className="flex flex-col gap-xs">
          <h2 id={titleId} className="m-0 text-card-title text-on-surface">
            {m.reuseDialogTitle}
          </h2>
          <p id={descId} className="m-0 text-pretty text-body-sm text-on-surface-body">
            {m.reuseDialogDescription}
          </p>
        </div>

        <TextInput
          label={m.reuseTitleLabel}
          placeholder={m.reuseTitlePlaceholder}
          value={title}
          onChange={(event) => {
            setTitle(event.target.value);
            if (validationError) setValidationError(null);
          }}
          error={validationError ?? undefined}
        />

        <div className="flex flex-col gap-xs">
          <span className="text-label text-on-surface-body">{m.reuseDurationLabel}</span>
          <SegmentedControl
            ariaLabel={m.reuseDurationLabel}
            value={duration}
            onChange={setDuration}
            options={[
              { value: "15", label: m.reuseDuration15 },
              { value: "30", label: m.reuseDuration30 },
            ]}
          />
        </div>

        <div className="flex flex-col gap-xs">
          <span className="text-label text-on-surface-body">{m.reuseAspectLabel}</span>
          <SegmentedControl
            ariaLabel={m.reuseAspectLabel}
            value={aspectRatio}
            onChange={setAspectRatio}
            options={[
              { value: "9:16", label: "9:16" },
              { value: "16:9", label: "16:9" },
              { value: "1:1", label: "1:1" },
            ]}
          />
        </div>

        {error ? (
          <div
            role="alert"
            className="rounded-lg border border-risk-line bg-risk-soft px-md py-sm text-body-sm text-risk"
          >
            {isBlocked ? m.reuseBlockedError : m.reuseErrorFallback}
          </div>
        ) : null}

        <div className="flex flex-wrap items-center justify-end gap-sm pt-xs">
          <SecondaryButton onClick={onClose} disabled={submitting}>
            {m.reuseCancel}
          </SecondaryButton>
          <PrimaryButton loading={submitting} onClick={handleSubmit}>
            {submitting ? m.reuseSubmitting : m.reuseSubmit}
          </PrimaryButton>
        </div>
      </div>
    </div>
  );
}
