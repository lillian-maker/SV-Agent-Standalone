import { useRef, type KeyboardEvent } from "react";

import { cn } from "../../lib/utils";

export interface SegmentedOption<T extends string = string> {
  value: T;
  label: string;
  disabled?: boolean;
}

export interface SegmentedControlProps<T extends string = string> {
  options: SegmentedOption<T>[];
  value: T;
  onChange: (next: T) => void;
  ariaLabel: string;
  className?: string;
}

/**
 * Segmented control (source/DESIGN.md §4 components.segment-*, F0 G-15).
 * Inactive tabs use on-surface-body (#334155) on surface-soft (#F3F4F6) for WCAG AA 9.41:1.
 * Full roving tabindex with ArrowLeft/ArrowRight/Home/End keyboard navigation.
 */
export function SegmentedControl<T extends string = string>({
  options,
  value,
  onChange,
  ariaLabel,
  className,
}: SegmentedControlProps<T>) {
  const refs = useRef<Array<HTMLButtonElement | null>>([]);
  const activeIdx = Math.max(
    0,
    options.findIndex((item) => item.value === value),
  );

  const focusAndSelect = (index: number) => {
    const target = options[index];
    if (!target || target.disabled) return;
    refs.current[index]?.focus();
    onChange(target.value);
  };

  const handleKeyDown = (event: KeyboardEvent<HTMLButtonElement>, currentIndex: number) => {
    const enabledIndexes = options
      .map((opt, idx) => (opt.disabled ? -1 : idx))
      .filter((idx) => idx >= 0);
    if (enabledIndexes.length === 0) return;

    const pos = enabledIndexes.indexOf(currentIndex);
    if (event.key === "ArrowRight") {
      event.preventDefault();
      focusAndSelect(enabledIndexes[(pos + 1) % enabledIndexes.length]);
    } else if (event.key === "ArrowLeft") {
      event.preventDefault();
      focusAndSelect(enabledIndexes[(pos - 1 + enabledIndexes.length) % enabledIndexes.length]);
    } else if (event.key === "Home") {
      event.preventDefault();
      focusAndSelect(enabledIndexes[0]);
    } else if (event.key === "End") {
      event.preventDefault();
      focusAndSelect(enabledIndexes[enabledIndexes.length - 1]);
    }
  };

  return (
    <div
      role="tablist"
      aria-label={ariaLabel}
      className={cn(
        "inline-flex flex-nowrap items-center gap-xs rounded-md bg-surface-soft p-segment-pad",
        className,
      )}
    >
      {options.map((option, idx) => {
        const selected = option.value === value;
        return (
          <button
            key={option.value}
            ref={(el) => {
              refs.current[idx] = el;
            }}
            type="button"
            role="tab"
            aria-selected={selected}
            tabIndex={idx === activeIdx ? 0 : -1}
            disabled={option.disabled}
            onClick={() => onChange(option.value)}
            onKeyDown={(event) => handleKeyDown(event, idx)}
            className={cn(
              "studio-transition-fast inline-flex h-segment-height items-center justify-center rounded-sm border-0 px-tooltip-px text-label-sm whitespace-nowrap transition-colors cursor-pointer disabled:cursor-not-allowed disabled:opacity-55 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-primary",
              selected
                ? "bg-surface font-semibold text-on-surface"
                : "bg-transparent text-on-surface-body hover:text-on-surface",
            )}
          >
            {option.label}
          </button>
        );
      })}
    </div>
  );
}
