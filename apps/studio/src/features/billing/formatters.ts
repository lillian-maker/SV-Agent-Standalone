import type { CreditLedgerEntryItem } from "../../api/generated/openapi";
import type { Locale } from "../../i18n/messages";
import type { BillingMessages } from "./messages";

export function formatCredits(value: number, locale: Locale): string {
  return new Intl.NumberFormat(locale, { maximumFractionDigits: 0 }).format(value);
}

export function formatIsoDate(raw: string | null | undefined): string {
  if (!raw) return "—";
  const match = raw.match(/^(\d{4}-\d{2}-\d{2})/);
  if (match) return match[1];
  const parsed = new Date(raw);
  if (Number.isNaN(parsed.getTime())) return "—";
  return parsed.toISOString().slice(0, 10);
}

export function isReconcilingEntry(entry: CreditLedgerEntryItem): boolean {
  if (entry.reason_code === "WAIVER_DAILY_LIMIT_EXCEEDED") return true;
  if (entry.reason_code && /RECONCIL|PENDING_VERIFY/i.test(entry.reason_code)) return true;
  return /核实|对账|reconcil|pending verification/i.test(entry.status_label);
}

export function describeLedgerEntry(
  entry: CreditLedgerEntryItem,
  m: BillingMessages,
): { badgeVariant: "neutral" | "success" | "risk"; badgeLabel: string; description: string } {
  if (isReconcilingEntry(entry)) {
    return {
      badgeVariant: "risk",
      badgeLabel: m.ledgerBadgeReconciling,
      description: m.ledgerDescReconciling,
    };
  }

  switch (entry.reason_code) {
    case "SHOT_GENERATION_FAILED":
      return {
        badgeVariant: "neutral",
        badgeLabel: m.ledgerBadgeRelease,
        description: m.ledgerDescFailedShot,
      };
    case "WAIVER_TECH_REVIEW_FAILED":
      return {
        badgeVariant: "neutral",
        badgeLabel: m.ledgerBadgeRelease,
        description: m.ledgerDescTechReviewWaived,
      };
    case "WAIVER_TTS_TOO_LONG":
      return {
        badgeVariant: "neutral",
        badgeLabel: m.ledgerBadgeRelease,
        description: m.ledgerDescTtsTooLongWaived,
      };
    case "WAIVER_RECONCILED_FAILED":
      return {
        badgeVariant: "neutral",
        badgeLabel: m.ledgerBadgeRelease,
        description: m.ledgerDescReconciledFailed,
      };
    case "WAIVER_MANUAL_APPROVED":
      return {
        badgeVariant: "neutral",
        badgeLabel: m.ledgerBadgeRelease,
        description: m.ledgerDescManualApprovedWaive,
      };
    case "STANDALONE_RESERVATION_TIMEOUT":
      return {
        badgeVariant: "neutral",
        badgeLabel: m.ledgerBadgeRelease,
        description: m.ledgerDescTimeoutReleased,
      };
    case "WAIVER_REINSTATED_ON_REUSE":
      return {
        badgeVariant: "success",
        badgeLabel: m.ledgerBadgeSettle,
        description: m.ledgerDescReinstatedReuse,
      };
    case "WAIVER_MANUAL_CHARGED":
      return {
        badgeVariant: "success",
        badgeLabel: m.ledgerBadgeSettle,
        description: m.ledgerDescManualCharged,
      };
    default:
      break;
  }

  if (entry.entry_type === "reserve") {
    return {
      badgeVariant: "neutral",
      badgeLabel: m.ledgerBadgeReserve,
      description: m.ledgerDescReserve,
    };
  }
  if (entry.entry_type === "settle") {
    return {
      badgeVariant: "success",
      badgeLabel: m.ledgerBadgeSettle,
      description: m.ledgerDescSettle,
    };
  }
  return {
    badgeVariant: "neutral",
    badgeLabel: m.ledgerBadgeRelease,
    description: m.ledgerDescRelease,
  };
}

export function buildRecentMonths(count = 6, baseDate = new Date()): string[] {
  const out: string[] = [];
  const year = baseDate.getUTCFullYear();
  const month = baseDate.getUTCMonth();
  for (let i = 0; i < count; i += 1) {
    const d = new Date(Date.UTC(year, month - i, 1));
    out.push(`${d.getUTCFullYear()}-${String(d.getUTCMonth() + 1).padStart(2, "0")}`);
  }
  return out;
}
