import type { Locale } from "../../i18n/messages";

export type CanonicalQuotaErrorCode =
  | "QUOTA_DAILY_CREDITS_EXCEEDED"
  | "QUOTA_MONTHLY_CREDITS_EXCEEDED"
  | "QUOTA_SINGLE_RUN_CREDITS_EXCEEDED"
  | "QUOTA_BATCH_CREDITS_EXCEEDED"
  | "QUOTA_BATCH_VARIANTS_EXCEEDED"
  | "QUOTA_CONCURRENT_SHOTS_EXCEEDED"
  | "CONCURRENT_PROJECT_LIMIT_REACHED";

const LEGACY_QUOTA_MAP: Record<string, CanonicalQuotaErrorCode> = {
  TENANT_MONTHLY_CREDIT_QUOTA_EXCEEDED: "QUOTA_MONTHLY_CREDITS_EXCEEDED",
  SINGLE_RUN_CAP_EXCEEDED: "QUOTA_SINGLE_RUN_CREDITS_EXCEEDED",
};

const CANONICAL_QUOTA_CODES = new Set<string>([
  "QUOTA_DAILY_CREDITS_EXCEEDED",
  "QUOTA_MONTHLY_CREDITS_EXCEEDED",
  "QUOTA_SINGLE_RUN_CREDITS_EXCEEDED",
  "QUOTA_BATCH_CREDITS_EXCEEDED",
  "QUOTA_BATCH_VARIANTS_EXCEEDED",
  "QUOTA_CONCURRENT_SHOTS_EXCEEDED",
  "CONCURRENT_PROJECT_LIMIT_REACHED",
]);

export function mapToCanonicalQuotaCode(
  code?: string | null,
): CanonicalQuotaErrorCode | null {
  if (!code) return null;
  if (CANONICAL_QUOTA_CODES.has(code)) {
    return code as CanonicalQuotaErrorCode;
  }
  return LEGACY_QUOTA_MAP[code] ?? null;
}

export function isQuotaErrorCode(code?: string | null): boolean {
  return mapToCanonicalQuotaCode(code) !== null;
}

function getLocalDateParts(now: Date, timeZone: string): { year: number; month: number; day: number; tz: string } {
  let effectiveTz = timeZone.trim() || "UTC";
  try {
    const parts = new Intl.DateTimeFormat("en-CA", {
      timeZone: effectiveTz,
      year: "numeric",
      month: "2-digit",
      day: "2-digit",
    }).formatToParts(now);
    const year = Number(parts.find((p) => p.type === "year")?.value ?? now.getUTCFullYear());
    const month = Number(parts.find((p) => p.type === "month")?.value ?? now.getUTCMonth() + 1);
    const day = Number(parts.find((p) => p.type === "day")?.value ?? now.getUTCDate());
    return { year, month, day, tz: effectiveTz };
  } catch {
    effectiveTz = "UTC";
    return {
      year: now.getUTCFullYear(),
      month: now.getUTCMonth() + 1,
      day: now.getUTCDate(),
      tz: effectiveTz,
    };
  }
}

function pad2(n: number): string {
  return String(n).padStart(2, "0");
}

export function computeQuotaResetLabel(
  kind: "daily" | "monthly",
  timezone: string | null | undefined,
  now: Date = new Date(),
): string {
  const { year, month, day, tz } = getLocalDateParts(now, timezone ?? "UTC");
  if (kind === "daily") {
    const nextDay = new Date(Date.UTC(year, month - 1, day + 1));
    return `${nextDay.getUTCFullYear()}-${pad2(nextDay.getUTCMonth() + 1)}-${pad2(nextDay.getUTCDate())} 00:00 (${tz})`;
  }
  const nextMonth = new Date(Date.UTC(year, month, 1));
  return `${nextMonth.getUTCFullYear()}-${pad2(nextMonth.getUTCMonth() + 1)}-01 00:00 (${tz})`;
}

export interface QuotaErrorGuidance {
  canonicalCode: CanonicalQuotaErrorCode;
  originalCode: string;
  title: string;
  limitLabel: string;
  recoveryText: string;
  actionText: string;
  billingLinkLabel: string;
  showBillingLink: boolean;
}

