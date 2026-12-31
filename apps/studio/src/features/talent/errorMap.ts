import { ApiProblem } from "../../api/http";
import type { Locale } from "../../i18n/messages";
import { isQuotaErrorCode, resolveQuotaErrorGuidance } from "../shared/quotaErrors";
import { getTalentMessages } from "./messages";

export interface MappedB9Error {
  code: string;
  headline: string;
  action: string;
  isQuota: boolean;
  retryAfterSeconds?: number;
}

const KNOWN_B9_ERROR_CODES = new Set<string>([
  "AVATAR_DUBBING_NOT_ENABLED",
  "TALENT_LICENSE_NOT_FOUND",
  "TALENT_LICENSE_NOT_AUTHORIZED",
  "TALENT_LICENSE_EXPIRED",
  "TALENT_LICENSE_REGION_REQUIRED",
  "TALENT_LICENSE_REGION_INVALID",
  "TALENT_LICENSE_REGION_RESTRICTED",
  "TALENT_LICENSE_SUBJECT_MISMATCH",
  "TALENT_LICENSE_SCOPE_MISMATCH",
  "LOCALE_NOT_SUPPORTED",
  "TARGET_REGION_NOT_ENABLED",
  "AI_DISCLOSURE_BADGE_REQUIRED_FOR_REGION",
  "AI_DISCLOSURE_ACK_REQUIRED",
  "FACT_TRANSLATION_UNCONFIRMED",
  "TRANSLATION_MARKET_PROHIBITED",
  "DERIVE_LOCALE_SAME_AS_SOURCE",
  "TENANT_TALENT_UPLOAD_DISABLED",
  "FACT_NOT_CONFIRMED",
  "FACT_TRANSLATION_NOT_FOUND",
  "FACT_TRANSLATION_EMPTY",
  "SCRIPT_VALIDATION_FAILED",
  "AVATAR_PROVIDER_ERROR",
  "TRANSLATION_PROVIDER_ERROR",
  "RATE_LIMITED",
  "IDEMPOTENCY_CONFLICT",
  "INSUFFICIENT_CREDITS",
  "PRODUCT_NOT_FOUND",
  "VIDEO_PROJECT_NOT_FOUND",
]);

export function isB9ErrorCode(code: string | null | undefined): boolean {
  return Boolean(code && (KNOWN_B9_ERROR_CODES.has(code) || isQuotaErrorCode(code)));
}

/**
 * Map backend error STRICTLY by `code` (never renders raw English `detail`).
 */
export function mapB9Error(
  code: string | null | undefined,
  locale: Locale,
  retryAfterSeconds?: number,
): MappedB9Error {
  const m = getTalentMessages(locale);
  const safeCode = (code ?? "").trim() || "UNKNOWN_ERROR";
  if (isQuotaErrorCode(safeCode)) {
    const quotaCopy = resolveQuotaErrorGuidance({ code: safeCode, retryAfterSeconds }, locale);
    if (quotaCopy) {
      return {
        code: safeCode,
        headline: quotaCopy.title,
        action: quotaCopy.actionText,
        isQuota: true,
        retryAfterSeconds,
      };
    }
  }
  const entry = m.errors[safeCode];
  if (entry) {
    return {
      code: safeCode,
      headline: entry.headline,
      action: entry.action,
      isQuota: false,
      retryAfterSeconds,
    };
  }
  return {
    code: safeCode,
    headline: m.unknownError.headline,
    action: m.unknownError.action,
    isQuota: false,
    retryAfterSeconds,
  };
}

export function mapB9UnknownError(error: unknown, locale: Locale): MappedB9Error {
  if (error instanceof ApiProblem) {
    return mapB9Error(error.problem.code, locale, error.problem.retry_after_seconds);
  }
  return mapB9Error("UNKNOWN_ERROR", locale);
}

export function extractErrorCode(error: unknown): string | null {
  if (error instanceof ApiProblem) return error.problem.code ?? null;
  return null;
}
