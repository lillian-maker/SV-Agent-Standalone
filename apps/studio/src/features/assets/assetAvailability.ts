import type { StudioMediaAssetItem } from "../../api/generated/openapi";
import type { StatusBadgeVariant } from "../../components/ui/StatusBadge";
import type { AssetsMessages } from "./messages";

export type AssetBlockReasonInput = Pick<
  StudioMediaAssetItem,
  "downloadable" | "reusable" | "download_block_reason" | "reuse_block_reason"
>;

export interface AssetBlockCopyResult {
  summaryNote: string | null;
  downloadTooltip: string | undefined;
  reuseTooltip: string | undefined;
}

export interface FinalVideoBadgeState {
  variant: StatusBadgeVariant;
  label: string;
  isPassed: boolean;
  showIcon: boolean;
}

function mapReasonCodeToMessage(
  reason: string | null | undefined,
  kind: "download" | "reuse",
  m: AssetsMessages,
): string {
  switch (reason) {
    case "MEDIA_ASSET_REVIEW_NOT_PASSED":
      return m.assetPendingReviewNote;
    case "ARTIFACT_WAIVED_NOT_DELIVERABLE":
      return m.assetDeliveryBlockedNote;
    case "MEDIA_ASSET_RIGHTS_BLOCKED":
      return m.assetRightsBlockedNote;
    case "MEDIA_ASSET_UNAVAILABLE":
      return m.assetUnavailableNote;
    case "MEDIA_ASSET_ARCHIVED":
      return m.assetArchivedNote;
    case "MEDIA_ASSET_REUSE_INCOMPATIBLE":
      return m.reuseDisabledNote;
    default:
      // Never leak unknown/internal backend codes to sellers.
      return kind === "reuse" ? m.reuseDisabledNote : m.assetGenericBlockedNote;
  }
}

export function resolveAssetBlockCopy(
  item: AssetBlockReasonInput,
  m: AssetsMessages,
): AssetBlockCopyResult {
  const downloadReason = item.download_block_reason ?? null;
  const reuseReason = item.reuse_block_reason ?? null;

  const downloadMsg = !item.downloadable
    ? mapReasonCodeToMessage(downloadReason, "download", m)
    : undefined;
  const reuseMsg = !item.reusable
    ? mapReasonCodeToMessage(reuseReason, "reuse", m)
    : undefined;

  let summaryNote: string | null = null;
  if (!item.downloadable && !item.reusable) {
    if (downloadReason && downloadReason === reuseReason) {
      summaryNote = mapReasonCodeToMessage(downloadReason, "download", m);
    } else if (downloadReason === "MEDIA_ASSET_REVIEW_NOT_PASSED") {
      summaryNote = m.assetPendingReviewNote;
    } else if (downloadReason === "ARTIFACT_WAIVED_NOT_DELIVERABLE") {
      summaryNote = m.assetDeliveryBlockedNote;
    } else if (downloadReason) {
      summaryNote = mapReasonCodeToMessage(downloadReason, "download", m);
    } else if (reuseReason) {
      summaryNote = mapReasonCodeToMessage(reuseReason, "reuse", m);
    } else {
      summaryNote = m.assetGenericBlockedNote;
    }
  } else if (!item.downloadable) {
    summaryNote = downloadMsg ?? m.assetGenericBlockedNote;
  } else if (!item.reusable) {
    summaryNote = reuseMsg ?? m.reuseDisabledNote;
  }

  return {
    summaryNote,
    downloadTooltip: downloadMsg,
    reuseTooltip: reuseMsg,
  };
}

export function resolveFinalVideoStatusBadge(
  item: AssetBlockReasonInput,
  m: AssetsMessages,
): FinalVideoBadgeState {
  if (item.download_block_reason === "MEDIA_ASSET_REVIEW_NOT_PASSED") {
    return {
      variant: "provisional",
      label: m.deliveryAcceptancePending,
      isPassed: false,
      showIcon: true,
    };
  }
  if (item.download_block_reason === "ARTIFACT_WAIVED_NOT_DELIVERABLE") {
    return {
      variant: "risk",
      label: m.badgeDeliveryBlocked,
      isPassed: false,
      showIcon: true,
    };
  }
  if (!item.downloadable) {
    return {
      variant: "neutral",
      label: m.badgeUnavailable,
      isPassed: false,
      showIcon: false,
    };
  }
  return {
    variant: "success",
    label: m.badgeFinalVideo,
    isPassed: true,
    showIcon: true,
  };
}
