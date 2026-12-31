import type { StatusBadgeVariant } from "../../components/ui/StatusBadge";
import type { LocalesMessages } from "./messages";

export function mapTranslationStatus(
  raw: string | null | undefined,
  m: LocalesMessages,
): { label: string; variant: StatusBadgeVariant } {
  switch (raw) {
    case "proposed":
      return { label: m.statusProposed, variant: "neutral" };
    case "confirmed":
      return { label: m.statusConfirmed, variant: "provisional" };
    case "rejected":
      return { label: m.statusRejected, variant: "risk" };
    case "locked":
      return { label: m.statusLocked, variant: "success" };
    default:
      console.warn(`Unknown translation status: ${String(raw)}`);
      return { label: m.statusUnknown, variant: "neutral" };
  }
}

export function mapTranslationOrigin(
  raw: string | null | undefined,
  m: LocalesMessages,
): string {
  switch (raw) {
    case "machine_draft":
      return m.originMachine;
    case "human_entered":
      return m.originEntered;
    case "human_edited":
      return m.originEdited;
    default:
      console.warn(`Unknown translation origin: ${String(raw)}`);
      return m.originUnknown;
  }
}

const TERMINAL_PROJECT_STATUSES = new Set(["completed", "failed", "cancelled"]);

export function isDerivedProjectTerminal(status: string | null | undefined): boolean {
  return Boolean(status && TERMINAL_PROJECT_STATUSES.has(status));
}

export function mapDerivedProjectStatus(
  raw: string | null | undefined,
  m: LocalesMessages,
): { label: string; variant: StatusBadgeVariant } {
  switch (raw) {
    case "draft":
      return { label: m.childStatusDraft, variant: "neutral" };
    case "running":
      return { label: m.childStatusRunning, variant: "provisional" };
    case "awaiting_approval":
      return { label: m.childStatusAwaiting, variant: "provisional" };
    case "completed":
      return { label: m.childStatusCompleted, variant: "success" };
    case "failed":
      return { label: m.childStatusFailed, variant: "risk" };
    case "cancelled":
      return { label: m.childStatusCancelled, variant: "neutral" };
    default:
      console.warn(`Unknown derived project status: ${String(raw)}`);
      return { label: m.childStatusUnknown, variant: "neutral" };
  }
}
