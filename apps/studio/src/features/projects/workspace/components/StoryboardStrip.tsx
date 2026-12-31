import { Film, Plus, Trash2 } from "lucide-react";
import { useCallback, useRef, type ReactNode } from "react";

import { PrimaryButton, SecondaryButton } from "../../../../components/ui/Button";
import { Card } from "../../../../components/ui/Card";
import { CustomCheckbox, type CheckboxState } from "../../../../components/ui/CustomCheckbox";
import { EmptyStateBlock } from "../../../../components/ui/EmptyStateBlock";
import type { ShotOutput } from "../../shared/types";
import { pluralEn } from "../../../shared/pluralize";
import { interpolate, useWorkspaceMessages } from "../workspaceMessages";
import { StoryboardCard } from "./StoryboardCard";

export interface StoryboardStripProps {
  shots: ShotOutput[];
  totalDurationSeconds: number;
  selectedShotIds: string[];
  activeDrawerShotId: string | null;
  isLegacyReadOnly: boolean;
  submittingShotIds: Record<string, boolean>;
  shotProgress: Record<string, number>;
  liveAnnouncement: string;
  onToggleSelect: (shotId: string, checked: boolean) => void;
  onToggleSelectAll: (checked: boolean) => void;
  onOpenDetail: (shotId: string, triggerEl: HTMLElement | null) => void;
  onGenerateShot: (shotId: string) => void;
  onRegenerateShot: (shotId: string) => void;
  onCancelShot: (shotId: string) => void;
  onMoveShot: (shotId: string, direction: -1 | 1) => void;
  onReorderDrag: (sourceId: string, targetId: string) => void;
  onOpenAddShot: () => void;
  onBatchGenerate: () => void;
  onOpenBatchDelete: () => void;
  emptyDescription?: string;
  emptyActionSlot?: ReactNode;
  showAvatarFeatures?: boolean;
}

export function StoryboardStrip({
  shots,
  totalDurationSeconds,
  selectedShotIds,
  activeDrawerShotId,
  isLegacyReadOnly,
  submittingShotIds,
  shotProgress,
  liveAnnouncement,
  onToggleSelect,
  onToggleSelectAll,
  onOpenDetail,
  onGenerateShot,
  onRegenerateShot,
  onCancelShot,
  onMoveShot,
  onReorderDrag,
  onOpenAddShot,
  onBatchGenerate,
  onOpenBatchDelete,
  emptyDescription,
  emptyActionSlot,
  showAvatarFeatures = false,
}: StoryboardStripProps) {
  const m = useWorkspaceMessages();
  const dragSourceRef = useRef<string | null>(null);

  const handleDragStart = useCallback((shotId: string) => {
    dragSourceRef.current = shotId;
  }, []);

  const handleDropOn = useCallback(
    (targetShotId: string) => {
      const sourceId = dragSourceRef.current;
      dragSourceRef.current = null;
      if (!sourceId || sourceId === targetShotId) return;
      onReorderDrag(sourceId, targetShotId);
    },
    [onReorderDrag],
  );

  const allSelectedState: CheckboxState =
    shots.length === 0 || selectedShotIds.length === 0
      ? false
      : selectedShotIds.length === shots.length
        ? true
        : "indeterminate";

  if (shots.length === 0) {
    return (
      <Card>
        <EmptyStateBlock
          icon={Film}
          title={m.emptyShotsTitle}
          description={emptyDescription ?? m.emptyShotsDesc}
          actionSlot={emptyActionSlot}
          actionLabel={emptyActionSlot || isLegacyReadOnly ? undefined : m.addFirstShotButton}
          onAction={emptyActionSlot || isLegacyReadOnly ? undefined : onOpenAddShot}
        />
      </Card>
    );
  }

  return (
    <Card className="flex flex-col gap-md" as="section" aria-labelledby="storyboard-heading">
      <div className="flex flex-wrap items-center justify-between gap-sm">
        <div className="flex flex-wrap items-center gap-sm">
          <h2 id="storyboard-heading" className="m-0 text-card-title text-on-surface">
            {m.storyboardHeading}
          </h2>
          <span className="text-caption text-on-surface-muted tabular-nums">
            {interpolate(m.storyboardSubheading, {
              count: shots.length,
              shotWord: pluralEn(shots.length, "shot"),
              seconds: totalDurationSeconds,
            })}
          </span>
        </div>

        <div className="flex flex-wrap items-center gap-sm">
          {!isLegacyReadOnly ? (
            <>
              <CustomCheckbox
                checked={allSelectedState}
                onChange={onToggleSelectAll}
                label={m.selectAllShots}
              />
              {selectedShotIds.length > 0 ? (
                <div className="flex flex-wrap items-center gap-xs rounded-full bg-primary-soft px-sm py-xs">
                  <span className="text-caption font-medium text-primary tabular-nums">
                    {interpolate(m.selectedShotsCount, { count: selectedShotIds.length })}
                  </span>
                  <PrimaryButton size="sm" onClick={onBatchGenerate}>
                    {m.batchGenerateSelected}
                  </PrimaryButton>
                  <SecondaryButton size="sm" variant="destructive" onClick={onOpenBatchDelete}>
                    <Trash2 className="h-3.5 w-3.5" aria-hidden="true" />
                    <span>{m.batchDeleteSelected}</span>
                  </SecondaryButton>
                </div>
              ) : null}
              <SecondaryButton size="sm" onClick={onOpenAddShot} data-testid="btn-add-shot">
                <Plus className="h-3.5 w-3.5" aria-hidden="true" />
                <span>{m.addShotButton}</span>
              </SecondaryButton>
            </>
          ) : null}
        </div>
      </div>

      <div
        role="status"
        aria-live="polite"
        className="sr-only"
        data-testid="reorder-live-region"
      >
        {liveAnnouncement}
      </div>

      <div
        className="flex flex-row gap-md overflow-x-auto pb-sm snap-x snap-mandatory"
        data-testid="storyboard-scroll-strip"
      >
        {shots.map((shot, index) => (
          <StoryboardCard
            key={shot.id}
            shot={shot}
            index={index}
            total={shots.length}
            selected={selectedShotIds.includes(shot.id)}
            isDrawerActive={activeDrawerShotId === shot.id}
            isLegacyReadOnly={isLegacyReadOnly}
            isSubmitting={Boolean(submittingShotIds[shot.id])}
            progressPercent={shotProgress[shot.id]}
            showAvatarFeatures={showAvatarFeatures}
            onToggleSelect={onToggleSelect}
            onOpenDetail={onOpenDetail}
            onGenerate={onGenerateShot}
            onRegenerate={onRegenerateShot}
            onCancelShot={onCancelShot}
            onMove={onMoveShot}
            onDragStart={handleDragStart}
            onDropOn={handleDropOn}
          />
        ))}
      </div>
    </Card>
  );
}
