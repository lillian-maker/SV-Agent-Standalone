import type { ReactNode } from "react";
import { Link, NavLink } from "react-router-dom";

import { PRODUCT_IDENTITY } from "../../config/productIdentity";
import { useI18n } from "../../i18n/useI18n";
import { cn } from "../../lib/utils";
import { GlassTooltip } from "./GlassTooltip";
import type { NavItemSpec } from "./SidebarRail";

export interface TopbarNarrowProps {
  items: NavItemSpec[];
  accountSlot?: ReactNode;
  preview?: boolean;
  navLabel?: string;
  className?: string;
}

/**
 * Single-row 56px navigation topbar for <1200px viewports (source/DESIGN.md §5).
 * Keeps all 5 primary menu labels visible on one line with zero wrapping and zero overflow.
 */
export function TopbarNarrow({
  items,
  accountSlot,
  preview = false,
  navLabel,
  className,
}: TopbarNarrowProps) {
  const { locale, t } = useI18n();
  const resolvedNavLabel = navLabel ?? t("common.primaryNavLabel");
  const productName =
    locale === "en-US" ? PRODUCT_IDENTITY.display_name_en : PRODUCT_IDENTITY.display_name_zh;

  return (
    <header
      data-testid={preview ? undefined : "studio-topbar-narrow"}
      className={cn(
        "flex h-topbar-height-narrow w-full items-center justify-between gap-sm border-b border-border bg-surface px-lg",
        preview ? "rounded-xl border" : "sticky top-0 studio-z-sticky",
        className,
      )}
    >
      <div className="flex min-w-0 items-center gap-sm">
        <GlassTooltip content={productName} side="bottom">
          <Link
            to="/create"
            aria-label={`${PRODUCT_IDENTITY.short_mark} ${productName}`}
            className="studio-transition-fast inline-flex h-8 w-8 shrink-0 items-center justify-center rounded-sm bg-primary text-micro font-semibold text-on-primary no-underline transition-colors hover:bg-primary-hover focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-primary"
          >
            {PRODUCT_IDENTITY.short_mark}
          </Link>
        </GlassTooltip>

        <nav aria-label={resolvedNavLabel} className="flex items-center gap-xs">
          {items.map((item) => {
            const Icon = item.icon;
            return (
              <NavLink
                key={item.to}
                to={item.to}
                className={({ isActive }) =>
                  cn(
                    "studio-transition-fast inline-flex h-touch-target items-center gap-1.5 rounded-sm px-tooltip-px text-label whitespace-nowrap no-underline transition-colors focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-primary",
                    isActive
                      ? "bg-primary-soft font-semibold text-primary"
                      : "text-on-surface-body hover:bg-surface-soft",
                  )
                }
              >
                <Icon className="h-4 w-4 shrink-0" strokeWidth={1.6} aria-hidden="true" />
                <span>{item.label}</span>
              </NavLink>
            );
          })}
        </nav>
      </div>

      {accountSlot ? <div className="flex shrink-0 items-center gap-sm">{accountSlot}</div> : null}
    </header>
  );
}
