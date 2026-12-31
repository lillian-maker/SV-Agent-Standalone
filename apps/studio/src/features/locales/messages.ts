import type { Locale } from "../../i18n/messages";

export interface LocalesMessages {
  tabFacts: string;
  tabTranslations: string;
  transTitle: string;
  transSubtitle: string;
  targetLocaleLabel: string;
  targetRegionLabel: string;
  targetRegionOptional: string;
  generateDraftBtn: string;
  generatingDraftBtn: string;
  pendingBannerPrefix: string;
  pendingBannerSuffix: string;
  chargedBannerPrefix: string;
  chargedBannerSuffix: string;
  provisionalLabel: string;
  colSource: string;
  colTarget: string;
  colStatus: string;
  colActions: string;
  statusProposed: string;
  statusConfirmed: string;
  statusRejected: string;
  statusLocked: string;
  statusUnknown: string;
  originMachine: string;
  originEntered: string;
  originEdited: string;
  originUnknown: string;
  btnEdit: string;
  btnConfirm: string;
  btnSaveConfirm: string;
  btnReject: string;
  btnLock: string;
  btnCancel: string;
  lockedReason: string;
  emptyTransTitle: string;
  emptyTransDesc: string;
  backToDerive: string;
  editEmptyError: string;
  prohibitedBannerTitle: string;
  prohibitedBannerBody: string;
  derivePageTitle: string;
  derivePageSubtitle: string;
  backToWorkspace: string;
  deriveModeLabel: string;
  modeDubOnly: string;
  modeDubLipsync: string;
  voiceRequiredLabel: string;
  avatarRequiredLabel: string;
  avatarOptionalLabel: string;
  btnEstimate: string;
  estimatingLabel: string;
  btnSubmitDerive: string;
  submittingDerive: string;
  estimateRequiredHint: string;
  voiceMissingHint: string;
  avatarMissingHint: string;
  goConfirmTranslationsBtn: string;
  derivedListTitle: string;
  pollHint: string;
  emptyDerivedTitle: string;
  emptyDerivedDesc: string;
  partialSummaryTemplate: string;
  partialJumpBtn: string;
  childStatusDraft: string;
  childStatusRunning: string;
  childStatusAwaiting: string;
  childStatusCompleted: string;
  childStatusFailed: string;
  childStatusCancelled: string;
  childStatusUnknown: string;
  btnPreview: string;
  btnDownload: string;
  btnOpenWorkspace: string;
  btnChangeVoice: string;
  btnRetryDerive: string;
  creditsUnit: string;
  noSourceProjectTitle: string;
  noSourceProjectDesc: string;
  downloadFailed: string;
  sourceLocaleLabel: string;
  previewCloseLabel: string;
}

const ZH: LocalesMessages = {
  tabFacts: "卖点",
  tabTranslations: "卖点翻译",
  transTitle: "卖点翻译与人工确认",
  transSubtitle: "机器译文默认待确认，须人工确认后才能用于外语配音、字幕与口型",
  targetLocaleLabel: "目标语言",
  targetRegionLabel: "目标地区",
  targetRegionOptional: "用于校验目标市场禁用词",
  generateDraftBtn: "生成机器译文草稿",
  generatingDraftBtn: "正在生成译文草稿",
  pendingBannerPrefix: "尚有",
  pendingBannerSuffix: "条译文待人工确认，确认前无法用于外语配音与字幕",
  chargedBannerPrefix: "本次翻译消耗",
  chargedBannerSuffix: "点",
  provisionalLabel: "暂定",
  colSource: "源卖点原文",
  colTarget: "目标译文",
  colStatus: "状态与来源",
  colActions: "操作",
  statusProposed: "待确认",
  statusConfirmed: "已确认",
  statusRejected: "已驳回",
  statusLocked: "已锁定",
  statusUnknown: "处理中",
  originMachine: "机器草稿",
  originEntered: "人工录入",
  originEdited: "人工修改",
  originUnknown: "处理中",
  btnEdit: "编辑",
  btnConfirm: "确认",
  btnSaveConfirm: "保存并确认",
  btnReject: "驳回",
  btnLock: "锁定",
  btnCancel: "取消",
  lockedReason: "已锁定，不可修改",
  emptyTransTitle: "当前目标语言还没有卖点译文",
  emptyTransDesc: "点击右上角生成机器译文草稿，随后逐条人工确认",
  backToDerive: "返回外语配音派生",
  editEmptyError: "译文内容不能为空",
  prohibitedBannerTitle: "命中目标市场禁用词（未保存、未扣点）",
  prohibitedBannerBody: "生成的译文命中目标市场禁用词规则，未保存译文且本次未扣除点数",
  derivePageTitle: "外语配音派生",
  derivePageSubtitle: "本期仅支持 zh-CN 与 en-US，不可选择源语言；提交前先预估点数",
  backToWorkspace: "返回项目工作区",
  deriveModeLabel: "派生模式",
  modeDubOnly: "仅配音",
  modeDubLipsync: "配音与口型同步",
  voiceRequiredLabel: "授权音色（必选）",
  avatarRequiredLabel: "授权形象（必选）",
  avatarOptionalLabel: "授权形象（可选）",
  btnEstimate: "预估点数",
  estimatingLabel: "正在预估点数",
  btnSubmitDerive: "创建外语配音版",
  submittingDerive: "正在创建派生项目",
  estimateRequiredHint: "请先完成预估点数，再创建外语配音版",
  voiceMissingHint: "请先选择目标语言与地区下可用的授权音色",
  avatarMissingHint: "选择配音与口型同步时必须选择授权形象",
  goConfirmTranslationsBtn: "前往确认卖点译文",
  derivedListTitle: "已派生的语言版本",
  pollHint: "存在进行中版本时，状态每 4 秒自动刷新",
  emptyDerivedTitle: "还没有外语配音版本",
  emptyDerivedDesc: "完成上方参数选择并预估点数后，即可创建外语配音派生版本",
  partialSummaryTemplate: "已完成 {done} 个，失败 {failed} 个",
  partialJumpBtn: "查看失败项",
  childStatusDraft: "准备中",
  childStatusRunning: "派生中",
  childStatusAwaiting: "待确认",
  childStatusCompleted: "已完成",
  childStatusFailed: "失败",
  childStatusCancelled: "已取消",
  childStatusUnknown: "处理中",
  btnPreview: "预览成片",
  btnDownload: "下载成片",
  btnOpenWorkspace: "进入项目",
  btnChangeVoice: "更换音色",
  btnRetryDerive: "重新派生",
  creditsUnit: "点",
  noSourceProjectTitle: "未找到源视频项目",
  noSourceProjectDesc: "请返回项目列表刷新后重试",
  downloadFailed: "成片下载失败，请稍后重试",
  sourceLocaleLabel: "源语言",
  previewCloseLabel: "关闭预览",
};

