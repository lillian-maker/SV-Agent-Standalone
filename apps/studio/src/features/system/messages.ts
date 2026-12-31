import type { Locale } from "../../i18n/messages";

export const zhSystemMessages = {
  pageTitle: "关于与帮助",
  pageSubtitle: "查看产品版本、帮助与反馈入口以及服务条款与隐私政策。",
  backToAccount: "返回账户",
  backToCreate: "返回创作",
  helpTitle: "帮助与反馈",
  helpDescription: "在使用过程中遇到问题或有改进建议，请前往帮助中心查看说明并提交反馈。",
  helpAction: "打开帮助与反馈",
  helpUnconfigured: "当前环境暂未配置帮助中心链接",
  aboutTitle: "关于与版本",
  aboutProductLabel: "产品名称",
  aboutVersionLabel: "应用版本",
  aboutBuildLabel: "服务标识",
  aboutDescriptionLabel: "产品定位",
  aboutDescription: "商品事实与结构化短视频生产工作台",
  legalTitle: "条款与隐私",
  legalDescription: "服务条款与隐私政策链接由环境配置提供。",
  termsLabel: "服务条款",
  privacyLabel: "隐私政策",
  openExternalLink: "在新窗口打开",
  linkUnconfigured: "暂未配置",
  loadError: "暂时无法获取平台链接与版本信息，请稍后重试。",
  forbiddenTitle: "无权查看此页面",
  forbiddenDescription: "当前账号权限不足，无法读取平台配置信息。",
  retry: "重试",
  loading: "正在加载系统信息",
};

export const enSystemMessages: typeof zhSystemMessages = {
  pageTitle: "About & Help",
  pageSubtitle: "View product version, help and feedback entry, terms of service, and privacy policy.",
  backToAccount: "Back to Account",
  backToCreate: "Back to Create",
  helpTitle: "Help & Feedback",
  helpDescription: "Visit the help center for guides or to share feedback about your workflow.",
  helpAction: "Open help & feedback",
  helpUnconfigured: "Help center link is not configured in this environment",
  aboutTitle: "About & Version",
  aboutProductLabel: "Product name",
  aboutVersionLabel: "App version",
  aboutBuildLabel: "Service mark",
  aboutDescriptionLabel: "Summary",
  aboutDescription: "Structured short-video production workbench backed by verified product facts",
  legalTitle: "Terms & Privacy",
  legalDescription: "Terms of service and privacy policy links are provided by runtime configuration.",
  termsLabel: "Terms of service",
  privacyLabel: "Privacy policy",
  openExternalLink: "Open in new tab",
  linkUnconfigured: "Not configured",
  loadError: "Unable to load platform links and version details right now. Please retry.",
  forbiddenTitle: "Access denied",
  forbiddenDescription: "Your current role does not have permission to view platform settings.",
  retry: "Retry",
  loading: "Loading system information",
};

export type SystemMessages = typeof zhSystemMessages;

export function getSystemMessages(locale: Locale): SystemMessages {
  return locale === "en-US" ? enSystemMessages : zhSystemMessages;
}
