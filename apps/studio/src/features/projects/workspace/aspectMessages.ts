import type { Locale } from "../../../i18n/messages";

export const zhAspect = {
  openDrawerButton: "生成多尺寸",
  drawerTitle: "生成多尺寸版本",
  closeDrawerAria: "关闭多尺寸抽屉",
  selectRatiosTitle: "选择 1 到 2 个目标尺寸",
  modeLabel: "派生模式",
  modeCropReframe: "智能裁切重排",
  modeRegenerate: "重生成",
  anchorLabel: "裁切锚点",
  anchorCenter: "居中",
  anchorTop: "靠上",
  anchorBottom: "靠下",
  cropEstimateNote: "按服务端暂定价计费，提交后显示精确预估",
  availableBalance: "当前可用 {credits} 点",
  calculatingEstimate: "正在计算重生成预估",
  estimatedCredits: "预计 {credits} 点",
  provisionalBadge: "暂定",
  estimateUnavailable: "暂无法获取重生成预估",
  startButton: "开始派生",
  lastEstimatedTotal: "本次派生总预估 {credits} 点",
  derivedHeading: "已派生的尺寸版本",
  derivedEmpty: "选择 1 到 2 个目标尺寸即可生成适配不同画幅的新版本",
  statusCompleted: "已完成",
  statusFailed: "失败",
  statusProcessing: "处理中",
  downloadButton: "下载成片",
  openChildLink: "打开子项目",
  notifyStarted: "已开始多尺寸派生",
  confirmTitle: "确认开始智能裁切派生",
  confirmDescBase: "提交后立即开始派生，按服务端价格扣点，提交后显示精确点数",
  confirmDescWithBalance:
    "提交后立即开始派生，按服务端价格扣点，提交后显示精确点数（当前可用 {credits} 点）",
  confirmButton: "确认派生",
  errSourceNotReady: "源成片尚未就绪，无法派生多尺寸",
  errClipsUnavailable: "缺少原始无字幕镜头片段，无法执行裁切重排",
  errArtifactWaived: "成片已豁免或冻结，不可派生或下载",
  errInsufficientCredits: "可用点数不足，本次未扣点",
  errGeneric: "派生操作失败，请稍后重试",
};

const enAspect: typeof zhAspect = {
  openDrawerButton: "Generate aspect ratios",
  drawerTitle: "Derive aspect ratios",
  closeDrawerAria: "Close aspect ratio drawer",
  selectRatiosTitle: "Select 1 to 2 target aspect ratios",
  modeLabel: "Derivation mode",
  modeCropReframe: "Smart reframe",
  modeRegenerate: "Regenerate",
  anchorLabel: "Crop anchor",
  anchorCenter: "Center",
  anchorTop: "Top",
  anchorBottom: "Bottom",
  cropEstimateNote: "Charged at server provisional rate; exact estimate shown after submitting",
  availableBalance: "Available {credits} credits",
  calculatingEstimate: "Calculating estimate",
  estimatedCredits: "Estimated {credits} credits",
  provisionalBadge: "Provisional",
  estimateUnavailable: "Unable to load estimate right now",
  startButton: "Start derivation",
  lastEstimatedTotal: "Total estimated for this derivation: {credits} credits",
  derivedHeading: "Derived versions",
  derivedEmpty: "Select 1 to 2 target ratios to generate new versions",
  statusCompleted: "Completed",
  statusFailed: "Failed",
  statusProcessing: "Processing",
  downloadButton: "Download video",
  openChildLink: "Open child project",
  notifyStarted: "Aspect ratio derivation started",
  confirmTitle: "Confirm smart reframe derivation",
  confirmDescBase:
    "Derivation starts immediately and charges server pricing; exact credits appear after submitting",
  confirmDescWithBalance:
    "Derivation starts immediately and charges server pricing; exact credits appear after submitting (available {credits} credits)",
  confirmButton: "Confirm and derive",
  errSourceNotReady: "Source video is not ready for derivation",
  errClipsUnavailable: "Raw shot clips are unavailable for reframing",
  errArtifactWaived: "Artifact is waived or frozen and cannot be derived or downloaded",
  errInsufficientCredits: "Insufficient available credits; no credits charged",
  errGeneric: "Derivation failed. Please try again",
};

export type AspectMessages = typeof zhAspect;

export function getAspectMessages(locale: Locale): AspectMessages {
  return locale === "en-US" ? enAspect : zhAspect;
}

export function formatAspectMessage(
  template: string,
  values: Record<string, string | number>,
): string {
  return template.replace(/\{(\w+)\}/g, (_, key: string) => String(values[key] ?? ""));
}

export function localizeAspectError(code: string, m: AspectMessages): string {
  switch (code) {
    case "ASPECT_SOURCE_NOT_READY":
      return m.errSourceNotReady;
    case "SOURCE_CLIPS_UNAVAILABLE":
      return m.errClipsUnavailable;
    case "ARTIFACT_WAIVED_NOT_DELIVERABLE":
      return m.errArtifactWaived;
    case "INSUFFICIENT_CREDITS":
      return m.errInsufficientCredits;
    default:
      return m.errGeneric;
  }
}