const EN: LocalesMessages = {
  tabFacts: "Selling points",
  tabTranslations: "Translations",
  transTitle: "Selling-Point Translations",
  transSubtitle: "Machine drafts require human confirmation before dubbing, subtitles, and lip sync",
  targetLocaleLabel: "Target locale",
  targetRegionLabel: "Target region",
  targetRegionOptional: "Used for market prohibited-term checks",
  generateDraftBtn: "Generate draft translations",
  generatingDraftBtn: "Generating draft translations",
  pendingBannerPrefix: "",
  pendingBannerSuffix: "translations awaiting human confirmation before dubbing",
  chargedBannerPrefix: "Translation charged",
  chargedBannerSuffix: "credits",
  provisionalLabel: "Provisional",
  colSource: "Source claim",
  colTarget: "Translated claim",
  colStatus: "Status & origin",
  colActions: "Actions",
  statusProposed: "Pending review",
  statusConfirmed: "Confirmed",
  statusRejected: "Rejected",
  statusLocked: "Locked",
  statusUnknown: "Processing",
  originMachine: "Machine draft",
  originEntered: "Human entered",
  originEdited: "Human edited",
  originUnknown: "Processing",
  btnEdit: "Edit",
  btnConfirm: "Confirm",
  btnSaveConfirm: "Save & confirm",
  btnReject: "Reject",
  btnLock: "Lock",
  btnCancel: "Cancel",
  lockedReason: "Locked and read-only",
  emptyTransTitle: "No translations for this locale yet",
  emptyTransDesc: "Generate machine drafts above, then review and confirm each claim",
  backToDerive: "Back to locale derivation",
  editEmptyError: "Translated claim cannot be empty",
  prohibitedBannerTitle: "Blocked by market prohibited terms (not saved, no charge)",
  prohibitedBannerBody:
    "Generated translation violated market prohibited terms. Nothing was saved and no credits were charged",
  derivePageTitle: "Locale derivation",
  derivePageSubtitle: "Only zh-CN and en-US are supported; source locale is excluded; estimate first",
  backToWorkspace: "Back to workspace",
  deriveModeLabel: "Derivation mode",
  modeDubOnly: "Dub only",
  modeDubLipsync: "Dub with lip sync",
  voiceRequiredLabel: "Licensed voice (required)",
  avatarRequiredLabel: "Licensed avatar (required)",
  avatarOptionalLabel: "Licensed avatar (optional)",
  btnEstimate: "Estimate credits",
  estimatingLabel: "Estimating credits",
  btnSubmitDerive: "Derive locale version",
  submittingDerive: "Creating derived project",
  estimateRequiredHint: "Run a credit estimate before creating the derived locale version",
  voiceMissingHint: "Select an eligible licensed voice for the target locale and region",
  avatarMissingHint: "An eligible avatar is required when lip sync is enabled",
  goConfirmTranslationsBtn: "Review translations",
  derivedListTitle: "Derived locale versions",
  pollHint: "Status refreshes every 4 seconds while versions are in progress",
  emptyDerivedTitle: "No derived locale versions yet",
  emptyDerivedDesc: "Choose target locale settings and estimate credits above to start deriving",
  partialSummaryTemplate: "{done} completed, {failed} failed",
  partialJumpBtn: "View failed item",
  childStatusDraft: "Draft",
  childStatusRunning: "Processing",
  childStatusAwaiting: "Awaiting review",
  childStatusCompleted: "Completed",
  childStatusFailed: "Failed",
  childStatusCancelled: "Cancelled",
  childStatusUnknown: "Processing",
  btnPreview: "Preview",
  btnDownload: "Download",
  btnOpenWorkspace: "Open project",
  btnChangeVoice: "Change voice",
  btnRetryDerive: "Retry derivation",
  creditsUnit: "credits",
  noSourceProjectTitle: "Source video project not found",
  noSourceProjectDesc: "Return to Projects and refresh",
  downloadFailed: "Download failed; please try again later",
  sourceLocaleLabel: "Source locale",
  previewCloseLabel: "Close preview",
};

export function getLocalesMessages(locale: Locale): LocalesMessages {
  return locale === "en-US" ? EN : ZH;
}