export function resolveQuotaErrorGuidance(
  input: {
    code?: string | null;
    retryAfterSeconds?: number;
  },
  locale: Locale,
  quotaTimezone?: string | null,
  now: Date = new Date(),
): QuotaErrorGuidance | null {
  const canonical = mapToCanonicalQuotaCode(input.code);
  if (!canonical || !input.code) return null;

  const isZh = locale === "zh-CN";
  const retrySec =
    typeof input.retryAfterSeconds === "number" && Number.isFinite(input.retryAfterSeconds) && input.retryAfterSeconds > 0
      ? Math.ceil(input.retryAfterSeconds)
      : null;

  const billingLinkLabel = isZh ? "查看用量与配额上限" : "View usage and quota limits";

  switch (canonical) {
    case "QUOTA_DAILY_CREDITS_EXCEEDED": {
      const resetAt = computeQuotaResetLabel("daily", quotaTimezone, now);
      return {
        canonicalCode: canonical,
        originalCode: input.code,
        title: isZh ? "已达到今日点数上限，本次未扣点" : "Daily credit limit reached, no credits charged",
        limitLabel: isZh ? "今日点数上限" : "Daily credit limit",
        recoveryText: isZh
          ? `恢复时间：${resetAt}`
          : `Resets at ${resetAt}`,
        actionText: isZh
          ? "您可以明日再试、调低本次规格，或联系管理员调整日配额"
          : "Try again tomorrow, reduce scope, or ask an admin to raise the daily limit",
        billingLinkLabel,
        showBillingLink: true,
      };
    }
    case "QUOTA_MONTHLY_CREDITS_EXCEEDED": {
      const resetAt = computeQuotaResetLabel("monthly", quotaTimezone, now);
      return {
        canonicalCode: canonical,
        originalCode: input.code,
        title: isZh ? "已达到本月点数上限，本次未扣点" : "Monthly credit limit reached, no credits charged",
        limitLabel: isZh ? "本月点数上限" : "Monthly credit limit",
        recoveryText: isZh
          ? `恢复时间：${resetAt}`
          : `Resets at ${resetAt}`,
        actionText: isZh
          ? "您可以下月再试，或联系管理员调整月度配额"
          : "Try again next month, or ask an admin to raise the monthly limit",
        billingLinkLabel,
        showBillingLink: true,
      };
    }
    case "QUOTA_SINGLE_RUN_CREDITS_EXCEEDED":
      return {
        canonicalCode: canonical,
        originalCode: input.code,
        title: isZh ? "已超过单次运行点数上限，本次未扣点" : "Single-run credit limit exceeded, no credits charged",
        limitLabel: isZh ? "单次运行点数上限" : "Single-run credit limit",
        recoveryText: isZh
          ? "恢复时间：调整规格或管理员提高上限后立即恢复"
          : "Recovery: available as soon as scope is reduced or the limit is raised",
        actionText: isZh
          ? "您可以缩短视频时长或减少镜头数，或在网页端联系管理员调整单次上限"
          : "Shorten duration, reduce shot count, or ask an admin to raise the single-run limit",
        billingLinkLabel,
        showBillingLink: true,
      };
    case "QUOTA_BATCH_CREDITS_EXCEEDED":
      return {
        canonicalCode: canonical,
        originalCode: input.code,
        title: isZh ? "本批预计点数超过单批次上限，本次未扣点" : "Batch credit limit exceeded, no credits charged",
        limitLabel: isZh ? "单批次点数上限" : "Batch credit limit",
        recoveryText: isZh
          ? "恢复时间：减少变体或拆分批次后立即恢复"
          : "Recovery: available once batch size is reduced",
        actionText: isZh
          ? "您可以减少变体数量、拆分为多个批次提交，或联系管理员提高单批上限"
          : "Remove variants, split into smaller batches, or ask an admin to raise the batch limit",
        billingLinkLabel,
        showBillingLink: true,
      };
    case "QUOTA_BATCH_VARIANTS_EXCEEDED":
      return {
        canonicalCode: canonical,
        originalCode: input.code,
        title: isZh ? "单批次变体数量超过上限，本次未扣点" : "Max variants per batch exceeded, no credits charged",
        limitLabel: isZh ? "单批次最大变体数" : "Max variants per batch",
        recoveryText: isZh
          ? "恢复时间：调整变体数量后立即提交"
          : "Recovery: available immediately after reducing variant count",
        actionText: isZh
          ? "请减少变化维度组合，或拆分为多个批次提交"
          : "Reduce dimension combinations or split into multiple batches",
        billingLinkLabel,
        showBillingLink: true,
      };
    case "QUOTA_CONCURRENT_SHOTS_EXCEEDED":
      return {
        canonicalCode: canonical,
        originalCode: input.code,
        title: isZh ? "当前并发生成镜头数已达上限" : "Concurrent shot limit reached",
        limitLabel: isZh ? "并发生成镜头数上限" : "Concurrent shot limit",
        recoveryText: isZh
          ? retrySec !== null
            ? `恢复时间：部分镜头完成后自动释放，约 ${retrySec} 秒后重试`
            : "恢复时间：部分镜头完成后自动释放槽位"
          : retrySec !== null
            ? `Recovery: frees automatically as shots finish (retry in about ${retrySec}s)`
            : "Recovery: frees automatically as running shots finish",
        actionText: isZh
          ? "无需重复提交，请等待当前镜头完成，系统将在槽位释放后自动续派"
          : "No need to resubmit; queued shots resume automatically once slots free up",
        billingLinkLabel,
        showBillingLink: true,
      };
    case "CONCURRENT_PROJECT_LIMIT_REACHED":
      return {
        canonicalCode: canonical,
        originalCode: input.code,
        title: isZh ? "当前同时运行的项目数已达上限" : "Concurrent project limit reached",
        limitLabel: isZh ? "并发运行项目数上限" : "Concurrent project limit",
        recoveryText: isZh
          ? retrySec !== null
            ? `恢复时间：现有项目完成后自动释放，约 ${retrySec} 秒后可重试`
            : "恢复时间：至少一个进行中项目完成或取消后自动释放"
          : retrySec !== null
            ? `Recovery: frees when an active project completes (retry in about ${retrySec}s)`
            : "Recovery: frees after an active project finishes or is cancelled",
        actionText: isZh
          ? "请等待进行中项目完成，或取消暂不需要的任务后重试"
          : "Wait for an active project to finish, or cancel unused work and retry",
        billingLinkLabel,
        showBillingLink: true,
      };
  }
}
