import type { Locale } from "../../i18n/messages";

const zh = {
  // Navigation & page headers
  tabProjects: "视频项目",
  tabReplications: "爆款复刻",
  tabBatches: "批量任务",
  listTitle: "爆款复刻",
  listRegionLabel: "爆款复刻任务列表",
  newReplicationBtn: "新建复刻",
  backToList: "返回复刻列表",
  detailTitle: "爆款复刻详情",
  loadingLabel: "正在加载复刻任务",
  retryBtn: "重试",
  loadMoreBtn: "加载更多",
  forbiddenTitle: "无权访问爆款复刻",
  forbiddenBody: "当前团队或角色无权访问爆款复刻任务，请切换团队或返回项目列表",
  errorTitle: "无法加载复刻任务",
  errorFallback: "请求暂时失败，请稍后重试",
  emptyTitle: "还没有爆款复刻任务",
  emptyDescription: "上传一条参考视频并确认权利声明，即可拆解结构并套用到您的商品",

  // Status labels (9 backend states + unknown fallback)
  statusDraft: "草稿",
  statusDecomposing: "拆解中",
  statusDecomposed: "已拆解",
  statusContractFrozen: "合同已冻结",
  statusAdapting: "套用中",
  statusAdapted: "已套用",
  statusFailed: "失败",
  statusCancelled: "已取消",
  statusReconciling: "等待对账",
  statusUnknown: "处理中",

  // Create panel (/create 4th tab)
  createPanelTitle: "上传参考视频",
  createDropzoneTitle: "拖入参考视频或点击选择",
  createDropzoneHint: "支持 MP4、MOV、WebM 格式；仅用于提取结构特征分析",
  createDropzoneSelectBtn: "选择参考视频",
  createUploadingLabel: "正在上传参考视频",
  createUploadedReady: "参考视频已就绪",
  createRemoveFileBtn: "移除视频",
  createLanguageLabel: "脚本语言",
  createLanguageZh: "中文",
  createLanguageEn: "英文",
  createRetentionNotice: "参考视频仅保留 7 天，到期自动清除；不提供原视频下载",
  createRightsTitle: "参考视频权利声明",
  // 待法务定稿: verbatim text from apps/api/app/domain/viral_replication/rights.py
  createRightsText:
    "我确认已合法持有或获授权上传本参考视频，仅用于提取视频结构与节奏特征进行分析，不用于复制其画面、音频、配乐、人物肖像、商标、品牌标识或原始文案。我理解系统不会迁移原视频素材，且上传文件将仅保留有限周期后自动删除。",
  createRightsCheckboxLabel: "我已阅读并同意上述参考视频权利声明",
  createRightsRequiredHint: "请先勾选权利声明后提交",
  createUploadRequiredHint: "请先上传并通过校验的参考视频",
  createSubmitBtn: "创建并开始结构拆解",
  createSubmittingBtn: "正在提交",
  createCreditsNote: "拆解与套用费用以服务端实时返回为准，本次创建草稿不扣点",

  // Detail sections
  summaryHeading: "参考视频与任务信息",
  durationLabel: "目标时长",
  secondsUnit: "秒",
  aspectRatioLabel: "画面尺寸",
  refDurationLabel: "参考视频时长",
  mechanismLabel: "主机制",
  componentLabel: "可变组件",
  provisionalBadge: "暂定",
  creditsDecomposeLabel: "拆解点数",
  creditsAdaptLabel: "套用点数",
  creditsUnit: "点",
  purgedBannerTitle: "参考视频已按保留期清除",
  purgedBannerBody: "参考视频已超过 7 天保留期并自动删除，相关重新拆解与预览已禁用；已生成的结构分析仍可只读查看",
  previewUnavailableTitle: "当前环境不支持预览或下载参考视频",
  previewUnavailableBody: "出于版权最小化保护，不提供原视频下载；您仍可继续查看下方结构与节奏分析结果",
  reconcilingBannerTitle: "结果核实中",
  reconcilingBannerBody: "正在核对本阶段处理结果，核实完成前冻结点数不会重复扣费",
  decomposeBtn: "开始结构拆解",
  decomposeDisabledPurged: "参考视频已清除，无法重新发起拆解",
  decomposeDisabledRights: "请先勾选权利声明后发起拆解",
  decompositionHeading: "拆解结果与时间轴",
  cutCountLabel: "切点数",
  cutDegradedBadge: "切点识别已降级",
  transcriptLabel: "口播转写",
  transcriptObserved: "已观测",
  unknownLabel: "未知",
  timelineCaption: "参考视频时间轴结构要素",
  timelineColRange: "时间段",
  timelineColDimension: "结构维度",
  timelineColAvailability: "可用性",
  timelineObserved: "已观测",
  timelineEmpty: "尚未生成拆解结果，请先发起结构拆解",
  unknownsHeading: "未观测或未知要素",

  // Pattern hypothesis 3 columns
  patternHeading: "学什么 / 可替换 / 不学什么",
  patternKeepTitle: "学什么",
  patternReplaceTitle: "可替换",
  patternProhibitTitle: "不学什么",
  patternEmpty: "暂无规律项",

  // Contract freeze
  freezeHeading: "绑定商品并冻结复刻合同",
  freezeProductLabel: "选择商品",
  freezeProductPlaceholder: "请选择商品",
  freezeFactsLabel: "选择已确认卖点",
  freezeFactsEmpty: "该商品暂无已确认卖点，请先前往商品页确认",
  freezeFactUnconfirmedHint: "未确认或已驳回，不可绑定",
  freezeNoProductLink: "前往商品管理确认卖点",
  freezeMechanismLabel: "主机制（单选）",
  freezeComponentLabel: "唯一可变组件",
  freezeSubmitBtn: "冻结复刻合同",
  freezeFrozenBadge: "合同已冻结",
  freezeFrozenBody: "合同内容已锁定不可修改，接下来可以套用到您的商品生成合规分镜",

  // Fact mapping & unsupported claims
  mappingHeading: "卖点映射与无法支持的宣称",
  mappingBoundLabel: "已绑定卖点",
  mappingExcludedLabel: "已排除卖点",
  mappingUnsupportedLabel: "无法支持",
  unsupportedPrefix: "无法支持，不会出现在成片里",
  goAddFactsLink: "去补充和确认卖点",

  // Adapt & originality
  adaptHeading: "套用生成与原创度检查",
  adaptBtn: "套用到我的商品",
  adaptHint: "将按已冻结合同与已确认卖点生成脚本与分镜草稿",
  originalityHeading: "原创度检查结果",
  originalityPassed: "通过防照搬检查",
  originalityBlocked: "原创度检查未通过，已拦截并退回预扣点数",

  // Storyboard review & project creation (Q6)
  storyboardHeading: "分镜草稿审核",
  storyboardStatusApproved: "已批准",
  storyboardStatusRejected: "已驳回",
  storyboardStatusPending: "待审核",
  storyboardShotPrefix: "镜头",
  storyboardApproveBtn: "批准分镜",
  storyboardRejectBtn: "驳回分镜",
  storyboardApproveDialogTitle: "确认批准分镜草稿",
  storyboardApproveDialogDesc: "批准后即可基于此分镜创建视频项目，项目仍保留脚本闸门",
  storyboardRejectDialogTitle: "确认驳回分镜草稿",
  storyboardRejectDialogDesc: "驳回后当前分镜将不能用于创建视频项目",
  createProjectBtn: "创建视频项目",
  createProjectDisabledHint: "请先批准分镜草稿后再创建视频项目",
  createProjectCreatedLink: "进入视频项目工作区",
  scriptGateNote: "创建后仍需在项目工作区经过脚本闸门确认，不会跳过审核",

  // Error messages
  errRightsRequired: "请先勾选并确认参考视频权利声明，本次未扣点",
  errRightsBlocked: "参考视频未能通过权利校验，已阻止继续处理，本次未扣点",
  errVideoTooLong: "参考视频时长超过系统上限，请裁剪后重新上传，本次未扣点",
  errProbeFailed: "无法读取参考视频信息，请确认文件完整且格式受支持后重试",
  errVideoPurged: "参考视频已按保留期清除，请重新上传后再试",
  errOriginalityCopy: "套用结果与参考文案相似度过高，已拦截并退回预扣点数，请调整卖点或换用其他组件后重试",
  errAlreadyFrozen: "复刻合同已冻结，不可修改",
  errNotFrozen: "请先冻结合同，再发起套用",
  errFactUnconfirmed: "所选卖点包含未确认或已驳回条目，请前往商品页确认后再试",
  errStoryboardNotApproved: "请先批准分镜草稿，再创建视频项目",
  errStoryboardStale: "分镜关联的卖点或脚本已发生变化，当前审批已过期，请刷新后重新核对",
  errStoryboardNotFound: "未找到对应的分镜草稿，请刷新页面后重试",
  errIdempotencyConflict: "同一请求键已被用于不同操作参数，请刷新页面后重试",
  errRateLimited: "操作过于频繁，请稍后再试，本次未扣点",
  errUploadType: "不支持的视频格式，请选择 MP4、MOV 或 WebM 文件",
  errUploadSize: "视频文件超出大小上限，请压缩或裁剪后重试",
  errUploadGeneric: "参考视频上传失败，请重试",
  errInsufficientCredits: "当前可用点数不足，本次未扣点",
  errGeneric: "操作失败，请稍后重试",

  // Mechanism display labels
  mechNarrative: "叙事反转",
  mechProof: "效果实证",
  mechPov: "体验视角",
  mechAttention: "注意节奏",
  mechConversion: "转化动作",
  mechTrend: "趋势原生",
  // Component display labels
  compNarrativeArc: "叙事弧线",
  compProofDevice: "实证道具",
  compExperiencePov: "体验视角",
  compHookTrigger: "开头钩子",
  compRevealCadence: "揭示节奏",
  compCaptionCadence: "字幕节奏",
  compVisualContrast: "视觉对比",
  compSonicTiming: "声效卡点",
  compObjectionResolution: "顾虑化解",
  compPromotionContract: "促单表达",
  compCtaInvitation: "行动号召",
  compActionPath: "转化路径",
  compTrendSignalBinding: "趋势绑定",
  compTrendSemanticFrame: "趋势语境",
  compTemplateGrammar: "模板语法",
  compAudioFunction: "音频功能",
  // Dimension labels
  dimHook: "开头钩子",
  dimProofDemo: "实证演示",
  dimAudioCadence: "音频节奏",
  dimCta: "行动号召",
  dimBody: "主体展开",
  // Count formatting
  itemCountSuffix: "条",
  shotDurationSuffix: "秒",
};

