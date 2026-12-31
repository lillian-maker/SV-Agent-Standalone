import { Check, ChevronDown, Search } from "lucide-react";
import {
  useEffect,
  useId,
  useLayoutEffect,
  useMemo,
  useRef,
  useState,
  type KeyboardEvent,
} from "react";
import { createPortal } from "react-dom";

import { useI18n } from "../../i18n/useI18n";
import { cn } from "../../lib/utils";

export interface SelectOption {
  value: string;
  label: string;
  disabled?: boolean;
}

export interface CustomSelectProps {
  id?: string;
  options: SelectOption[];
  value: string;
  onChange: (nextValue: string) => void;
  placeholder?: string;
  ariaLabel?: string;
  searchable?: boolean;
  disabled?: boolean;
  className?: string;
  testId?: string;
}

/**
 * Custom porcelain select dropdown (source/DESIGN.md §4 & §7).
 * - Strictly zero native <select>.
 * - Portal-mounted popover with max-height: 256px and automatic flip upward near viewport bottom.
 * - Built-in live search automatically enabled when options.length >= 8.
 * - Selected state uses #EEF4FB (primary-soft) + #396397 (primary) check icon.
 * - Full keyboard navigation: ArrowUp/ArrowDown/Home/End/Enter/Space/Escape with focus restore.
 */
