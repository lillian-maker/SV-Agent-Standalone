import type { Locale } from "../../i18n/messages";

export interface TalentMessages {
  shotKindLabel: string;
  shotKindStandard: string;
  shotKindAvatar: string;
  shotKindHolding: string;
  shotKindUnknown: string;
  localeLabel: string;
  targetRegionLabel: string;
  targetRegionPlaceholder: string;
  avatarLabel: string;
  voiceLabel: string;
  selectPlaceholder: string;
  noneOption: string;
  lipSyncLabel: string;
  lipSyncHint: string;
  regionsPrefix: string;
  expiresPrefix: string;
  noExpiry: string;
  noPreviewNote: string;
  regionRequiredHint: string;
  emptyAvatarsReason: string;
  emptyVoicesReason: string;
  loadingAssets: string;
  retryLabel: string;
  estimateHeading: string;
  estimateProvisional: string;
  estimateLoading: string;
  estimateUnavailable: string;
  creditsUnit: string;
  disclosureTitle: string;
  disclosureImplicitNote: string;
  disclosureVisibleLabel: string;
  disclosureCnMandatory: string;
  disclosureNonCnNote: string;
  disclosureBadgeActive: string;
  disclosureBadgeMandatory: string;
  disclosureBadgeOff: string;
  disclosureNextAssembly: string;
  disclosureSaving: string;
  disclosureSaved: string;
  disclosureOptOutTitle: string;
  disclosureOptOutDesc: string;
  disclosureOptOutConfirm: string;
  disclosureOptOutCancel: string;
  regionNames: Record<string, string>;
  errors: Record<string, { headline: string; action: string }>;
  unknownError: { headline: string; action: string };
}

