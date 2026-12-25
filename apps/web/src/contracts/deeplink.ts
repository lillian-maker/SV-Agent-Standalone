/**
 * Pure, side-effect-free parser for `sage://` deeplinks (sage-deeplink-uri-v1).
 * Only accepts `sage://store/access-plan?code=AP-YYYYMMDD-XXXX[XXXX]`.
 */

export const MAX_DEEPLINK_URI_LENGTH = 256;

const ALLOWED_URI_RE = /^sage:\/\/store\/access-plan\?code=AP-\d{8}-[A-Z0-9]{4,8}$/;
const PLAN_CODE_RE = /^AP-\d{8}-[A-Z0-9]{4,8}$/;
const BAD_PERCENT_RE = /%(?![0-9A-Fa-f]{2})/;
const FORBIDDEN_PREFIXES = [
  "sage://workflows/",
  "sage://store/workflows/",
  "sage://workflow/",
] as const;

export type DeeplinkRejectionCode =
  | "unsupported_scheme"
  | "unsupported_host"
  | "unsupported_route"
  | "forbidden_legacy_workflows_route"
  | "plan_code_invalid"
  | "uri_too_long"
  | "query_parameter_forbidden"
  | "malformed_uri";

export interface DeeplinkIntakeResult {
  accepted: true;
  raw_uri: string;
  plan_code: string;
  length: number;
  side_effects: "intake_ticket_only";
}

export interface DeeplinkRejection {
  accepted: false;
  raw_uri: string;
  reason_code: DeeplinkRejectionCode;
  side_effects: "none";
}

export type DeeplinkParseResult = DeeplinkIntakeResult | DeeplinkRejection;

export interface StoreAccessPlanDeeplink {
  raw_uri: string;
  scheme: "sage";
  host: "store";
  path: "/access-plan";
  query: {
    code: string;
  };
}

function reject(rawUri: string, reasonCode: DeeplinkRejectionCode): DeeplinkRejection {
  return {
    accepted: false,
    raw_uri: rawUri.slice(0, 2048),
    reason_code: reasonCode,
    side_effects: "none",
  };
}

function hasControlOrWhitespace(value: string): boolean {
  for (let i = 0; i < value.length; i += 1) {
    const code = value.charCodeAt(i);
    if (code <= 32 || code === 127) {
      return true;
    }
  }
  return false;
}

export function parseSageDeeplink(rawUri: string): DeeplinkParseResult {
  if (typeof rawUri !== "string" || rawUri.length === 0) {
    return reject("", "malformed_uri");
  }
  if (rawUri.length > MAX_DEEPLINK_URI_LENGTH) {
    return reject(rawUri, "uri_too_long");
  }
  if (hasControlOrWhitespace(rawUri) || rawUri.includes("#") || BAD_PERCENT_RE.test(rawUri)) {
    return reject(rawUri, "malformed_uri");
  }

  const lowered = rawUri.toLowerCase();
  if (FORBIDDEN_PREFIXES.some((prefix) => lowered.startsWith(prefix))) {
    return reject(rawUri, "forbidden_legacy_workflows_route");
  }

  const schemeSep = rawUri.indexOf("://");
  if (schemeSep <= 0) {
    return reject(rawUri, "malformed_uri");
  }
  const scheme = rawUri.slice(0, schemeSep);
  if (scheme !== "sage") {
    return reject(rawUri, "unsupported_scheme");
  }

  const rest = rawUri.slice(schemeSep + 3);
  const querySep = rest.indexOf("?");
  const authorityPath = querySep >= 0 ? rest.slice(0, querySep) : rest;
  const queryString = querySep >= 0 ? rest.slice(querySep + 1) : "";

  if (queryString.includes("?")) {
    return reject(rawUri, "malformed_uri");
  }

  const slashIdx = authorityPath.indexOf("/");
  const host = slashIdx >= 0 ? authorityPath.slice(0, slashIdx) : authorityPath;
  const path = slashIdx >= 0 ? authorityPath.slice(slashIdx) : "";

  if (host !== "store") {
    return reject(rawUri, "unsupported_host");
  }
  if (path !== "/access-plan") {
    return reject(rawUri, "unsupported_route");
  }
  if (!queryString) {
    return reject(rawUri, "query_parameter_forbidden");
  }

  const segments = queryString.split("&");
  if (segments.length !== 1) {
    return reject(rawUri, "query_parameter_forbidden");
  }
  const eqIdx = segments[0].indexOf("=");
  if (eqIdx <= 0) {
    return reject(rawUri, "query_parameter_forbidden");
  }
  const key = segments[0].slice(0, eqIdx);
  const value = segments[0].slice(eqIdx + 1);
  if (key !== "code") {
    return reject(rawUri, "query_parameter_forbidden");
  }

  let decoded: string;
  try {
    decoded = decodeURIComponent(queryString);
  } catch {
    return reject(rawUri, "malformed_uri");
  }
  if (decoded !== queryString) {
    return reject(rawUri, "plan_code_invalid");
  }
  if (!PLAN_CODE_RE.test(value) || !ALLOWED_URI_RE.test(rawUri)) {
    return reject(rawUri, "plan_code_invalid");
  }

  return {
    accepted: true,
    raw_uri: rawUri,
    plan_code: value,
    length: rawUri.length,
    side_effects: "intake_ticket_only",
  };
}

export function toStoreAccessPlanDeeplink(rawUri: string): StoreAccessPlanDeeplink | null {
  const result = parseSageDeeplink(rawUri);
  if (!result.accepted) {
    return null;
  }
  return {
    raw_uri: result.raw_uri,
    scheme: "sage",
    host: "store",
    path: "/access-plan",
    query: { code: result.plan_code },
  };
}
