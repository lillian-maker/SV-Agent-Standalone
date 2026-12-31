import type { StatusBadgeVariant } from "../../components/ui/StatusBadge";
import type { BatchMessages } from "./messages";

export interface BatchStatusPresentation {
  label: string;
  variant: StatusBadgeVariant;
  isTerminal: boolean;
}

export function resolveBatchStatus(
  rawStatus: string | null | undefined,
  m: BatchMessages,
): BatchStatusPresentation {
  switch (rawStatus) {
    case "pending":
      return { label: m.batchStatusPending, variant: "neutral", isTerminal: false };
    case "running":
    case "generating":
      return { label: m.batchStatusRunning, variant: "provisional", isTerminal: false };
    case "paused_insufficient_credits":
      return { label: m.batchStatusPaused, variant: "risk", isTerminal: false };
    case "reconciling":
      return { label: m.batchStatusReconciling, variant: "risk", isTerminal: false };
    case "cancelling":
      return { label: m.batchStatusCancelling, variant: "neutral", isTerminal: false };
    case "completed":
      return { label: m.batchStatusCompleted, variant: "success", isTerminal: true };
    case "partial_completed":
      return { label: m.batchStatusPartialCompleted, variant: "neutral", isTerminal: true };
    case "failed":
      return { label: m.batchStatusFailed, variant: "risk", isTerminal: true };
    case "cancelled":
      return { label: m.batchStatusCancelled, variant: "neutral", isTerminal: true };
    default:
      if (rawStatus) {
        console.warn("[batch] Unknown batch status from server:", rawStatus);
      }
      return { label: m.statusUnknown, variant: "neutral", isTerminal: false };
  }
}

export interface VariantStatusPresentation {
  label: string;
  variant: StatusBadgeVariant;
  progress: number;
}

export function resolveVariantStatus(
  rawStatus: string | null | undefined,
  m: BatchMessages,
): VariantStatusPresentation {
  switch (rawStatus) {
    case "draft":
    case "pending":
      return { label: m.variantStatusQueued, variant: "neutral", progress: 0 };
    case "running":
    case "generating":
      return { label: m.variantStatusRunning, variant: "provisional", progress: 55 };
    case "awaiting_approval":
    case "awaiting_gate":
      return { label: m.variantStatusAwaiting, variant: "neutral", progress: 75 };
    case "completed":
      return { label: m.variantStatusCompleted, variant: "success", progress: 100 };
    case "failed":
      return { label: m.variantStatusFailed, variant: "risk", progress: 100 };
    case "cancelled":
      return { label: m.variantStatusCancelled, variant: "neutral", progress: 0 };
    case "reconciling":
    case "pending_reconciliation":
      return { label: m.variantStatusReconciling, variant: "risk", progress: 60 };
    case "blocked":
      return { label: m.variantStatusBlocked, variant: "risk", progress: 0 };
    default:
      if (rawStatus) {
        console.warn("[batch] Unknown variant status from server:", rawStatus);
      }
      return { label: m.statusUnknown, variant: "neutral", progress: 20 };
  }
}
