import { useQuery } from "@tanstack/react-query";
import { AlertCircle } from "lucide-react";

import { ApiProblem } from "../../../api/http";
import { studioApi } from "../../../api/studio";
import { NeutralBadge } from "../../../components/ui/Badge";
import { SecondaryButton } from "../../../components/ui/Button";
import { Card, CardContent, CardHeader, CardTitle } from "../../../components/ui/Card";
import { ProgressBar } from "../../../components/ui/ProgressBar";
import { SkeletonCard } from "../../../components/ui/SkeletonCard";
import { StatusBadge } from "../../../components/ui/StatusBadge";
import { SurfaceWell } from "../../../components/ui/SurfaceWell";
import { useI18n } from "../../../i18n/useI18n";
import { computeQuotaResetLabel } from "../../shared/quotaErrors";

export function QuotaLimitsCard() {
  const { locale } = useI18n();
  const isZh = locale === "zh-CN";
  const numFmt = new Intl.NumberFormat(locale);

  const quotasQuery = useQuery({
    queryKey: ["studio", "billing", "quotas"],
    queryFn: ({ signal }) => studioApi.getQuotas({ signal }),
    retry: false,
  });

  if (quotasQuery.isLoading) {
    return (
      <div role="status" aria-busy="true" aria-label={isZh ? "正在加载配额" : "Loading quotas"}>
        <SkeletonCard variant="list" />
      </div>
    );
  }

  if (quotasQuery.isError || !quotasQuery.data) {
    const isForbidden =
      quotasQuery.error instanceof ApiProblem && quotasQuery.error.problem.status === 403;
    return (
      <Card data-testid="billing-quotas-card">
        <CardHeader>
          <CardTitle>{isZh ? "并发与额度上限" : "Concurrency & Quota Limits"}</CardTitle>
        </CardHeader>
        <CardContent>
          <div
            role="alert"
            className="flex flex-wrap items-center justify-between gap-sm rounded-lg border border-risk-line bg-risk-soft px-md py-sm text-body-sm text-risk"
          >
            <span className="inline-flex items-center gap-sm">
              <AlertCircle className="h-4 w-4 shrink-0" aria-hidden="true" />
              <span>
                {isForbidden
                  ? isZh
                    ? "当前角色无权查看配额信息"
                    : "Your role cannot view quota limits"
                  : isZh
                    ? "暂时无法获取配额信息，请重试"
                    : "Unable to load quota limits right now. Please retry"}
              </span>
            </span>
            {!isForbidden ? (
              <SecondaryButton size="sm" onClick={() => void quotasQuery.refetch()}>
                {isZh ? "重试" : "Retry"}
              </SecondaryButton>
            ) : null}
          </div>
        </CardContent>
      </Card>
    );
  }

  const q = quotasQuery.data;
  const dailyReached = q.daily_credit_limit === 0 || q.daily_credits_used >= q.daily_credit_limit;
  const monthlyReached =
    q.monthly_credit_limit === 0 || q.monthly_credits_used >= q.monthly_credit_limit;
  const projectsReached = q.active_concurrent_projects >= q.max_concurrent_projects;
  const shotsReached = q.active_concurrent_shots >= q.max_concurrent_shots;

  const dailyReset = computeQuotaResetLabel("daily", q.quota_timezone);
  const monthlyReset = computeQuotaResetLabel("monthly", q.quota_timezone);
  const policyLabel =
    q.policy_source === "tenant_override"
      ? isZh
        ? "团队定制配额"
        : "Workspace override"
      : isZh
        ? "默认配额"
        : "Default policy";

  return (
    <Card data-testid="billing-quotas-card">
      <CardHeader>
        <div className="flex flex-wrap items-center gap-sm">
          <CardTitle>{isZh ? "并发与额度上限" : "Concurrency & Quota Limits"}</CardTitle>
          <NeutralBadge>{policyLabel}</NeutralBadge>
        </div>
        <span className="text-caption text-on-surface-muted">{q.quota_timezone}</span>
      </CardHeader>
      <CardContent className="flex flex-col gap-md">
        <div className="grid grid-cols-1 gap-md md:grid-cols-2">
          <SurfaceWell className="flex flex-col gap-xs">
            <div className="flex items-center justify-between gap-sm">
              <strong className="text-label font-semibold text-on-surface">
                {isZh ? "今日点数" : "Daily credits"}
              </strong>
              <div className="flex items-center gap-xs">
                <span className="text-body-sm text-on-surface">
                  {`${numFmt.format(q.daily_credits_used)} / ${numFmt.format(q.daily_credit_limit)}`}
                </span>
                {dailyReached ? (
                  <StatusBadge variant="risk">{isZh ? "已达上限" : "Limit reached"}</StatusBadge>
                ) : null}
              </div>
            </div>
            <ProgressBar
              value={q.daily_credits_used}
              max={q.daily_credit_limit > 0 ? q.daily_credit_limit : 1}
              variant={dailyReached ? "risk" : "default"}
              label={isZh ? "今日点数用量" : "Daily credit usage"}
            />
            <span className="text-caption text-on-surface-muted">
              {isZh ? `重置时间：${dailyReset}` : `Resets at ${dailyReset}`}
            </span>
          </SurfaceWell>

          <SurfaceWell className="flex flex-col gap-xs">
            <div className="flex items-center justify-between gap-sm">
              <strong className="text-label font-semibold text-on-surface">
                {isZh ? "本月点数" : "Monthly credits"}
              </strong>
              <div className="flex items-center gap-xs">
                <span className="text-body-sm text-on-surface">
                  {`${numFmt.format(q.monthly_credits_used)} / ${numFmt.format(q.monthly_credit_limit)}`}
                </span>
                {monthlyReached ? (
                  <StatusBadge variant="risk">{isZh ? "已达上限" : "Limit reached"}</StatusBadge>
                ) : null}
              </div>
            </div>
            <ProgressBar
              value={q.monthly_credits_used}
              max={q.monthly_credit_limit > 0 ? q.monthly_credit_limit : 1}
              variant={monthlyReached ? "risk" : "default"}
              label={isZh ? "本月点数用量" : "Monthly credit usage"}
            />
            <span className="text-caption text-on-surface-muted">
              {isZh ? `重置时间：${monthlyReset}` : `Resets at ${monthlyReset}`}
            </span>
          </SurfaceWell>

          <SurfaceWell className="flex flex-col gap-xs">
            <div className="flex items-center justify-between gap-sm">
              <strong className="text-label font-semibold text-on-surface">
                {isZh ? "并发项目" : "Concurrent projects"}
              </strong>
              <div className="flex items-center gap-xs">
                <span className="text-body-sm text-on-surface">
                  {`${numFmt.format(q.active_concurrent_projects)} / ${numFmt.format(q.max_concurrent_projects)}`}
                </span>
                {projectsReached ? (
                  <StatusBadge variant="risk">{isZh ? "已达上限" : "Limit reached"}</StatusBadge>
                ) : null}
              </div>
            </div>
            <ProgressBar
              value={q.active_concurrent_projects}
              max={q.max_concurrent_projects}
              variant={projectsReached ? "risk" : "default"}
              label={isZh ? "并发项目数" : "Active concurrent projects"}
            />
          </SurfaceWell>

          <SurfaceWell className="flex flex-col gap-xs">
            <div className="flex items-center justify-between gap-sm">
              <strong className="text-label font-semibold text-on-surface">
                {isZh ? "并发镜头" : "Concurrent shots"}
              </strong>
              <div className="flex items-center gap-xs">
                <span className="text-body-sm text-on-surface">
                  {`${numFmt.format(q.active_concurrent_shots)} / ${numFmt.format(q.max_concurrent_shots)}`}
                </span>
                {shotsReached ? (
                  <StatusBadge variant="risk">{isZh ? "已达上限" : "Limit reached"}</StatusBadge>
                ) : null}
              </div>
            </div>
            <ProgressBar
              value={q.active_concurrent_shots}
              max={q.max_concurrent_shots}
              variant={shotsReached ? "risk" : "default"}
              label={isZh ? "并发镜头数" : "Active concurrent shots"}
            />
          </SurfaceWell>
        </div>

        <div className="grid grid-cols-1 gap-md md:grid-cols-3">
          <SurfaceWell>
            <span className="text-caption text-on-surface-muted">
              {isZh ? "单次上限" : "Single-run limit"}
            </span>
            <span className="text-kpi-md text-on-surface">
              {numFmt.format(q.single_run_credit_limit)}
            </span>
          </SurfaceWell>
          <SurfaceWell>
            <span className="text-caption text-on-surface-muted">
              {isZh ? "单批次上限" : "Batch credit limit"}
            </span>
            <span className="text-kpi-md text-on-surface">
              {numFmt.format(q.batch_credit_limit)}
            </span>
          </SurfaceWell>
          <SurfaceWell>
            <span className="text-caption text-on-surface-muted">
              {isZh ? "单批最大变体" : "Max batch variants"}
            </span>
            <span className="text-kpi-md text-on-surface">
              {numFmt.format(q.max_variants_per_batch)}
            </span>
          </SurfaceWell>
        </div>
      </CardContent>
    </Card>
  );
}
