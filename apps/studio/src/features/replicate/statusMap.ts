import type { StatusBadgeVariant } from "../../components/ui/StatusBadge";
import type { ReplicateMessages } from "./messages";

export type ViralReplicationStatus =
  | "draft"
  | "decomposing"
  | "decomposed"
  | "contract_frozen"
  | "adapting"
  | "adapted"
  | "failed"
  | "cancelled"
  | "reconciling";

export interface ReplicateStatusPresentation {
  label: string;
  variant: StatusBadgeVariant;
  isPolling: boolean;
}

export function resolveReplicationStatus(
  rawStatus: string | null | undefined,
  m: ReplicateMessages,
): ReplicateStatusPresentation {
  switch (rawStatus) {
    case "draft":
      return { label: m.statusDraft, variant: "neutral", isPolling: false };
    case "decomposing":
      return { label: m.statusDecomposing, variant: "provisional", isPolling: true };
    case "decomposed":
      return { label: m.statusDecomposed, variant: "success", isPolling: false };
    case "contract_frozen":
      return { label: m.statusContractFrozen, variant: "success", isPolling: false };
    case "adapting":
      return { label: m.statusAdapting, variant: "provisional", isPolling: true };
    case "adapted":
      return { label: m.statusAdapted, variant: "success", isPolling: false };
    case "failed":
      return { label: m.statusFailed, variant: "risk", isPolling: false };
    case "cancelled":
      return { label: m.statusCancelled, variant: "neutral", isPolling: false };
    case "reconciling":
      return { label: m.statusReconciling, variant: "risk", isPolling: false };
    default:
      if (rawStatus) {
        console.warn("[replicate] Unknown job status from server:", rawStatus);
      }
      return { label: m.statusUnknown, variant: "neutral", isPolling: false };
  }
}