const ZH: TalentMessages = {
  shotKindLabel: "镜头类型",
  shotKindStandard: "普通生成",
  shotKindAvatar: "数字人口播",
  shotKindHolding: "手持商品直播",
  shotKindUnknown: "处理中",
  localeLabel: "目标语言",
  targetRegionLabel: "目标地区",
  targetRegionPlaceholder: "请选择目标地区",
  avatarLabel: "授权形象",
  voiceLabel: "授权音色",
  selectPlaceholder: "请选择",
  noneOption: "不使用形象",
  lipSyncLabel: "启用口型同步",
  lipSyncHint: "启用后将按目标语言音轨对齐口型，并计入对应点数",
  regionsPrefix: "授权地区：",
  expiresPrefix: "到期：",
  noExpiry: "长期有效",
  noPreviewNote: "当前暂不提供形象与音色试看试听，也不开放自定义上传",
  regionRequiredHint: "请先选择目标地区，以筛选可用形象与音色",
  emptyAvatarsReason: "该地区与语言暂无可用形象，请调整目标地区或语言",
  emptyVoicesReason: "该地区与语言暂无可用音色，请调整目标地区或语言",
  loadingAssets: "正在加载已授权资产",
  retryLabel: "重试",
  estimateHeading: "当前镜头预估点数",
  estimateProvisional: "暂定",
  estimateLoading: "正在预估点数",
  estimateUnavailable: "暂无法预估点数",
  creditsUnit: "点",
  disclosureTitle: "AI 生成标识",
  disclosureImplicitNote: "隐式 AI 元数据标识始终写入导出文件，不可关闭",
  disclosureVisibleLabel: "在画面中显示 AI 生成角标",
  disclosureCnMandatory: "目标地区为 CN 时强制显示画面角标，不可关闭",
  disclosureNonCnNote: "其他地区默认显示角标；关闭前须确认自行承担标识责任",
  disclosureBadgeActive: "已启用",
  disclosureBadgeMandatory: "强制显示",
  disclosureBadgeOff: "画面角标已关闭（隐式标识仍写入）",
  disclosureNextAssembly: "标识更改将在下一次合成时生效，已生成的旧成片不会自动重打",
  disclosureSaving: "正在保存标识设置",
  disclosureSaved: "标识设置已更新，将在下一次合成时生效",
  disclosureOptOutTitle: "确认关闭画面 AI 生成角标",
  disclosureOptOutDesc:
    "关闭后，导出画面将不再叠加可见角标，但隐式元数据标识仍会写入。请确认您自行承担所在地区及发布平台的合成内容披露责任。",
  disclosureOptOutConfirm: "我确认自行承担披露责任并关闭",
  disclosureOptOutCancel: "保留角标",
  regionNames: {
    CN: "CN（中国大陆）",
    US: "US（美国）",
    GB: "GB（英国）",
    JP: "JP（日本）",
    DE: "DE（德国）",
    FR: "FR（法国）",
    GLOBAL: "GLOBAL（全球）",
  },
  errors: {
    AVATAR_DUBBING_NOT_ENABLED: {
      headline: "数字人与多语言配音功能当前未开启",
      action: "请确认工作空间功能开关或联系管理员",
    },
    TALENT_LICENSE_NOT_FOUND: {
      headline: "未找到对应的已授权形象或音色记录",
      action: "请刷新可用资产列表并重新选择",
    },
    TALENT_LICENSE_NOT_AUTHORIZED: {
      headline: "所选形象或音色尚未通过合规审核或授权无效",
      action: "请更换其他已授权的形象或音色",
    },
    TALENT_LICENSE_EXPIRED: {
      headline: "所选形象或音色的授权已过期或尚未生效",
      action: "请重新选择仍在有效授权期内的资产",
    },
    TALENT_LICENSE_REGION_REQUIRED: {
      headline: "使用数字人形象或授权音色时必须明确目标地区",
      action: "请先选择标准两位国家代码（如 CN、US）或 GLOBAL",
    },
    TALENT_LICENSE_REGION_INVALID: {
      headline: "目标地区格式无效",
      action: "请仅使用标准 ISO 两位国家代码（如 CN、US）或 GLOBAL",
    },
    TALENT_LICENSE_REGION_RESTRICTED: {
      headline: "所选形象或音色未获当前目标地区的使用授权",
      action: "请更换其他支持该地区的资产，或调整目标地区",
    },
    TALENT_LICENSE_SUBJECT_MISMATCH: {
      headline: "授权主体类型不匹配（肖像与音色不可混用）",
      action: "请在形象栏选择肖像资产，在音色栏选择声音资产",
    },
    TALENT_LICENSE_SCOPE_MISMATCH: {
      headline: "所选形象或音色未授权用于当前镜头类型或语言",
      action: "请调整镜头类型、语言，或更换匹配授权范围的资产",
    },
    LOCALE_NOT_SUPPORTED: {
      headline: "当前目标语言暂未开放",
      action: "本期仅支持 zh-CN 与 en-US",
    },
    TARGET_REGION_NOT_ENABLED: {
      headline: "该地区暂未开放数字人与多语言投放。",
      action: "请选择中国或美国",
    },
    AI_DISCLOSURE_BADGE_REQUIRED_FOR_REGION: {
      headline: "目标地区为 CN 时强制保留 AI 生成画面角标，不可关闭",
      action: "请保持画面角标为开启状态",
    },
    AI_DISCLOSURE_ACK_REQUIRED: {
      headline: "关闭画面 AI 生成角标前，必须确认自行承担披露责任",
      action: "请在确认弹窗中勾选并确认责任后再关闭",
    },
    FACT_TRANSLATION_UNCONFIRMED: {
      headline: "目标语言卖点译文尚未经过人工确认",
      action: "请先前往商品卖点翻译页完成人工确认，再继续配音或派生",
    },
    TRANSLATION_MARKET_PROHIBITED: {
      headline: "生成的译文命中目标市场禁用词规则（未保存译文、未扣除点数）",
      action: "请调整目标地区或修改源卖点表述后重试",
    },
    DERIVE_LOCALE_SAME_AS_SOURCE: {
      headline: "目标语言必须与源项目语言不同",
      action: "请选择与源语言不同的另一语言版本",
    },
    TENANT_TALENT_UPLOAD_DISABLED: {
      headline: "自定义肖像或声音上传功能当前未开放",
      action: "请选用平台预置的已授权形象与音色",
    },
    FACT_NOT_CONFIRMED: {
      headline: "未找到已确认或已锁定的源卖点",
      action: "请先在商品详情页确认卖点后再执行翻译",
    },
    FACT_TRANSLATION_NOT_FOUND: {
      headline: "未找到对应的卖点译文记录",
      action: "请刷新翻译列表后重试",
    },
    FACT_TRANSLATION_EMPTY: {
      headline: "译文内容不能为空",
      action: "请输入有效译文后再保存确认",
    },
    SCRIPT_VALIDATION_FAILED: {
      headline: "提交的译文命中目标市场禁用词规则，未保存",
      action: "请修改译文措辞后重新确认",
    },
    AVATAR_PROVIDER_ERROR: {
      headline: "数字人或口型生成服务暂时不可用",
      action: "请稍后重试",
    },
    TRANSLATION_PROVIDER_ERROR: {
      headline: "翻译服务暂时不可用，已释放预扣点数",
      action: "请稍后重试",
    },
    RATE_LIMITED: {
      headline: "操作过于频繁，请求被限流",
      action: "请稍候片刻再重试",
    },
    IDEMPOTENCY_CONFLICT: {
      headline: "该操作正在处理中或请求参数已变更",
      action: "请勿重复提交，稍后刷新查看最新状态",
    },
    INSUFFICIENT_CREDITS: {
      headline: "当前点数余额不足，本次未扣除点数",
      action: "请前往用量与点数页充值后重试",
    },
    PRODUCT_NOT_FOUND: {
      headline: "未找到对应商品或尚无卖点快照",
      action: "请返回商品列表确认商品状态",
    },
    VIDEO_PROJECT_NOT_FOUND: {
      headline: "未找到对应的源视频项目",
      action: "请返回项目列表刷新后重试",
    },
  },
  unknownError: {
    headline: "操作未能完成",
    action: "请稍后重试",
  },
};

