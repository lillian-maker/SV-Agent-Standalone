import type { components } from "../../api/generated/openapi";

/**
 * Temporary W4-FIX2 compatibility types.
 * W4-FIX2 has not yet merged into sv/web-integration; replace every type below
 * with generated types from `src/api/generated/openapi.ts` and delete this file
 * immediately after merging W4-FIX2.
 */

export type ShotKind = "standard_gen" | "avatar_talking_head" | "product_holding_live";
export type TalentOwnerScope = "platform" | "tenant";
export type TalentSubjectType = "avatar_likeness" | "voice";

export type TalentAssetItem = components["schemas"]["TalentAssetItemOutput"];
export type TalentAssetListOutput = components["schemas"]["TalentAssetListOutput"];

export interface ShotB9Fields {
  shot_kind?: ShotKind;
  avatar_asset_id?: string | null;
  avatar_owner_scope?: TalentOwnerScope | null;
  voice_asset_id?: string | null;
  voice_owner_scope?: TalentOwnerScope | null;
  locale?: string;
  target_region?: string | null;
  lip_sync_enabled?: boolean;
}

export interface AiDisclosureInfo {
  required?: boolean;
  implicit_metadata_applied?: boolean;
  visible_badge_applied: boolean;
  badge_text?: string | null;
  target_region?: string | null;
  locale?: string | null;
  policy_version: string;
  user_opted_out_visible_badge: boolean;
}

export interface UpdateAiDisclosureInput {
  visible_badge: boolean;
  acknowledge_disclosure_responsibility: boolean;
}

export interface ShotEstimateSpec {
  duration_seconds: number;
  shot_kind: ShotKind;
  lip_sync_enabled: boolean;
}

export interface DeriveLocalesInputCompat {
  target_locale: string;
  target_region: string;
  derivation_mode: "dub_only" | "dub_and_lipsync";
  voice_asset_id: string;
  voice_owner_scope?: TalentOwnerScope;
  avatar_asset_id?: string | null;
  avatar_owner_scope?: TalentOwnerScope | null;
  visible_badge?: boolean | null;
  acknowledge_disclosure_responsibility?: boolean;
  dry_run?: boolean;
}

export interface DeriveLocalesOutputCompat {
  project_id?: string | null;
  parent_project_id: string;
  source_locale: string;
  target_locale: string;
  target_region: string;
  derivation_kind: "multilingual_dub" | string;
  derivation_mode: "dub_only" | "dub_and_lipsync";
  status?: string;
  estimated_credits: number;
  provisional: boolean;
  voice_asset_id?: string | null;
  avatar_asset_id?: string | null;
  ai_disclosure?: AiDisclosureInfo | null;
  available_credits?: number | null;
  sufficient_balance?: boolean | null;
}

export interface ProjectDerivationCompat {
  parent_project_id?: string | null;
  derivation_kind?: "aspect_ratio" | "multilingual_dub" | string | null;
  ai_disclosure?: AiDisclosureInfo | null;
  error_code?: string | null;
  final_video_url?: string | null;
  product_id?: string | null;
}

export const SUPPORTED_LOCALES = ["zh-CN", "en-US"] as const;
export type SupportedLocaleCode = (typeof SUPPORTED_LOCALES)[number];

export const TARGET_REGION_OPTIONS = ["CN", "US", "GB", "JP", "DE", "FR", "GLOBAL"] as const;
