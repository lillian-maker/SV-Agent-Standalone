import type { Locale } from "../../i18n/messages";

/**
 * Simple English pluralization helper kept in features/shared so src/i18n/
 * stays untouched and entry JS bundle size does not grow.
 */
export function pluralEn(count: number, singular: string, plural?: string): string {
  return Math.abs(count) === 1 ? singular : (plural ?? `${singular}s`);
}

export function formatCreditsUnit(locale: Locale, amount: number): string {
  return locale === "en-US" ? pluralEn(amount, "credit", "credits") : "点";
}

export function formatLocalizedNumber(locale: Locale, value: number): string {
  const safe = typeof value === "number" && Number.isFinite(value) ? value : 0;
  return new Intl.NumberFormat(locale).format(safe);
}

export function localeColon(locale: Locale): string {
  return locale === "en-US" ? ": " : "：";
}
