import type { EmbedLocale } from "./embedBridge";

export interface EmbedMessages {
  sourceMatterPrefix: string;
  sourceMatterEmpty: string;
  viewContextButton: string;
  contextDialogTitle: string;
  contextDialogDescription: string;
  contextDialogReadOnlyNote: string;
  contextFieldMatter: string;
  contextFieldCase: string;
  contextFieldScope: string;
  contextFieldMetricVersion: string;
  contextFieldTenantStatus: string;
  contextTenantAligned: string;
  contextTenantNotBound: string;
  contextFieldEmpty: string;
  returnToHostButton: string;
  returningButton: string;
  returnSuccessTitle: string;
  returnSuccessBody: string;
  returnDisabledHint: string;
  waitingTitle: string;
  waitingDescription: string;
  exchangingTitle: string;
  exchangingDescription: string;
  blockedStandaloneTitle: string;
  blockedStandaloneDescription: string;
  blockedOriginTitle: string;
  blockedOriginDescription: string;
  blockedParamTitle: string;
  blockedParamDescription: string;
  blockedConfigTitle: string;
  blockedConfigDescription: string;
  expiredTitle: string;
  expiredDescription: string;
  forbiddenTenantTitle: string;
  forbiddenTenantDescription: string;
  contextMismatchTitle: string;
  contextMismatchDescription: string;
  cancelledTitle: string;
  cancelledDescription: string;
  onboardingTitle: string;
  onboardingDescription: string;
  projectTitleLabel: string;
  projectTitlePlaceholder: string;
  projectTitleRequired: string;
  productLabel: string;
  productNoneOption: string;
  durationLabel: string;
  duration15: string;
  duration30: string;
  aspectRatioLabel: string;
  fastModeLabel: string;
  createProjectButton: string;
  creatingProjectButton: string;
  createProjectError: string;
  projectSectionTitle: string;
  projectStatusLabel: string;
  projectDurationLabel: string;
  projectAspectLabel: string;
  projectReadyHint: string;
  projectPendingHint: string;
  projectReconcilingHint: string;
  recheckDeliveryButton: string;
  envelopeErrorNotice: string;
  envelopeMismatchNotice: string;
  projectLoadErrorTitle: string;
  projectLoadErrorDescription: string;
  retryLoadProjectButton: string;
  handbackChannelNote: string;
  projectStatusLabels: Record<string, string>;
}

