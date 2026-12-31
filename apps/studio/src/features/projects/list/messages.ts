import { useCallback, useMemo } from "react";

import type { Locale } from "../../../i18n/messages";
import { useI18n } from "../../../i18n/useI18n";

const zh = {
  pageTitle: "视频项目",
  newVideoBtn: "新建视频",
  filterStatusLabel: "项目状态",
  filterStatusAll: "全部状态",
  searchLabel: "搜索项目",
  searchPlaceholder: "搜索项目名称",
  includeArchivedLabel: "显示已归档",
  resetFiltersBtn: "重置筛选",
  loadMoreBtn: "加载更多",
  loadingMore: "正在加载更多",
  shotsProgressTemplate: "{done}/{total} 镜头完成",
  durationTemplate: "{n} 秒",
  creditsUsedTemplate: "已用 {n} 点",
  provisionalBadge: "暂定",
  fastModeBadge: "快速模式",
  archivedBadge: "已归档",
  openProjectBtn: "打开项目",
  archiveBtn: "归档",
  unarchiveBtn: "取消归档",
  archiveSuccessTemplate: "已归档项目「{title}」",
  unarchiveSuccessTemplate: "已取消归档项目「{title}」",
  archiveErrorTitle: "操作未完成",
  archiveErrorFallback: "请稍后重试。",
  cancelledNote: "已取消，未结算点数已退回",
  reconcilingTooltip: "结果核实前对应点数先冻结，不会重复扣费",
  reconcilingLabel: "等待对账说明",
  productPrefix: "商品：",
  thumbnailFallbackLabel: "暂无封面图",
  statusDraft: "草稿",
  statusRunning: "生成中",
  statusAwaitingGate: "待确认",
  statusCompleted: "已完成",
  statusPartialFailure: "部分失败",
  statusFailed: "失败",
  statusCancelled: "已取消",
  statusReconciling: "等待对账",
  statusBlocked: "已阻塞",
  emptyTitle: "还没有视频项目",
  emptyDescription: "输入商品链接、上传图文或写一句想法，即可创建第一条短视频。",
  emptyAction: "去创作第一条视频",
  filteredEmptyTitle: "没有符合条件的项目",
  filteredEmptyDescription: "可以调整筛选条件或重置筛选后查看全部项目。",
  errorTitle: "项目列表暂时无法加载，未产生扣点",
  errorFallback: "请稍后重试。",
  retryBtn: "重试",
  forbiddenTitle: "当前团队无权查看视频项目",
  forbiddenBody: "请打开账户菜单切换到有权限的团队。",
  progressLabelTemplate: "{title} 生成进度",
  listRegionLabel: "项目列表",
  archivedSectionHint: "已归档视图中会标记已归档标签，可随时取消归档。",
  tabProjects: "视频项目",
  tabReplications: "爆款复刻",
  tabBatches: "批量任务",
};

const en: typeof zh = {
  pageTitle: "Projects",
  newVideoBtn: "New video",
  filterStatusLabel: "Project status",
  filterStatusAll: "All statuses",
  searchLabel: "Search projects",
  searchPlaceholder: "Search projects",
  includeArchivedLabel: "Show archived",
  resetFiltersBtn: "Reset filters",
  loadMoreBtn: "Load more",
  loadingMore: "Loading more",
  shotsProgressTemplate: "{done}/{total} {shotWord} ready",
  durationTemplate: "{n}s",
  creditsUsedTemplate: "{n} {creditWord} used",
  provisionalBadge: "Provisional",
  fastModeBadge: "Fast mode",
  archivedBadge: "Archived",
  openProjectBtn: "Open project",
  archiveBtn: "Archive",
  unarchiveBtn: "Unarchive",
  archiveSuccessTemplate: "Archived project {title}",
  unarchiveSuccessTemplate: "Unarchived project {title}",
  archiveErrorTitle: "Action failed",
  archiveErrorFallback: "Please try again.",
  cancelledNote: "Cancelled. Unsettled credits were released",
  reconcilingTooltip: "Credits remain held while verifying outcome to prevent double charges",
  reconcilingLabel: "About pending reconciliation",
  productPrefix: "Product: ",
  thumbnailFallbackLabel: "No cover preview",
  statusDraft: "Draft",
  statusRunning: "Generating",
  statusAwaitingGate: "Awaiting review",
  statusCompleted: "Completed",
  statusPartialFailure: "Partial failure",
  statusFailed: "Failed",
  statusCancelled: "Cancelled",
  statusReconciling: "Pending check",
  statusBlocked: "Blocked",
  emptyTitle: "No video projects yet",
  emptyDescription: "Paste a product link, upload images, or describe an idea to create your first video.",
  emptyAction: "Create your first video",
  filteredEmptyTitle: "No matching projects",
  filteredEmptyDescription: "Adjust your filters or reset them to view all projects.",
  errorTitle: "Unable to load projects. No credits were charged",
  errorFallback: "Please try again.",
  retryBtn: "Retry",
  forbiddenTitle: "This workspace cannot view projects",
  forbiddenBody: "Open the account menu to switch to an authorized workspace.",
  progressLabelTemplate: "{title} progress",
  listRegionLabel: "Project list",
  archivedSectionHint: "Archived items are clearly marked and can be restored anytime.",
  tabProjects: "Projects",
  tabReplications: "Reference remakes",
  tabBatches: "Batch runs",
};

export type ProjectListMessageKey = keyof typeof zh;

export const projectListMessagesByLocale: Record<Locale, Record<ProjectListMessageKey, string>> = {
  "zh-CN": zh,
  "en-US": en,
};

function formatTemplate(template: string, vars?: Record<string, string | number>): string {
  if (!vars) return template;
  return template.replace(/\{([a-zA-Z0-9_]+)\}/g, (match, key: string) =>
    key in vars ? String(vars[key]) : match,
  );
}

export function formatProjectCredits(value: number, locale: Locale): string {
  return new Intl.NumberFormat(locale).format(value);
}

export function formatProjectDate(iso: string | null | undefined): string {
  if (!iso) return "";
  const match = iso.match(/^(\d{4}-\d{2}-\d{2})/);
  return match ? match[1] : iso.slice(0, 10);
}

export function useProjectListMessages() {
  const { locale } = useI18n();
  const dict = projectListMessagesByLocale[locale];
  const t = useCallback(
    (key: ProjectListMessageKey, vars?: Record<string, string | number>) =>
      formatTemplate(dict[key], vars),
    [dict],
  );
  const formatCredits = useCallback((value: number) => formatProjectCredits(value, locale), [locale]);
  return useMemo(() => ({ locale, t, formatCredits }), [locale, t, formatCredits]);
}
