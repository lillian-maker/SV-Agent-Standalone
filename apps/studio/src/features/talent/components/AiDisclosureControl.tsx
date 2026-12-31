import { AlertCircle, ShieldCheck } from "lucide-react";
import { useState } from "react";

import { ConfirmDialog } from "../../../components/ui/ConfirmDialog";
import { CustomCheckbox } from "../../../components/ui/CustomCheckbox";
import { StatusBadge } from "../../../components/ui/StatusBadge";
import { SurfaceWell } from "../../../components/ui/SurfaceWell";
import { useI18n } from "../../../i18n/useI18n";
import { talentApi } from "../api";
import { mapB9UnknownError } from "../errorMap";
import { getTalentMessages } from "../messages";
import type { AiDisclosureInfo, UpdateAiDisclosureInput } from "../w4Fix2Compat";

export interface AiDisclosureControlProps {
  targetRegion: string | null | undefined;
  visibleBadge: boolean;
  badgeText?: string | null;
  policyInfo?: AiDisclosureInfo | null;
  projectId?: string;
  showNextAssemblyNotice?: boolean;
  disabled?: boolean;
  headingLevel?: "h2" | "h3";
  onChange?: (next: UpdateAiDisclosureInput, updated?: AiDisclosureInfo) => void;
}

/**
 * Single-control AI disclosure widget (Design Revision #4):
 * - Renders ONLY one CustomCheckbox (no redundant "disable badge" button).
 * - Implicit metadata is always active and explained inline.
 * - target_region === "CN": checked & disabled with mandatory reason.
 * - Other regions: unchecking opens ConfirmDialog requiring explicit responsibility ack;
 *   cancelling leaves the checkbox checked.
 */
export function AiDisclosureControl({
  targetRegion,
  visibleBadge,
  badgeText,
  policyInfo,
  projectId,
  showNextAssemblyNotice = false,
  disabled = false,
  headingLevel = "h3",
  onChange,
}: AiDisclosureControlProps) {
  const Heading = headingLevel;
  const { locale } = useI18n();
  const m = getTalentMessages(locale);

  const [optOutOpen, setOptOutOpen] = useState(false);
  const [saving, setSaving] = useState(false);
  const [errorText, setErrorText] = useState<string | null>(null);
  const [savedNotice, setSavedNotice] = useState(false);

  const region = (targetRegion ?? policyInfo?.target_region ?? "").trim().toUpperCase();
  const isCnMandatory = region === "CN";
  const effectiveVisible = isCnMandatory ? true : visibleBadge;
  const effectiveBadgeText = badgeText ?? policyInfo?.badge_text ?? null;
  const isControlDisabled = disabled || saving || isCnMandatory;

  const commitChange = async (next: UpdateAiDisclosureInput) => {
    setErrorText(null);
    setSavedNotice(false);
    if (!projectId) {
      onChange?.(next);
      return;
    }
    setSaving(true);
    try {
      const updated = await talentApi.updateProjectAiDisclosure(projectId, next);
      onChange?.(next, updated);
      setSavedNotice(true);
    } catch (err) {
      const mapped = mapB9UnknownError(err, locale);
      setErrorText(`${mapped.headline}。${mapped.action}`);
    } finally {
      setSaving(false);
    }
  };

  const handleToggle = (checked: boolean) => {
    if (isControlDisabled) return;
    if (!checked) {
      setOptOutOpen(true);
      return;
    }
    void commitChange({
      visible_badge: true,
      acknowledge_disclosure_responsibility: false,
    });
  };

  const badgeLabel = isCnMandatory
    ? effectiveBadgeText
      ? `${m.disclosureBadgeMandatory} · ${effectiveBadgeText}`
      : m.disclosureBadgeMandatory
    : effectiveVisible
      ? effectiveBadgeText
        ? `${m.disclosureBadgeActive} · ${effectiveBadgeText}`
        : m.disclosureBadgeActive
      : m.disclosureBadgeOff;

  return (
    <section
      aria-label={m.disclosureTitle}
      data-testid="ai-disclosure-control"
      className="flex flex-col gap-sm rounded-lg border border-border bg-surface p-md"
    >
      <div className="flex flex-wrap items-center justify-between gap-sm">
        <div className="flex items-center gap-xs">
          <ShieldCheck className="h-4 w-4 text-primary" aria-hidden="true" />
          <Heading className="m-0 text-section-title text-on-surface">{m.disclosureTitle}</Heading>
        </div>
        <StatusBadge
          variant={effectiveVisible ? "provisional" : "risk"}
          showIcon={false}
          data-testid="ai-disclosure-status-badge"
        >
          {badgeLabel}
        </StatusBadge>
      </div>

      {errorText ? (
        <div
          role="alert"
          data-testid="ai-disclosure-error"
          className="flex items-start gap-xs rounded-md border border-risk-line bg-risk-soft px-md py-sm text-body-sm text-risk"
        >
          <AlertCircle className="mt-0.5 h-4 w-4 shrink-0" aria-hidden="true" />
          <span>{errorText}</span>
        </div>
      ) : null}

      <div className="flex flex-col gap-xs">
        <CustomCheckbox
          checked={effectiveVisible}
          disabled={isControlDisabled}
          onChange={handleToggle}
          label={
            <span className="flex flex-col gap-0.5">
              <span>{m.disclosureVisibleLabel}</span>
              <span className="text-caption text-on-surface-muted">
                {isCnMandatory ? m.disclosureCnMandatory : m.disclosureNonCnNote}
              </span>
            </span>
          }
        />
      </div>

      <SurfaceWell className="text-caption text-on-surface-body" data-testid="ai-disclosure-implicit-note">
        {m.disclosureImplicitNote}
      </SurfaceWell>

      {showNextAssemblyNotice ? (
        <p className="m-0 text-caption text-on-surface-muted">{m.disclosureNextAssembly}</p>
      ) : null}

      {saving ? (
        <p role="status" className="m-0 text-caption text-on-surface-muted">
          {m.disclosureSaving}
        </p>
      ) : null}

      {savedNotice ? (
        <p role="status" className="m-0 text-caption text-primary">
          {m.disclosureSaved}
        </p>
      ) : null}

      <ConfirmDialog
        open={optOutOpen}
        onOpenChange={setOptOutOpen}
        title={m.disclosureOptOutTitle}
        description={m.disclosureOptOutDesc}
        confirmLabel={m.disclosureOptOutConfirm}
        cancelLabel={m.disclosureOptOutCancel}
        variant="destructive"
        onConfirm={() => {
          setOptOutOpen(false);
          void commitChange({
            visible_badge: false,
            acknowledge_disclosure_responsibility: true,
          });
        }}
      />
    </section>
  );
}

export default AiDisclosureControl;