const ZH_EMBED_MESSAGES: EmbedMessages = {
  sourceMatterPrefix: "来源工单",
  sourceMatterEmpty: "未传入业务工单标识",
  viewContextButton: "查看上下文",
  contextDialogTitle: "只读来源上下文",
  contextDialogDescription: "以下字段由宿主系统传入，用于关联不可变交付信封。",
  contextDialogReadOnlyNote: "当前信息由宿主系统传入，嵌入模式仅支持只读查看，不修改工单状态。",
  contextFieldMatter: "事项标识",
  contextFieldCase: "案例标识",
  contextFieldScope: "作用域标识",
  contextFieldMetricVersion: "口径版本",
  contextFieldTenantStatus: "团队校验状态",
  contextTenantAligned: "已与当前授权团队一致",
  contextTenantNotBound: "未指定团队约束",
  contextFieldEmpty: "未提供",
  returnToHostButton: "交回宿主",
  returningButton: "正在交回",
  returnSuccessTitle: "已将不可变交付物引用交回宿主",
  returnSuccessBody: "交付物指纹与只读上下文已回传宿主系统，本次操作未修改工单状态。",
  returnDisabledHint: "成片并完成交付信封校验后可交回",
  waitingTitle: "正在验证宿主连接",
  waitingDescription: "请保持在授权宿主窗口内，等待一次性凭证与来源上下文握手完成。",
  exchangingTitle: "正在建立受控会话",
  exchangingDescription: "正在核销一次性凭证并加载来源上下文。",
  blockedStandaloneTitle: "请在授权宿主中打开",
  blockedStandaloneDescription: "受控嵌入入口仅允许在白名单宿主窗口内运行，不支持独立页面直接访问。",
  blockedOriginTitle: "当前宿主来源未获授权",
  blockedOriginDescription: "检测到宿主来源不在允许嵌入白名单内，已中止加载。",
  blockedParamTitle: "检测到地址包含禁止参数，已中止加载",
  blockedParamDescription: "已自动清理当前地址栏历史记录，请从宿主系统通过安全消息通道重新打开。",
  blockedConfigTitle: "未配置允许嵌入的宿主来源",
  blockedConfigDescription: "当前环境未下发有效的嵌入白名单配置，已按默认拒绝策略中止。",
  expiredTitle: "嵌入凭证已失效，请从宿主重新打开",
  expiredDescription: "一次性凭证可能已过期或已被使用。为保证安全，请返回宿主工单重新发起唤起。",
  forbiddenTenantTitle: "当前账号无权访问此工单所属团队",
  forbiddenTenantDescription: "嵌入模式不支持切换团队，请回到宿主系统确认当前授权团队后重试。",
  contextMismatchTitle: "项目来源上下文与宿主不一致",
  contextMismatchDescription: "当前项目的只读来源指针与宿主工单不匹配，已阻止编辑与交回操作。",
  cancelledTitle: "已取消，未交回交付物",
  cancelledDescription: "当前嵌入会话或视频项目已取消，未向宿主发送交付物引用。",
  onboardingTitle: "为当前工单创建视频项目",
  onboardingDescription: "填写基础规格后立即创建项目，五个来源上下文指针将随项目一次性写入并保持只读。",
  projectTitleLabel: "项目标题",
  projectTitlePlaceholder: "请输入短视频项目名称",
  projectTitleRequired: "请先输入项目标题",
  productLabel: "关联商品（可选）",
  productNoneOption: "暂不关联商品",
  durationLabel: "目标时长",
  duration15: "15 秒",
  duration30: "30 秒",
  aspectRatioLabel: "视频画幅",
  fastModeLabel: "快速模式（简化脚本确认步骤）",
  createProjectButton: "创建项目",
  creatingProjectButton: "正在创建",
  createProjectError: "创建项目失败，请检查输入或稍后重试。",
  projectSectionTitle: "已绑定视频项目",
  projectStatusLabel: "当前状态",
  projectDurationLabel: "目标时长",
  projectAspectLabel: "画幅比例",
  projectReadyHint: "交付信封已就绪，可点击交回宿主将不可变交付物引用回传给宿主。",
  projectPendingHint: "成片并完成交付信封校验后可交回宿主。",
  projectReconcilingHint: "当前项目正在等待对账完成，完成后方可交回宿主。",
  recheckDeliveryButton: "重新检查交付状态",
  envelopeErrorNotice: "交付信封尚未就绪或校验未通过，请稍后重试。",
  envelopeMismatchNotice: "返回的交付信封上下文与当前工单不一致，已阻止交回。",
  projectLoadErrorTitle: "无法加载绑定项目",
  projectLoadErrorDescription: "请确认当前账号拥有该项目访问权限，或稍后重试。",
  retryLoadProjectButton: "重试加载项目",
  handbackChannelNote: "交回载荷不包含工作台会话地址或任何令牌，宿主应通过自身认证通道获取成片包。",
  projectStatusLabels: {
    draft: "草稿",
    queued: "排队中",
    generating: "生成中",
    running: "生成中",
    in_progress: "生成中",
    awaiting_review: "待评审",
    ready: "已就绪",
    completed: "已完成",
    reconciling: "等待对账",
    failed: "失败",
    cancelled: "已取消",
  },
};

