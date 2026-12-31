export const SUPPORTED_LOCALES = ["zh-CN", "en-US"] as const;
export type SupportedLocaleCode = (typeof SUPPORTED_LOCALES)[number];

export const TARGET_REGION_OPTIONS = ["CN", "US"] as const;
export type TargetRegionCode = (typeof TARGET_REGION_OPTIONS)[number];