const EN: TalentMessages = {
  shotKindLabel: "Shot type",
  shotKindStandard: "Standard generation",
  shotKindAvatar: "Avatar talking head",
  shotKindHolding: "Product holding live",
  shotKindUnknown: "Processing",
  localeLabel: "Target locale",
  targetRegionLabel: "Target region",
  targetRegionPlaceholder: "Select target region",
  avatarLabel: "Licensed avatar",
  voiceLabel: "Licensed voice",
  selectPlaceholder: "Select",
  noneOption: "No avatar",
  lipSyncLabel: "Enable lip sync",
  lipSyncHint: "Aligns lip motion to the target-locale audio track and adds corresponding credits",
  regionsPrefix: "Regions: ",
  expiresPrefix: "Expires: ",
  noExpiry: "No expiration",
  noPreviewNote: "Asset preview and custom uploads are not available in this release",
  regionRequiredHint: "Select a target region to filter eligible avatars and voices",
  emptyAvatarsReason: "No eligible avatars for this region and locale; adjust filters",
  emptyVoicesReason: "No eligible voices for this region and locale; adjust filters",
  loadingAssets: "Loading licensed assets",
  retryLabel: "Retry",
  estimateHeading: "Estimated shot credits",
  estimateProvisional: "Provisional",
  estimateLoading: "Estimating credits",
  estimateUnavailable: "Credit estimate unavailable",
  creditsUnit: "credits",
  disclosureTitle: "AI disclosure",
  disclosureImplicitNote: "Implicit AI metadata is always embedded and cannot be disabled",
  disclosureVisibleLabel: "Show visible AI-generated badge",
  disclosureCnMandatory: "Mandatory for target region CN and cannot be turned off",
  disclosureNonCnNote: "Enabled by default outside CN; disabling requires accepting disclosure responsibility",
  disclosureBadgeActive: "Enabled",
  disclosureBadgeMandatory: "Mandatory",
  disclosureBadgeOff: "Visible badge off (implicit metadata active)",
  disclosureNextAssembly: "Changes take effect on the next assembly; existing videos are unchanged",
  disclosureSaving: "Saving disclosure setting",
  disclosureSaved: "Disclosure setting updated for the next assembly",
  disclosureOptOutTitle: "Disable visible AI badge",
  disclosureOptOutDesc:
    "The visible badge will be removed from the video frame while implicit metadata remains embedded. Confirm that you accept responsibility for disclosure under local rules and platform policies.",
  disclosureOptOutConfirm: "Accept responsibility and turn off",
  disclosureOptOutCancel: "Keep badge",
  regionNames: {
    CN: "CN (Mainland China)",
    US: "US (United States)",
    GB: "GB (United Kingdom)",
    JP: "JP (Japan)",
    DE: "DE (Germany)",
    FR: "FR (France)",
    GLOBAL: "GLOBAL",
  },
  errors: {
    AVATAR_DUBBING_NOT_ENABLED: {
      headline: "Avatar and multilingual dubbing is currently disabled",
      action: "Check workspace feature availability or contact an administrator",
    },
    TALENT_LICENSE_NOT_FOUND: {
      headline: "Licensed avatar or voice asset could not be found",
      action: "Refresh the eligible asset list and select again",
    },
    TALENT_LICENSE_NOT_AUTHORIZED: {
      headline: "The selected avatar or voice is not approved or authorized",
      action: "Select another approved and authorized asset",
    },
    TALENT_LICENSE_EXPIRED: {
      headline: "Authorization for the selected avatar or voice has expired or is not yet active",
      action: "Select another asset with valid authorization",
    },
    TALENT_LICENSE_REGION_REQUIRED: {
      headline: "Target region is required when using a licensed avatar or voice",
      action: "Select an ISO two-letter country code (such as CN or US) or GLOBAL",
    },
    TALENT_LICENSE_REGION_INVALID: {
      headline: "Invalid target region format",
      action: "Use an ISO two-letter country code (such as CN or US) or GLOBAL",
    },
    TALENT_LICENSE_REGION_RESTRICTED: {
      headline: "The selected avatar or voice is not licensed for this target region",
      action: "Choose another eligible asset or change the target region",
    },
    TALENT_LICENSE_SUBJECT_MISMATCH: {
      headline: "Asset type mismatch: avatars and voices cannot be mixed",
      action: "Select an avatar asset for likeness and a voice asset for audio",
    },
    TALENT_LICENSE_SCOPE_MISMATCH: {
      headline: "The selected avatar or voice is not licensed for this shot type or locale",
      action: "Adjust the shot type, locale, or select another eligible asset",
    },
    LOCALE_NOT_SUPPORTED: {
      headline: "Target locale is not supported",
      action: "Only zh-CN and en-US are supported in this release",
    },
    TARGET_REGION_NOT_ENABLED: {
      headline: "This region is not yet open for avatar and multilingual delivery.",
      action: "Please choose China or United States",
    },
    AI_DISCLOSURE_BADGE_REQUIRED_FOR_REGION: {
      headline: "A visible AI badge is mandatory for region CN and cannot be turned off",
      action: "Keep the visible AI badge enabled",
    },
    AI_DISCLOSURE_ACK_REQUIRED: {
      headline: "Acknowledge disclosure responsibility before disabling the visible AI badge",
      action: "Confirm responsibility in the dialog before turning off the badge",
    },
    FACT_TRANSLATION_UNCONFIRMED: {
      headline: "Target-locale selling-point translations are not yet confirmed",
      action: "Confirm translations on the product page before dubbing or deriving",
    },
    TRANSLATION_MARKET_PROHIBITED: {
      headline: "Generated translation violated market prohibited terms (not saved, no credits charged)",
      action: "Adjust the target region or revise the source claim and try again",
    },
    DERIVE_LOCALE_SAME_AS_SOURCE: {
      headline: "Target locale must differ from the source project locale",
      action: "Choose the other supported locale",
    },
    TENANT_TALENT_UPLOAD_DISABLED: {
      headline: "Custom avatar and voice uploads are disabled",
      action: "Select a platform-licensed avatar or voice",
    },
    FACT_NOT_CONFIRMED: {
      headline: "No confirmed or locked selling points found",
      action: "Confirm selling points on the product page before translating",
    },
    FACT_TRANSLATION_NOT_FOUND: {
      headline: "Translation record could not be found",
      action: "Refresh the translation list and try again",
    },
    FACT_TRANSLATION_EMPTY: {
      headline: "Translated claim cannot be empty",
      action: "Enter translated text before saving and confirming",
    },
    SCRIPT_VALIDATION_FAILED: {
      headline: "Submitted translation violated market prohibited terms and was not saved",
      action: "Revise the wording and confirm again",
    },
    AVATAR_PROVIDER_ERROR: {
      headline: "The avatar or lip-sync service is temporarily unavailable",
      action: "Please try again later",
    },
    TRANSLATION_PROVIDER_ERROR: {
      headline: "Translation service is temporarily unavailable; reserved credits were released",
      action: "Please try again later",
    },
    RATE_LIMITED: {
      headline: "Too many requests; rate limit reached",
      action: "Please wait a moment and try again",
    },
    IDEMPOTENCY_CONFLICT: {
      headline: "This request is already in progress or its parameters changed",
      action: "Avoid duplicate submits and refresh to check status",
    },
    INSUFFICIENT_CREDITS: {
      headline: "Insufficient credits; no credits were charged",
      action: "Top up in Credits and try again",
    },
    PRODUCT_NOT_FOUND: {
      headline: "Product or selling-point snapshot not found",
      action: "Return to Products and verify status",
    },
    VIDEO_PROJECT_NOT_FOUND: {
      headline: "Source video project not found",
      action: "Return to Projects and refresh",
    },
  },
  unknownError: {
    headline: "Operation could not be completed",
    action: "Please try again later",
  },
};

export function getTalentMessages(locale: Locale): TalentMessages {
  return locale === "en-US" ? EN : ZH;
}
