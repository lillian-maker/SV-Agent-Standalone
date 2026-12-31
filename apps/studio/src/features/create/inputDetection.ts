export type LinkImportErrorCategory =
  | "unsupported_data"
  | "security_blocked"
  | "timeout"
  | "generic";

const UNSUPPORTED_CODES = new Set([
  "PRODUCT_DATA_MISSING",
  "SOURCE_CONTENT_TYPE_UNSUPPORTED",
  "SOURCE_URL_INVALID",
  "SOURCE_TOO_LARGE",
]);

const BLOCKED_CODES = new Set([
  "SOURCE_URL_BLOCKED",
  "SOURCE_FETCH_BLOCKED",
  "SOURCE_TOO_MANY_REDIRECTS",
]);

const TIMEOUT_CODES = new Set([
  "SOURCE_FETCH_TIMEOUT",
  "SOURCE_UNAVAILABLE",
  "SOURCE_HTTP_ERROR",
]);

export function looksLikeUrl(raw: string): boolean {
  const trimmed = raw.trim();
  if (!trimmed) return false;
  return /^https?:\/\/[^\s/$.?#].[^\s]*$/i.test(trimmed);
}

export function isValidPublicHttpUrl(raw: string): boolean {
  const trimmed = raw.trim();
  if (!trimmed || trimmed.includes("#")) return false;
  try {
    const parsed = new URL(trimmed);
    return (parsed.protocol === "http:" || parsed.protocol === "https:") && !parsed.username && !parsed.password;
  } catch {
    return false;
  }
}

export function classifyLinkImportError(code?: string | null): LinkImportErrorCategory {
  if (!code) return "generic";
  if (UNSUPPORTED_CODES.has(code)) return "unsupported_data";
  if (BLOCKED_CODES.has(code)) return "security_blocked";
  if (TIMEOUT_CODES.has(code)) return "timeout";
  return "generic";
}
