import { Check, Minus } from "lucide-react";
import type { ReactNode } from "react";

import { cn } from "../../lib/utils";

export type CheckboxState = boolean | "indeterminate";

export interface CustomCheckboxProps {
  id?: string;
  checked: CheckboxState;
  onChange: (next: boolean) => void;
  label?: ReactNode;
  ariaLabel?: string;
  disabled?: boolean;
  className?: string;
}

/**
 * Custom porcelain checkbox (source/DESIGN.md §4 components.checkbox-custom & §7).
 * Strictly zero native <input type="checkbox">. Uses role="checkbox" with aria-checked.
 */
export function CustomCheckbox({
  id,
  checked,
  onChange,
  label,
  ariaLabel,
  disabled = false,
  className,
}: CustomCheckboxProps) {
  const isIndeterminate = checked === "indeterminate";
  const isChecked = checked === true;
  const isFilled = isChecked || isIndeterminate;

  const handleToggle = () => {
    if (disabled) return;
    onChange(isIndeterminate ? true : !isChecked);
  };

  return (
    <button
      id={id}
      type="button"
      role="checkbox"
      aria-checked={isIndeterminate ? "mixed" : isChecked}
      aria-label={ariaLabel}
      disabled={disabled}
      onClick={handleToggle}
      className={cn(
        "group inline-flex min-h-6 items-center gap-sm border-0 bg-transparent p-0 text-left text-label text-on-surface-body select-none cursor-pointer disabled:cursor-not-allowed disabled:opacity-55 focus-visible:rounded-xs focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-primary",
        className,
      )}
    >
      <span
        aria-hidden="true"
        className={cn(
          "studio-transition-fast inline-flex h-checkbox-size w-checkbox-size shrink-0 items-center justify-center rounded-xs border transition-colors",
          isFilled
            ? "border-primary bg-primary text-on-primary"
            : disabled
              ? "border-comp-neutral-mid bg-surface-soft text-on-primary"
              : "border-on-surface-muted bg-surface text-on-primary group-hover:border-primary",
        )}
      >
        {isIndeterminate ? (
          <Minus className="h-3 w-3" strokeWidth={2.5} />
        ) : isChecked ? (
          <Check className="h-3 w-3" strokeWidth={2.5} />
        ) : null}
      </span>
      {label ? <span>{label}</span> : null}
    </button>
  );
}