const en: typeof zh = {
  tabProjects: "Projects",
  tabReplications: "Reference remakes",
  tabBatches: "Batch runs",
  listTitle: "Reference remakes",
  listRegionLabel: "Reference remake jobs",
  newReplicationBtn: "New remake",
  backToList: "Back to remakes",
  detailTitle: "Reference remake detail",
  loadingLabel: "Loading remake job",
  retryBtn: "Retry",
  loadMoreBtn: "Load more",
  forbiddenTitle: "Access denied",
  forbiddenBody: "Your workspace or role cannot access reference remakes. Switch workspace or return to Projects",
  errorTitle: "Unable to load remake jobs",
  errorFallback: "The request failed. Please try again shortly",
  emptyTitle: "No reference remakes yet",
  emptyDescription: "Upload a reference video and confirm the rights declaration to analyze its structure and adapt it to your product",

  statusDraft: "Draft",
  statusDecomposing: "Analyzing",
  statusDecomposed: "Analyzed",
  statusContractFrozen: "Contract locked",
  statusAdapting: "Adapting",
  statusAdapted: "Adapted",
  statusFailed: "Failed",
  statusCancelled: "Cancelled",
  statusReconciling: "Pending verification",
  statusUnknown: "Processing",

  createPanelTitle: "Upload reference video",
  createDropzoneTitle: "Drop a reference video or browse",
  createDropzoneHint: "Supports MP4, MOV, and WebM for structural pattern analysis only",
  createDropzoneSelectBtn: "Choose reference video",
  createUploadingLabel: "Uploading reference video",
  createUploadedReady: "Reference video ready",
  createRemoveFileBtn: "Remove video",
  createLanguageLabel: "Script language",
  createLanguageZh: "Chinese",
  createLanguageEn: "English",
  createRetentionNotice: "Reference videos are retained for 7 days and purged automatically; downloads are disabled",
  createRightsTitle: "Reference video rights declaration",
  // 待法务定稿: literal English translation of rights.py wording
  createRightsText:
    "I confirm that I lawfully hold or am authorized to upload this reference video solely for extracting structural and pacing patterns for analysis, and not for copying its visuals, audio, music, likenesses, trademarks, brand marks, or original copy. I understand that original media will not be carried over and that the uploaded file will be automatically deleted after a limited retention period.",
  createRightsCheckboxLabel: "I have read and agree to the reference video rights declaration above",
  createRightsRequiredHint: "Confirm the rights declaration to continue",
  createUploadRequiredHint: "Upload and verify a reference video first",
  createSubmitBtn: "Create and analyze structure",
  createSubmittingBtn: "Submitting",
  createCreditsNote: "Analysis and adaptation credits follow server quotes; creating a draft charges 0 credits",

  summaryHeading: "Reference video and job summary",
  durationLabel: "Target duration",
  secondsUnit: "s",
  aspectRatioLabel: "Aspect ratio",
  refDurationLabel: "Source duration",
  mechanismLabel: "Primary mechanism",
  componentLabel: "Changeable component",
  provisionalBadge: "Provisional",
  creditsDecomposeLabel: "Analysis credits",
  creditsAdaptLabel: "Adapt credits",
  creditsUnit: "credits",
  purgedBannerTitle: "Reference video purged per retention policy",
  purgedBannerBody: "The source video passed the 7-day retention window and was removed. Preview and re-analysis are disabled while existing structure stays read-only",
  previewUnavailableTitle: "Reference video preview and download are unavailable",
  previewUnavailableBody: "Downloads are disabled to minimize copyright retention; structural findings remain visible below",
  reconcilingBannerTitle: "Pending verification",
  reconcilingBannerBody: "This stage is being verified. Held credits will not be charged twice",
  decomposeBtn: "Analyze structure",
  decomposeDisabledPurged: "Reference video was purged and cannot be re-analyzed",
  decomposeDisabledRights: "Confirm the rights declaration before analyzing",
  decompositionHeading: "Structural timeline",
  cutCountLabel: "Scene cuts",
  cutDegradedBadge: "Cut detection degraded",
  transcriptLabel: "Transcript",
  transcriptObserved: "Observed",
  unknownLabel: "Unknown",
  timelineCaption: "Reference video structural timeline",
  timelineColRange: "Time range",
  timelineColDimension: "Dimension",
  timelineColAvailability: "Availability",
  timelineObserved: "Observed",
  timelineEmpty: "No decomposition data yet. Start structure analysis first",
  unknownsHeading: "Unobserved or unknown elements",

  patternHeading: "Keep / Replace / Do not copy",
  patternKeepTitle: "Keep",
  patternReplaceTitle: "Replace",
  patternProhibitTitle: "Do not copy",
  patternEmpty: "No items",

  freezeHeading: "Bind product and lock remake contract",
  freezeProductLabel: "Product",
  freezeProductPlaceholder: "Select a product",
  freezeFactsLabel: "Confirmed selling points",
  freezeFactsEmpty: "No confirmed selling points for this product yet",
  freezeFactUnconfirmedHint: "Unconfirmed or rejected, cannot bind",
  freezeNoProductLink: "Open Products to confirm selling points",
  freezeMechanismLabel: "Primary mechanism",
  freezeComponentLabel: "Changeable component",
  freezeSubmitBtn: "Lock remake contract",
  freezeFrozenBadge: "Contract locked",
  freezeFrozenBody: "The contract is immutable. You can now adapt it to your product to draft a compliant storyboard",

  mappingHeading: "Fact mapping and unsupported claims",
  mappingBoundLabel: "Bound facts",
  mappingExcludedLabel: "Excluded facts",
  mappingUnsupportedLabel: "Unsupported",
  unsupportedPrefix: "Unsupported, will not appear in final video",
  goAddFactsLink: "Add or confirm selling points",

  adaptHeading: "Adaptation and originality check",
  adaptBtn: "Adapt to my product",
  adaptHint: "Generates a script and draft storyboard strictly from the locked contract and confirmed facts",
  originalityHeading: "Originality report",
  originalityPassed: "Passed anti-copy checks",
  originalityBlocked: "Originality check blocked the output and released held credits",

  storyboardHeading: "Storyboard draft review",
  storyboardStatusApproved: "Approved",
  storyboardStatusRejected: "Rejected",
  storyboardStatusPending: "Pending review",
  storyboardShotPrefix: "Shot",
  storyboardApproveBtn: "Approve storyboard",
  storyboardRejectBtn: "Reject storyboard",
  storyboardApproveDialogTitle: "Approve storyboard draft",
  storyboardApproveDialogDesc: "Once approved, you can create a video project that still goes through the script gate",
  storyboardRejectDialogTitle: "Reject storyboard draft",
  storyboardRejectDialogDesc: "A rejected storyboard cannot be used to create a video project",
  createProjectBtn: "Create video project",
  createProjectDisabledHint: "Approve the storyboard draft before creating a video project",
  createProjectCreatedLink: "Open project workspace",
  scriptGateNote: "Created projects still require script gate review in the workspace",

  errRightsRequired: "Confirm the reference video rights declaration first; no credits were charged",
  errRightsBlocked: "Rights check blocked this reference video; no credits were charged",
  errVideoTooLong: "Reference video exceeds the maximum allowed duration; no credits were charged",
  errProbeFailed: "Could not read reference video metadata. Please upload a valid file",
  errVideoPurged: "Reference video was purged per retention policy. Please upload a new video",
  errOriginalityCopy: "Adapted copy was too close to the reference video. It was blocked and held credits were released",
  errAlreadyFrozen: "The remake contract is already locked and immutable",
  errNotFrozen: "Lock the remake contract before starting adaptation",
  errFactUnconfirmed: "Selected facts include unconfirmed or rejected items. Confirm them on the product page first",
  errStoryboardNotApproved: "Approve the storyboard draft before creating a video project",
  errStoryboardStale: "The linked facts or script changed and this storyboard approval is stale. Refresh and review again",
  errStoryboardNotFound: "The requested storyboard draft was not found. Refresh and try again",
  errIdempotencyConflict: "This idempotency key was already used with different input. Refresh and retry",
  errRateLimited: "Too many requests. Please wait a moment and try again; no credits were charged",
  errUploadType: "Unsupported video format. Choose an MP4, MOV, or WebM file",
  errUploadSize: "Video file exceeds the size limit. Trim or compress it and try again",
  errUploadGeneric: "Reference video upload failed. Please try again",
  errInsufficientCredits: "Insufficient available credits; no credits were charged",
  errGeneric: "Action failed. Please try again",

  mechNarrative: "Narrative transformation",
  mechProof: "Proof demonstration",
  mechPov: "Experience POV",
  mechAttention: "Attention grammar",
  mechConversion: "Conversion action",
  mechTrend: "Trend native",
  compNarrativeArc: "Narrative arc",
  compProofDevice: "Proof device",
  compExperiencePov: "Experience POV",
  compHookTrigger: "Hook trigger",
  compRevealCadence: "Reveal cadence",
  compCaptionCadence: "Caption cadence",
  compVisualContrast: "Visual contrast",
  compSonicTiming: "Sonic timing",
  compObjectionResolution: "Objection resolution",
  compPromotionContract: "Promotion contract",
  compCtaInvitation: "CTA invitation",
  compActionPath: "Action path",
  compTrendSignalBinding: "Trend signal binding",
  compTrendSemanticFrame: "Trend semantic frame",
  compTemplateGrammar: "Template grammar",
  compAudioFunction: "Audio function",
  dimHook: "Hook",
  dimProofDemo: "Proof demo",
  dimAudioCadence: "Audio cadence",
  dimCta: "Call to action",
  dimBody: "Body",
  itemCountSuffix: "items",
  shotDurationSuffix: "s",
};

