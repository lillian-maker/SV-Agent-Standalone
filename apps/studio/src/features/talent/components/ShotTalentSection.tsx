import { useQuery } from "@tanstack/react-query";
import { AlertCircle } from "lucide-react";
import { useMemo } from "react";

import { SecondaryButton } from "../../../components/ui/Button";
import { CreditEstimateBar } from "../../../components/ui/CreditEstimateBar";
import { CustomCheckbox } from "../../../components/ui/CustomCheckbox";
import { CustomSelect } from "../../../components/ui/CustomSelect";
import { SkeletonCard } from "../../../components/ui/SkeletonCard";
import { SurfaceWell } from "../../../components/ui/SurfaceWell";
import { useI18n } from "../../../i18n/useI18n";
import { filterEligibleTalentAssets, formatLicenseExpiryDate, talentApi } from "../api";
import { mapB9UnknownError } from "../errorMap";
import { getTalentMessages } from "../messages";
import {
  SUPPORTED_LOCALES,
  TARGET_REGION_OPTIONS,
  type ShotB9Fields,
  type ShotKind,
} from "../w4Fix2Compat";

export interface ShotTalentSectionProps {
  value: ShotB9Fields;
  durationSeconds: number;
  aspectRatio?: "9:16" | "16:9" | "1:1";
  disabled?: boolean;
  onChange: (next: ShotB9Fields) => void;
}