const EN_EMBED_MESSAGES: EmbedMessages = {
  sourceMatterPrefix: "Source Matter",
  sourceMatterEmpty: "No matter reference provided",
  viewContextButton: "View context",
  contextDialogTitle: "Read-only source context",
  contextDialogDescription: "Passed by the host app and bound to the immutable delivery envelope.",
  contextDialogReadOnlyNote: "Passed by the host app. Read-only in embed mode; ticket status is never modified.",
  contextFieldMatter: "Matter ID",
  contextFieldCase: "Case ID",
  contextFieldScope: "Scope ID",
  contextFieldMetricVersion: "Metric version",
  contextFieldTenantStatus: "Workspace alignment",
  contextTenantAligned: "Matches active authorized workspace",
  contextTenantNotBound: "No workspace constraint specified",
  contextFieldEmpty: "Not provided",
  returnToHostButton: "Return to host",
  returningButton: "Returning",
  returnSuccessTitle: "Immutable deliverable reference returned to host",
  returnSuccessBody: "The artifact fingerprint and read-only context were sent to the host. Ticket status was not modified.",
  returnDisabledHint: "Available after final video and delivery envelope are ready",
  waitingTitle: "Verifying host connection",
  waitingDescription: "Keep this window inside an authorized host app while the handshake completes.",
  exchangingTitle: "Establishing controlled session",
  exchangingDescription: "Redeeming the one-time ticket and loading source context.",
  blockedStandaloneTitle: "Open inside an authorized host",
  blockedStandaloneDescription: "The controlled embed entry can only run inside an allowlisted host frame.",
  blockedOriginTitle: "Host origin not authorized",
  blockedOriginDescription: "The parent host origin is not in the embed allowlist. Loading was stopped.",
  blockedParamTitle: "Forbidden credential parameter detected in URL; loading blocked",
  blockedParamDescription: "The address history was cleared automatically. Reopen from the host app using the secure message channel.",
  blockedConfigTitle: "Embed allowlist is not configured",
  blockedConfigDescription: "No valid allowed frame ancestors were provided by this environment.",
  expiredTitle: "Embed session expired. Reopen from the host app",
  expiredDescription: "The one-time ticket may have expired or already been used. Reopen from the host matter to try again.",
  forbiddenTenantTitle: "Current workspace cannot access this matter",
  forbiddenTenantDescription: "Workspace switching is disabled in embed mode. Confirm the authorized workspace in the host app.",
  contextMismatchTitle: "Project context does not match the host matter",
  contextMismatchDescription: "The bound project context pointers differ from the host matter. Handback is blocked.",
  cancelledTitle: "Cancelled; no deliverable was returned",
  cancelledDescription: "The embed session or project was cancelled. No deliverable reference was sent to the host.",
  onboardingTitle: "Create video project for this matter",
  onboardingDescription: "Enter the base specification to create the project. All five context pointers are stored read-only.",
  projectTitleLabel: "Project title",
  projectTitlePlaceholder: "Enter a short video project title",
  projectTitleRequired: "Please enter a project title",
  productLabel: "Product (optional)",
  productNoneOption: "No linked product",
  durationLabel: "Target duration",
  duration15: "15 s",
  duration30: "30 s",
  aspectRatioLabel: "Aspect ratio",
  fastModeLabel: "Fast mode (streamline script confirmation)",
  createProjectButton: "Create project",
  creatingProjectButton: "Creating",
  createProjectError: "Unable to create the project. Check the inputs and try again.",
  projectSectionTitle: "Bound video project",
  projectStatusLabel: "Status",
  projectDurationLabel: "Duration",
  projectAspectLabel: "Aspect ratio",
  projectReadyHint: "The delivery envelope is ready. Return the immutable deliverable reference to the host app.",
  projectPendingHint: "Available after final video and delivery envelope are ready.",
  projectReconcilingHint: "This project is pending check. Handback will be available once resolved.",
  recheckDeliveryButton: "Recheck delivery status",
  envelopeErrorNotice: "The delivery envelope is not ready or failed verification. Please try again.",
  envelopeMismatchNotice: "The delivery envelope context differs from the active matter. Handback blocked.",
  projectLoadErrorTitle: "Unable to load bound project",
  projectLoadErrorDescription: "Confirm your workspace has access to this project and try again.",
  retryLoadProjectButton: "Retry loading project",
  handbackChannelNote: "The handback payload omits cookie-gated URLs and tokens. Fetch artifacts via the host auth channel.",
  projectStatusLabels: {
    draft: "Draft",
    queued: "Queued",
    generating: "Generating",
    running: "Generating",
    in_progress: "Generating",
    awaiting_review: "Pending review",
    ready: "Ready",
    completed: "Completed",
    reconciling: "Pending check",
    failed: "Failed",
    cancelled: "Cancelled",
  },
};

export function getEmbedMessages(locale: EmbedLocale): EmbedMessages {
  return locale === "en-US" ? EN_EMBED_MESSAGES : ZH_EMBED_MESSAGES;
}
