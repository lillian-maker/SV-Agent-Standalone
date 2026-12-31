import { useState } from "react";
import { Link } from "react-router-dom";

import type { BatchCreateOutput } from "../../../api/types";
import { SecondaryButton } from "../../../components/ui/Button";
import { CustomCheckbox } from "../../../components/ui/CustomCheckbox";
import { ProgressBar } from "../../../components/ui/ProgressBar";
import { StatusBadge } from "../../../components/ui/StatusBadge";
import { useI18n } from "../../../i18n/useI18n";
import type { BatchMessages } from "../messages";
import { resolveVariantStatus } from "../statusMap";

type VariantItem = BatchCreateOutput["variants"][number];

const INITIAL_WINDOW_SIZE = 24;
const WINDOW_STEP = 24;

export interface VariantCardGridProps {
  variants: VariantItem[];
  selectedIds: string[];
  onToggleSelect: (projectId: string, checked: boolean) => void;
  m: BatchMessages;
}

/**
 * Windowed/incremental grid for up to 100 batch variants to keep DOM light and scroll smooth.
 * Never preloads video streams in list cards.
 */
export function VariantCardGrid({
  variants,
  selectedIds,
  onToggleSelect,
  m,
}: VariantCardGridProps) {
  const { locale } = useI18n();
  const numFmt = new Intl.NumberFormat(locale);
  const [visibleCount, setVisibleCount] = useState(INITIAL_WINDOW_SIZE);

  const visible = variants.slice(0, visibleCount);
  const hasMore = variants.length > visible.length;

  return (
    <div className="flex flex-col gap-md">
      <div className="flex items-center justify-between gap-sm text-caption text-on-surface-muted">
        <span>{`${m.variantsCountSummary}: ${numFmt.format(visible.length)} / ${numFmt.format(variants.length)}`}</span>
      </div>

      <div
        data-testid="batch-variant-grid"
        className="grid grid-cols-1 gap-md md:grid-cols-2 xl:grid-cols-3"
      >
        {visible.map((variant) => {
          const st = resolveVariantStatus(variant.status, m);
          const isSelected = selectedIds.includes(variant.project_id);
          const disableCheck = !isSelected && selectedIds.length >= 4;
          const displayCredits =
            variant.credits_settled > 0 ? variant.credits_settled : variant.credits_reserved;
          return (
            <article
              key={variant.project_id}
              data-testid={`batch-variant-card-${variant.project_id}`}
              className="flex flex-col gap-sm rounded-lg border border-border bg-surface p-md"
            >
              <div className="flex items-start justify-between gap-sm">
                <CustomCheckbox
                  id={`compare-${variant.project_id}`}
                  checked={isSelected}
                  disabled={disableCheck}
                  onChange={(checked) => onToggleSelect(variant.project_id, checked)}
                  label={variant.label}
                />
                <StatusBadge variant={st.variant}>{st.label}</StatusBadge>
              </div>

              <div className="flex items-center justify-between gap-sm text-caption text-on-surface-muted">
                <span>{variant.aspect_ratio}</span>
                <span>{`${numFmt.format(displayCredits)} ${m.batchCreditsUnit}`}</span>
              </div>

              <ProgressBar
                value={st.progress}
                variant={st.variant === "risk" ? "risk" : "default"}
                label={variant.label}
              />

              <div className="flex items-center justify-between gap-sm">
                <span className="text-caption text-on-surface-body">
                  {variant.delivery_envelope_ready ? m.compareReadyYes : m.compareReadyNo}
                </span>
                <Link
                  to={`/projects/${encodeURIComponent(variant.project_id)}`}
                  className="text-label-sm font-medium text-primary no-underline hover:underline"
                >
                  {m.openWorkspaceLink}
                </Link>
              </div>
            </article>
          );
        })}
      </div>

      {hasMore ? (
        <div className="flex justify-center">
          <SecondaryButton
            size="sm"
            onClick={() => setVisibleCount((prev) => Math.min(variants.length, prev + WINDOW_STEP))}
            data-testid="batch-show-more-variants-btn"
          >
            <span>{m.showMoreVariantsBtn}</span>
          </SecondaryButton>
        </div>
      ) : null}
    </div>
  );
}
