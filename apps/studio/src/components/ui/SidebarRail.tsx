import type { LucideIcon } from "lucide-react";
import type { ReactNode } from "react";
import { Link, NavLink } from "react-router-dom";

import { PRODUCT_IDENTITY } from "../../config/productIdentity";
import { useI18n } from "../../i18n/useI18n";
import { cn } from "../../lib/utils";
import { GlassTooltip } from "./GlassTooltip";

export interface NavItemSpec {
  to: string;
  label: string;
  fullLabel: string;
  icon: LucideIcon;
}

export interface SidebarRailProps {
  items: NavItemSpec[];
  accountSlot?: ReactNode;
  preview?: boolean;
  navLabel?: string;
  className?: string;
}

/**
 * Fixed 68px narrow left navigation rail for >=1200px viewports (source/DESIGN.md §4 & §5).
 * Brand mark reads strictly from config/product-identity.json via PRODUCT_IDENTITY (F0 G-10).
 */
export function SidebarRail({
  items,
  accountSlot,
  preview = false,
  navLabel,
  className,
}: SidebarRailProps) {
  const { locale, t } = useI18n();
  const resolvedNavLabel = navLabel ?? t("common.primaryNavLabel");
  const productName =
    locale === "en-US" ? PRODUCT_IDENTITY.display_name_en : PRODUCT_IDENTITY.display_name_zh;

  return (
    <aside
      className={cn(
        "flex w-rail-width shrink-0 flex-col items-center border-r border-border bg-surface py-md",
        preview ? "min-h-80 rounded-xl border" : "sticky top-0 h-screen studio-z-sticky",
        className,
      )}
    >
      <GlassTooltip content={productName} side="right">
        <Link
          to="/create"
          aria-label={`${PRODUCT_IDENTITY.short_mark} ${productName}`}
          className="studio-transition-fast mb-xl inline-flex h-9 w-9 shrink-0 items-center justify-center rounded-md bg-primary text-badge text-on-primary no-underline transition-colors hover:bg-primary-hover focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-primary"
        >
          {PRODUCT_IDENTITY.short_mark}
        </Link>
      </GlassTooltip>

      <nav aria-label={resolvedNavLabel} className="flex w-full flex-1 flex-col items-center gap-xs">
        {items.map((item) => {
          const Icon = item.icon;
          return (
            <GlassTooltip key={item.to} content={item.fullLabel} side="right">
              <NavLink
                to={item.to}
                aria-label={item.fullLabel}
                className={({ isActive }) =>
                  cn(
                    "studio-transition-fast flex min-h-12 w-15 flex-col items-center justify-center gap-0.5 rounded-sm px-0.5 text-micro whitespace-nowrap no-underline transition-colors focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-primary",
                    isActive
                      ? "bg-primary-soft font-semibold text-primary"
                      : "text-on-surface-body hover:bg-surface-soft",
                  )
                }
              >
                <Icon className="h-4.5 w-4.5 shrink-0" strokeWidth={1.6} aria-hidden="true" />
                <span>{item.label}</span>
              </NavLink>
            </GlassTooltip>
          );
        })}
      </nav>

      {accountSlot ? (
        <div className="mt-auto flex flex-col items-center gap-sm pt-sm">{accountSlot}</div>
      ) : null}
    </aside>
  );
}