export function CustomSelect({
  id,
  options,
  value,
  onChange,
  placeholder,
  ariaLabel,
  searchable,
  disabled = false,
  className,
  testId,
}: CustomSelectProps) {
  const { t } = useI18n();
  const autoId = useId();
  const listboxId = `${id ?? autoId}-listbox`;
  const showSearch = searchable ?? options.length >= 8;

  const [open, setOpen] = useState(false);
  const [query, setQuery] = useState("");
  const [activeIndex, setActiveIndex] = useState(0);

  const triggerRef = useRef<HTMLButtonElement>(null);
  const popoverRef = useRef<HTMLDivElement>(null);
  const searchRef = useRef<HTMLInputElement>(null);

  const selectedOption = options.find((opt) => opt.value === value) ?? null;

  const filteredOptions = useMemo(() => {
    const trimmed = query.trim().toLowerCase();
    if (!trimmed) return options;
    return options.filter((opt) => opt.label.toLowerCase().includes(trimmed));
  }, [options, query]);

  const openMenu = () => {
    if (disabled) return;
    setQuery("");
    const currentIdx = Math.max(
      0,
      options.findIndex((opt) => opt.value === value && !opt.disabled),
    );
    setActiveIndex(currentIdx);
    setOpen(true);
  };

  const closeMenu = (restoreFocus = false) => {
    setOpen(false);
    setQuery("");
    if (restoreFocus) {
      triggerRef.current?.focus();
    }
  };

  const commitSelection = (option: SelectOption | undefined) => {
    if (!option || option.disabled) return;
    onChange(option.value);
    closeMenu(true);
  };

  useLayoutEffect(() => {
    if (!open || !triggerRef.current || !popoverRef.current) return;
    const anchor = triggerRef.current.getBoundingClientRect();
    const pop = popoverRef.current.getBoundingClientRect();
    const margin = 8;
    const maxPopHeight = 256;
    const popHeight = Math.min(pop.height || maxPopHeight, maxPopHeight);

    const spaceBelow = window.innerHeight - anchor.bottom - margin;
    const flipUp = spaceBelow < popHeight && anchor.top - margin > spaceBelow;
    const top = flipUp ? Math.max(margin, anchor.top - popHeight - 4) : anchor.bottom + 4;
    const minWidth = Math.max(anchor.width, 168);
    const left = Math.max(margin, Math.min(anchor.left, window.innerWidth - minWidth - margin));

    popoverRef.current.style.setProperty("--studio-popover-top", `${Math.round(top)}px`);
    popoverRef.current.style.setProperty("--studio-popover-left", `${Math.round(left)}px`);
    popoverRef.current.style.setProperty("--studio-popover-min-w", `${Math.round(minWidth)}px`);
  }, [open, filteredOptions.length]);

  useEffect(() => {
    if (!open) return;
    if (showSearch) {
      searchRef.current?.focus();
    }

    const onPointerDown = (event: MouseEvent) => {
      const target = event.target as Node;
      if (
        !triggerRef.current?.contains(target) &&
        !popoverRef.current?.contains(target)
      ) {
        closeMenu(false);
      }
    };

    const onKey = (event: globalThis.KeyboardEvent) => {
      if (event.key === "Escape") {
        event.preventDefault();
        closeMenu(true);
      }
    };

    document.addEventListener("mousedown", onPointerDown);
    document.addEventListener("keydown", onKey);
    return () => {
      document.removeEventListener("mousedown", onPointerDown);
      document.removeEventListener("keydown", onKey);
    };
  }, [open, showSearch]);

  const moveFocus = (delta: number) => {
    if (filteredOptions.length === 0) return;
    let next = activeIndex;
    for (let i = 0; i < filteredOptions.length; i += 1) {
      next = (next + delta + filteredOptions.length) % filteredOptions.length;
      if (!filteredOptions[next]?.disabled) {
        setActiveIndex(next);
        break;
      }
    }
  };

  const handleKeyboardNav = (event: KeyboardEvent<HTMLElement>) => {
    if (!open) {
      if (event.key === "ArrowDown" || event.key === "ArrowUp" || event.key === "Enter" || event.key === " ") {
        event.preventDefault();
        openMenu();
      }
      return;
    }

    if (event.key === "ArrowDown") {
      event.preventDefault();
      moveFocus(1);
    } else if (event.key === "ArrowUp") {
      event.preventDefault();
      moveFocus(-1);
    } else if (event.key === "Home") {
      event.preventDefault();
      setActiveIndex(0);
    } else if (event.key === "End") {
      event.preventDefault();
      setActiveIndex(Math.max(0, filteredOptions.length - 1));
    } else if (event.key === "Enter") {
      event.preventDefault();
      commitSelection(filteredOptions[activeIndex]);
    } else if (event.key === " " && !showSearch) {
      event.preventDefault();
      commitSelection(filteredOptions[activeIndex]);
    } else if (event.key === "Escape") {
      event.preventDefault();
      event.stopPropagation();
      closeMenu(true);
    }
  };

  return (
    <>
      <button
        ref={triggerRef}
        id={id}
        type="button"
        role="combobox"
        data-testid={testId}
        aria-label={ariaLabel}
        aria-haspopup="listbox"
        aria-expanded={open}
        aria-controls={listboxId}
        disabled={disabled}
        onClick={() => (open ? closeMenu(false) : openMenu())}
        onKeyDown={handleKeyboardNav}
        className={cn(
          "studio-transition-fast inline-flex h-select-height min-w-28 items-center justify-between gap-sm rounded-sm border border-border-strong bg-surface px-tooltip-px text-label-sm whitespace-nowrap text-on-surface transition-colors cursor-pointer hover:border-primary disabled:cursor-not-allowed disabled:opacity-55 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-primary",
          className,
        )}
      >
        <span className={cn("truncate", !selectedOption && "text-on-surface-muted")}>
          {selectedOption ? selectedOption.label : (placeholder ?? t("common.selectPlaceholder"))}
        </span>
        <ChevronDown
          className={cn("h-lg w-lg shrink-0 text-on-surface-muted transition-transform", open && "rotate-180")}
          aria-hidden="true"
        />
      </button>

      {open && typeof document !== "undefined"
        ? createPortal(
            <div
              ref={popoverRef}
              className="studio-popover-pos studio-select-popover studio-z-popover fixed overflow-y-auto rounded-lg border border-border bg-surface p-select-popover-pad shadow-card"
              onKeyDown={handleKeyboardNav}
            >
              {showSearch ? (
                <div className="relative mb-1.5">
                  <Search
                    className="pointer-events-none absolute top-1/2 left-sm h-3.5 w-3.5 -translate-y-1/2 text-on-surface-muted"
                    aria-hidden="true"
                  />
                  <input
                    ref={searchRef}
                    type="search"
                    value={query}
                    aria-label={t("common.searchPlaceholder")}
                    placeholder={t("common.searchPlaceholder")}
                    onChange={(event) => {
                      setQuery(event.target.value);
                      setActiveIndex(0);
                    }}
                    className="h-8 w-full rounded-sm border border-border-strong bg-surface pr-sm pl-7 text-label-sm text-on-surface placeholder:text-on-surface-muted focus:border-primary focus:outline-none"
                  />
                </div>
              ) : null}

              <ul
                id={listboxId}
                role="listbox"
                aria-label={ariaLabel}
                className="m-0 flex list-none flex-col gap-0.5 p-0"
              >
                {filteredOptions.length === 0 ? (
                  <li className="px-tooltip-px py-sm text-label-sm text-on-surface-muted">
                    {t("common.noOptions")}
                  </li>
                ) : (
                  filteredOptions.map((option, idx) => {
                    const selected = option.value === value;
                    const focused = idx === activeIndex;
                    return (
                      <li
                        key={option.value}
                        role="option"
                        aria-selected={selected}
                        aria-disabled={option.disabled || undefined}
                        onMouseEnter={() => setActiveIndex(idx)}
                        onMouseDown={(event) => {
                          event.preventDefault();
                          commitSelection(option);
                        }}
                        className={cn(
                          "flex min-h-select-height cursor-pointer items-center justify-between gap-sm rounded-sm px-tooltip-px py-1.5 text-left text-body-sm select-none",
                          selected
                            ? "bg-primary-soft font-semibold text-primary"
                            : focused
                              ? "bg-surface-soft text-on-surface"
                              : "text-on-surface-body hover:bg-surface-soft",
                          option.disabled && "cursor-not-allowed opacity-55",
                        )}
                      >
                        <span>{option.label}</span>
                        {selected ? <Check className="h-3.5 w-3.5 shrink-0" aria-hidden="true" /> : null}
                      </li>
                    );
                  })
                )}
              </ul>
            </div>,
            document.body,
          )
        : null}
    </>
  );
}
