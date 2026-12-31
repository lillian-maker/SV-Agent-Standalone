import type { ReactNode } from "react";

import { useI18n } from "../../i18n/useI18n";
import { cn } from "../../lib/utils";
import { RiskBadge } from "./Badge";
import { StatusBadge } from "./StatusBadge";
import { SurfaceWell } from "./SurfaceWell";

export interface CreditEstimateBarProps {
  estimatedCredits: number;
  provisional?: boolean;
  availableCredits?: number | null;
  unitNote?: string;
  insufficient?: boolean;
  actionSlot?: ReactNode;
  className?: string;
}

/**
 * Inline credit estimate bar (F0 G-04).
 * Strictly displays API-provided values only — contains zero hardcoded prices or rates.
 * When provisional is true, always displays the provisional steel-blue badge.
 */
export function CreditEstimateBar({
  estimatedCredits,
  provisional = false,
  availableCredits = null,
  unitNote,
  insufficient,
  actionSlot,
  className,
}: CreditEstimateBarProps) {
  const { locale, t } = useI18n();
  const fmt = new Intl.NumberFormat(locale, { maximumFractionDigits: 0 });
  const isInsufficient =
    insufficient ?? (availableCredits !== null && availableCredits < estimatedCredits);

  return (
    <SurfaceWell
      className={cn("flex flex-wrap items-center justify-between gap-md", className)}
    >
      <div className="flex flex-wrap items-center gap-sm">
        <span className="text-label-sm text-on-surface-body">
          {t("common.creditEstimatedLabel")}
        </span>
        <span className="text-kpi-md text-on-surface tabular-nums">
          {fmt.format(estimatedCredits)}
        </span>
        <span className="text-label-sm text-on-surface-body">
          {t("common.creditUnitLabel")}
        </span>

        {provisional ? (
          <StatusBadge variant="provisional">
            {t("common.creditProvisionalBadge")}
          </StatusBadge>
        ) : null}

        {isInsufficient ? (
          <RiskBadge>{t("common.creditInsufficientBadge")}</RiskBadge>
        ) : null}

        {availableCredits !== null ? (
          <span className="text-caption text-on-surface-muted tabular-nums">
            {t("common.creditAvailableLabel")} {fmt.format(availableCredits)} {t("common.creditUnitLabel")}
          </span>
        ) : (
          <span className="text-caption text-on-surface-muted">
            {t("common.creditUnavailableLabel")}
          </span>
        )}

        {unitNote ? (
          <span className="text-caption text-on-surface-muted">{unitNote}</span>
        ) : null}
      </div>

      {actionSlot ? <div className="flex shrink-0 items-center gap-sm">{actionSlot}</div> : null}
    </SurfaceWell>
  );
}