export type ReplicateMessages = typeof zh;

export function getReplicateMessages(locale: Locale): ReplicateMessages {
  return locale === "en-US" ? en : zh;
}

export function localizeMechanism(mechanism: string | null | undefined, m: ReplicateMessages): string {
  switch (mechanism) {
    case "narrative-transformation":
      return m.mechNarrative;
    case "proof-demonstration":
      return m.mechProof;
    case "experience-pov":
      return m.mechPov;
    case "attention-grammar":
      return m.mechAttention;
    case "conversion-action":
      return m.mechConversion;
    case "trend-native":
      return m.mechTrend;
    default:
      return m.unknownLabel;
  }
}

export function localizeComponent(component: string | null | undefined, m: ReplicateMessages): string {
  switch (component) {
    case "narrative_arc":
      return m.compNarrativeArc;
    case "proof_device":
      return m.compProofDevice;
    case "experience_pov":
      return m.compExperiencePov;
    case "hook_trigger":
      return m.compHookTrigger;
    case "reveal_cadence":
      return m.compRevealCadence;
    case "caption_cadence":
      return m.compCaptionCadence;
    case "visual_contrast":
      return m.compVisualContrast;
    case "sonic_timing":
      return m.compSonicTiming;
    case "objection_resolution":
      return m.compObjectionResolution;
    case "promotion_contract":
      return m.compPromotionContract;
    case "cta_invitation":
      return m.compCtaInvitation;
    case "action_path":
      return m.compActionPath;
    case "trend_signal_binding":
      return m.compTrendSignalBinding;
    case "trend_semantic_frame":
      return m.compTrendSemanticFrame;
    case "template_grammar":
      return m.compTemplateGrammar;
    case "audio_function":
      return m.compAudioFunction;
    default:
      return component || m.unknownLabel;
  }
}