export function ShotTalentSection({
  value,
  durationSeconds,
  aspectRatio = "9:16",
  disabled = false,
  onChange,
}: ShotTalentSectionProps) {
  const { locale: uiLocale } = useI18n();
  const m = getTalentMessages(uiLocale);

  const shotKind: ShotKind = value.shot_kind ?? "standard_gen";
  const shotLocale = value.locale || "zh-CN";
  const targetRegion = value.target_region || "";
  const lipSyncEnabled = Boolean(value.lip_sync_enabled);
  const needsTalent = shotKind !== "standard_gen" || lipSyncEnabled;

  const assetsQuery = useQuery({
    queryKey: ["studio", "talent-assets", shotLocale, targetRegion, shotKind],
    queryFn: ({ signal }) =>
      talentApi.listTalentAssets(
        {
          locale: shotLocale,
          region: targetRegion || undefined,
          shot_kind: shotKind,
        },
        { signal },
      ),
    enabled: needsTalent && Boolean(targetRegion),
    staleTime: 60_000,
  });

  const eligibleAvatars = useMemo(() => {
    const items = assetsQuery.data?.items ?? [];
    return filterEligibleTalentAssets(items, {
      subjectType: "avatar_likeness",
      locale: shotLocale,
      region: targetRegion || undefined,
      shotKind: shotKind === "standard_gen" ? "avatar_talking_head" : shotKind,
    });
  }, [assetsQuery.data?.items, shotLocale, targetRegion, shotKind]);

  const eligibleVoices = useMemo(() => {
    const items = assetsQuery.data?.items ?? [];
    return filterEligibleTalentAssets(items, {
      subjectType: "voice",
      locale: shotLocale,
      region: targetRegion || undefined,
      shotKind,
    });
  }, [assetsQuery.data?.items, shotLocale, targetRegion, shotKind]);

  const estimateQuery = useQuery({
    queryKey: ["studio", "credits", "estimate-shot", durationSeconds, shotKind, lipSyncEnabled, aspectRatio],
    queryFn: ({ signal }) =>
      talentApi.estimateShotsWithSpecs(
        {
          target_duration_seconds: durationSeconds > 15 ? 30 : 15,
          aspect_ratio: aspectRatio,
          shot_count: 1,
          quality_tier: "standard",
          include_voiceover: true,
          shot_specs: [
            {
              duration_seconds: durationSeconds,
              shot_kind: shotKind,
              lip_sync_enabled: lipSyncEnabled,
            },
          ],
        },
        { signal },
      ),
    enabled: needsTalent && durationSeconds >= 1,
    staleTime: 30_000,
  });

  const shotKindOptions = useMemo(
    () => [
      { value: "standard_gen", label: m.shotKindStandard },
      { value: "avatar_talking_head", label: m.shotKindAvatar },
      { value: "product_holding_live", label: m.shotKindHolding },
    ],
    [m],
  );

  const localeOptions = useMemo(
    () => SUPPORTED_LOCALES.map((loc) => ({ value: loc, label: loc })),
    [],
  );

  const regionOptions = useMemo(
    () =>
      TARGET_REGION_OPTIONS.map((code) => ({
        value: code,
        label: m.regionNames[code] ?? code,
      })),
    [m],
  );

  const avatarOptions = useMemo(
    () => [
      { value: "", label: m.noneOption },
      ...eligibleAvatars.map((item) => ({
        value: item.id,
        label: `${item.display_label} (${m.regionsPrefix}${item.allowed_regions.join(", ")} · ${m.expiresPrefix}${formatLicenseExpiryDate(item.rights_expires_at, m.noExpiry)})`,
      })),
    ],
    [eligibleAvatars, m],
  );

  const voiceOptions = useMemo(
    () =>
      eligibleVoices.map((item) => ({
        value: item.id,
        label: `${item.display_label} (${m.regionsPrefix}${item.allowed_regions.join(", ")} · ${m.expiresPrefix}${formatLicenseExpiryDate(item.rights_expires_at, m.noExpiry)})`,
      })),
    [eligibleVoices, m],
  );

  const assetError = assetsQuery.error ? mapB9UnknownError(assetsQuery.error, uiLocale) : null;

  return (
    <section
      aria-label={m.shotKindLabel}
      data-testid="shot-talent-section"
      className="flex flex-col gap-sm rounded-lg border border-border bg-surface-canvas p-md"
    >
      <div className="grid grid-cols-1 gap-sm sm:grid-cols-2">
        <div className="flex flex-col gap-xs">
          <span className="text-label-sm font-medium text-on-surface-body">{m.shotKindLabel}</span>
          <CustomSelect
            ariaLabel={m.shotKindLabel}
            options={shotKindOptions}
            value={shotKind}
            disabled={disabled}
            onChange={(next) => {
              const nextKind = next as ShotKind;
              onChange({
                ...value,
                shot_kind: nextKind,
                avatar_asset_id: nextKind === "standard_gen" ? null : value.avatar_asset_id ?? null,
                avatar_owner_scope:
                  nextKind === "standard_gen" ? null : value.avatar_owner_scope ?? null,
              });
            }}
          />
        </div>

        <div className="flex flex-col gap-xs">
          <span className="text-label-sm font-medium text-on-surface-body">{m.localeLabel}</span>
          <CustomSelect
            ariaLabel={m.localeLabel}
            options={localeOptions}
            value={shotLocale}
            disabled={disabled}
            onChange={(next) =>
              onChange({
                ...value,
                locale: next,
                avatar_asset_id: null,
                avatar_owner_scope: null,
                voice_asset_id: null,
                voice_owner_scope: null,
              })
            }
          />
        </div>
      </div>

      <CustomCheckbox
        checked={lipSyncEnabled}
        disabled={disabled}
        onChange={(checked) => onChange({ ...value, lip_sync_enabled: checked })}
        label={
          <span className="flex flex-col gap-0.5">
            <span>{m.lipSyncLabel}</span>
            <span className="text-caption text-on-surface-muted">{m.lipSyncHint}</span>
          </span>
        }
      />

      {needsTalent ? (
        <div className="flex flex-col gap-sm">
          <div className="flex flex-col gap-xs">
            <span className="text-label-sm font-medium text-on-surface-body">
              {m.targetRegionLabel}
            </span>
            <CustomSelect
              ariaLabel={m.targetRegionLabel}
              placeholder={m.targetRegionPlaceholder}
              options={regionOptions}
              value={targetRegion}
              disabled={disabled}
              onChange={(next) =>
                onChange({
                  ...value,
                  target_region: next,
                  avatar_asset_id: null,
                  avatar_owner_scope: null,
                  voice_asset_id: null,
                  voice_owner_scope: null,
                })
              }
            />
          </div>

          {!targetRegion ? (
            <SurfaceWell role="status" className="text-caption text-on-surface-body">
              {m.regionRequiredHint}
            </SurfaceWell>
          ) : assetsQuery.isLoading ? (
            <SkeletonCard variant="list" />
          ) : assetError ? (
            <div
              role="alert"
              data-testid="talent-assets-error"
              className="flex flex-wrap items-center justify-between gap-sm rounded-md border border-risk-line bg-risk-soft px-md py-sm text-body-sm text-risk"
            >
              <span className="inline-flex items-center gap-xs">
                <AlertCircle className="h-4 w-4 shrink-0" aria-hidden="true" />
                <span>{assetError.headline}</span>
              </span>
              <SecondaryButton size="sm" onClick={() => void assetsQuery.refetch()}>
                {m.retryLabel}
              </SecondaryButton>
            </div>
          ) : (
            <div className="flex flex-col gap-sm">
              {shotKind !== "standard_gen" ? (
                <div className="flex flex-col gap-xs">
                  <span className="text-label-sm font-medium text-on-surface-body">
                    {m.avatarLabel}
                  </span>
                  {eligibleAvatars.length === 0 ? (
                    <SurfaceWell
                      role="status"
                      data-testid="talent-avatars-empty"
                      className="text-caption text-on-surface-body"
                    >
                      {m.emptyAvatarsReason}
                    </SurfaceWell>
                  ) : (
                    <CustomSelect
                      ariaLabel={m.avatarLabel}
                      placeholder={m.selectPlaceholder}
                      options={avatarOptions}
                      value={value.avatar_asset_id ?? ""}
                      disabled={disabled}
                      onChange={(next) =>
                        onChange({
                          ...value,
                          avatar_asset_id: next || null,
                          avatar_owner_scope: next ? "platform" : null,
                        })
                      }
                    />
                  )}
                </div>
              ) : null}

              <div className="flex flex-col gap-xs">
                <span className="text-label-sm font-medium text-on-surface-body">
                  {m.voiceLabel}
                </span>
                {eligibleVoices.length === 0 ? (
                  <SurfaceWell
                    role="status"
                    data-testid="talent-voices-empty"
                    className="text-caption text-on-surface-body"
                  >
                    {m.emptyVoicesReason}
                  </SurfaceWell>
                ) : (
                  <CustomSelect
                    ariaLabel={m.voiceLabel}
                    placeholder={m.selectPlaceholder}
                    options={voiceOptions}
                    value={value.voice_asset_id ?? ""}
                    disabled={disabled}
                    onChange={(next) =>
                      onChange({
                        ...value,
                        voice_asset_id: next || null,
                        voice_owner_scope: next ? "platform" : null,
                      })
                    }
                  />
                )}
              </div>

              <p className="m-0 text-caption text-on-surface-muted">{m.noPreviewNote}</p>
            </div>
          )}

          <div data-testid="shot-talent-estimate">
            {estimateQuery.isLoading ? (
              <p className="m-0 text-caption text-on-surface-muted">{m.estimateLoading}</p>
            ) : estimateQuery.data ? (
              <CreditEstimateBar
                estimatedCredits={estimateQuery.data.estimated_credits}
                provisional={estimateQuery.data.provisional}
                availableCredits={estimateQuery.data.available_credits}
              />
            ) : (
              <p className="m-0 text-caption text-on-surface-muted">{m.estimateUnavailable}</p>
            )}
          </div>
        </div>
      ) : null}
    </section>
  );
}

export default ShotTalentSection;
