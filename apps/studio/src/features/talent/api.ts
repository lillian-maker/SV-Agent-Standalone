import type { components } from "../../api/generated/openapi";
import { encodePathSegment, request } from "../../api/http";
import type { CreditEstimateOutput, RequestOptions } from "../../api/types";

export type ShotOutput = components["schemas"]["ShotOutput"];
export type ShotKind = NonNullable<ShotOutput["shot_kind"]>;
export type TalentOwnerScope = NonNullable<ShotOutput["avatar_owner_scope"]>;
export type TalentAssetItem = components["schemas"]["TalentAssetItemOutput"];
export type TalentAssetListOutput = components["schemas"]["TalentAssetListOutput"];
export type TalentSubjectType = TalentAssetItem["subject_type"];
export type AiDisclosureOutput = components["schemas"]["AiDisclosureOutput"];
export type UpdateAiDisclosureInput = components["schemas"]["UpdateAiDisclosureInput"];
export type CreditEstimateInput = components["schemas"]["CreditEstimateInput"];
export type CreditEstimateShotSpecInput = components["schemas"]["CreditEstimateShotSpecInput"];

export type ShotB9Fields = Pick<
  ShotOutput,
  | "shot_kind"
  | "avatar_asset_id"
  | "avatar_owner_scope"
  | "voice_asset_id"
  | "voice_owner_scope"
  | "locale"
  | "target_region"
  | "lip_sync_enabled"
>;

export interface TalentAssetsFilter {
  subject_type?: TalentSubjectType;
  locale?: string;
  region?: string;
  shot_kind?: ShotKind;
}

/**
 * Pure client-side fail-closed eligibility filter so unapproved, expired,
 * region-mismatched, shot-kind-mismatched, or locale-mismatched assets
 * are never rendered in selection lists (even if returned by a server/mock).
 */
export function filterEligibleTalentAssets(
  items: ReadonlyArray<TalentAssetItem>,
  filter: {
    subjectType?: TalentSubjectType;
    locale?: string;
    region?: string;
    shotKind?: ShotKind;
    now?: Date;
  },
): TalentAssetItem[] {
  const nowMs = (filter.now ?? new Date()).getTime();
  const normRegion = filter.region?.trim().toUpperCase() || "";
  const normLocale = filter.locale?.trim().toLowerCase() || "";

  return items.filter((item) => {
    if (item.review_status !== "approved") return false;
    if (item.rights_status !== "authorized") return false;
    if (filter.subjectType && item.subject_type !== filter.subjectType) return false;
    if (item.rights_expires_at) {
      const expMs = Date.parse(item.rights_expires_at);
      if (Number.isNaN(expMs) || expMs <= nowMs) return false;
    }
    if (normRegion) {
      const allowed = item.allowed_regions.map((r: string) => r.trim().toUpperCase());
      if (!allowed.includes("GLOBAL") && !allowed.includes(normRegion)) {
        return false;
      }
    }
    if (filter.shotKind && item.allowed_shot_kinds.length > 0) {
      if (!item.allowed_shot_kinds.includes(filter.shotKind)) {
        return false;
      }
    }
    if (normLocale && item.supported_locales.length > 0) {
      const supported = item.supported_locales.map((l: string) => l.trim().toLowerCase());
      if (!supported.includes(normLocale)) {
        return false;
      }
    }
    return true;
  });
}

export function formatLicenseExpiryDate(raw: string | null | undefined, noExpiryLabel: string): string {
  if (!raw) return noExpiryLabel;
  const trimmed = raw.trim();
  const isoMatch = trimmed.match(/^(\d{4}-\d{2}-\d{2})/);
  if (isoMatch) return isoMatch[1];
  const parsed = Date.parse(trimmed);
  if (Number.isNaN(parsed)) return noExpiryLabel;
  return new Date(parsed).toISOString().slice(0, 10);
}

export const talentApi = {
  listTalentAssets: (filter: TalentAssetsFilter = {}, options?: RequestOptions) => {
    const params = new URLSearchParams();
    if (filter.subject_type) params.set("subject_type", filter.subject_type);
    if (filter.locale) params.set("locale", filter.locale);
    if (filter.region) params.set("region", filter.region);
    if (filter.shot_kind) params.set("shot_kind", filter.shot_kind);
    const qs = params.toString();
    return request<TalentAssetListOutput>(
      `/api/v1/studio/talent-assets${qs ? `?${qs}` : ""}`,
      { signal: options?.signal },
    );
  },

  updateProjectAiDisclosure: (
    projectId: string,
    input: UpdateAiDisclosureInput,
    options?: RequestOptions,
  ) =>
    request<AiDisclosureOutput>(
      `/api/v1/studio/video-projects/${encodePathSegment(projectId)}/ai-disclosure`,
      {
        method: "PUT",
        body: JSON.stringify(input),
        signal: options?.signal,
      },
    ),

  estimateShotsWithSpecs: (
    input: Omit<CreditEstimateInput, "scope"> & {
      shot_specs: CreditEstimateShotSpecInput[];
    },
    options?: RequestOptions,
  ) =>
    request<CreditEstimateOutput>("/api/v1/credits/estimate", {
      method: "POST",
      body: JSON.stringify({ ...input, scope: "shots" }),
      signal: options?.signal,
    }),
};