export function localizeDimension(dimension: string | null | undefined, m: ReplicateMessages): string {
  switch (dimension) {
    case "hook":
      return m.dimHook;
    case "proof":
    case "proof_demo":
      return m.dimProofDemo;
    case "audio_cadence":
      return m.dimAudioCadence;
    case "cta":
      return m.dimCta;
    case "body":
      return m.dimBody;
    default:
      return dimension || m.unknownLabel;
  }
}

export function localizeReplicateError(code: string | null | undefined, m: ReplicateMessages): string {
  switch (code) {
    case "REFERENCE_RIGHTS_REQUIRED":
      return m.errRightsRequired;
    case "REFERENCE_RIGHTS_BLOCKED":
      return m.errRightsBlocked;
    case "REFERENCE_VIDEO_TOO_LONG":
      return m.errVideoTooLong;
    case "REFERENCE_PROBE_FAILED":
      return m.errProbeFailed;
    case "REFERENCE_VIDEO_PURGED":
    case "REFERENCE_VIDEO_PURGED_TIMEOUT":
      return m.errVideoPurged;
    case "ORIGINALITY_COPY_DETECTED":
      return m.errOriginalityCopy;
    case "REPLICATION_CONTRACT_ALREADY_FROZEN":
      return m.errAlreadyFrozen;
    case "REPLICATION_CONTRACT_NOT_FROZEN":
      return m.errNotFrozen;
    case "FACT_UNCONFIRMED":
      return m.errFactUnconfirmed;
    case "STORYBOARD_NOT_APPROVED":
      return m.errStoryboardNotApproved;
    case "STORYBOARD_APPROVAL_STALE":
      return m.errStoryboardStale;
    case "STORYBOARD_NOT_FOUND":
      return m.errStoryboardNotFound;
    case "IDEMPOTENCY_CONFLICT":
      return m.errIdempotencyConflict;
    case "RATE_LIMITED":
    case "STUDIO_RATE_LIMITED":
    case "TOO_MANY_REQUESTS":
      return m.errRateLimited;
    case "UPLOAD_PRECHECK_TYPE":
      return m.errUploadType;
    case "UPLOAD_PRECHECK_SIZE":
      return m.errUploadSize;
    case "INSUFFICIENT_CREDITS":
      return m.errInsufficientCredits;
    default:
      return m.errGeneric;
  }
}
