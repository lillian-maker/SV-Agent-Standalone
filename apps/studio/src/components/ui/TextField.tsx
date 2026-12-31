import {
  forwardRef,
  useId,
  type InputHTMLAttributes,
  type TextareaHTMLAttributes,
} from "react";

import { cn } from "../../lib/utils";

export interface TextInputProps extends InputHTMLAttributes<HTMLInputElement> {
  label: string;
  hint?: string;
  error?: string;
}

/**
 * Single-line text input aligned with select-trigger border tokens (06-component-inventory.md §2).
 * Forwards ref directly to the underlying <input> element.
 */
export const TextInput = forwardRef<HTMLInputElement, TextInputProps>(function TextInput(
  { id, label, hint, error, className, ...props },
  ref,
) {
  const autoId = useId();
  const inputId = id ?? autoId;
  const descId = hint || error ? `${inputId}-desc` : undefined;

  return (
    <div className="flex flex-col gap-1.5">
      <label htmlFor={inputId} className="text-label text-on-surface-body">
        {label}
      </label>
      <input
        ref={ref}
        id={inputId}
        aria-invalid={error ? true : undefined}
        aria-describedby={descId}
        className={cn(
          "studio-transition-fast h-touch-target w-full rounded-sm border bg-surface px-well-py text-body text-on-surface placeholder:text-on-surface-body transition-colors focus:border-primary focus:outline-none read-only:bg-surface-canvas disabled:cursor-not-allowed disabled:bg-surface-soft disabled:text-on-surface-body disabled:opacity-70",
          error ? "border-risk" : "border-border-strong",
          className,
        )}
        {...props}
      />
      {error ? (
        <p id={descId} role="alert" className="m-0 text-caption text-risk">
          {error}
        </p>
      ) : hint ? (
        <p id={descId} className="m-0 text-caption text-on-surface-muted">
          {hint}
        </p>
      ) : null}
    </div>
  );
});

TextInput.displayName = "TextInput";

export interface TextareaProps extends TextareaHTMLAttributes<HTMLTextAreaElement> {
  label: string;
  hint?: string;
  error?: string;
}

/**
 * Multi-line textarea aligned with select-trigger border tokens (06-component-inventory.md §2).
 * Forwards ref directly to the underlying <textarea> element.
 */
export const Textarea = forwardRef<HTMLTextAreaElement, TextareaProps>(function Textarea(
  { id, label, hint, error, className, rows = 3, ...props },
  ref,
) {
  const autoId = useId();
  const textareaId = id ?? autoId;
  const descId = hint || error ? `${textareaId}-desc` : undefined;

  return (
    <div className="flex flex-col gap-1.5">
      <label htmlFor={textareaId} className="text-label text-on-surface-body">
        {label}
      </label>
      <textarea
        ref={ref}
        id={textareaId}
        rows={rows}
        aria-invalid={error ? true : undefined}
        aria-describedby={descId}
        className={cn(
          "studio-transition-fast min-h-24 w-full resize-y rounded-sm border bg-surface px-well-py py-sm text-body text-on-surface placeholder:text-on-surface-body transition-colors focus:border-primary focus:outline-none read-only:bg-surface-canvas disabled:cursor-not-allowed disabled:bg-surface-soft disabled:text-on-surface-body disabled:opacity-70",
          error ? "border-risk" : "border-border-strong",
          className,
        )}
        {...props}
      />
      {error ? (
        <p id={descId} role="alert" className="m-0 text-caption text-risk">
          {error}
        </p>
      ) : hint ? (
        <p id={descId} className="m-0 text-caption text-on-surface-muted">
          {hint}
        </p>
      ) : null}
    </div>
  );
});

Textarea.displayName = "Textarea";
