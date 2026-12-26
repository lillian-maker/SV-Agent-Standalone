import { useQuery } from "@tanstack/react-query";
import { useState } from "react";
import { Link } from "react-router-dom";

import {
  ApiProblem,
  api,
  type ProjectUsageAttribution,
} from "../api/client";
import { ErrorStateCard } from "../components/ErrorStateCard";
import {
  formatTimeZh,
} from "../features/sv-agent/labels";

const SCENE_LABELS: Record<string, string> = {
  product_direct: "S1 · 商品直拍",
  brand_campaign: "S2 · 品牌宣传片",
  influencer_remix: "S3 · 网红二创",
  live_shoot_to_video: "S4 · 实拍素材生成",
  brand_vlog: "S5 · 品牌VLOG",
  fast_mode: "FAST · 快速模式",
};

const ENTRY_TYPE_LABELS: Record<string, string> = {
  reserve: "预留",
  settle: "实扣",
  release: "释放",
};

const OPERATION_LABELS: Record<string, string> = {
  text: "文本",
  image: "图像",
  video: "视频",
  tts: "配音",
};

function currentUtcMonth(): string {
  return new Date().toISOString().slice(0, 7);
}

function previousUtcMonth(current: string): string {
  const [yearStr, monthStr] = current.split("-");
  const year = Number(yearStr);
  const month = Number(monthStr);
  if (!Number.isFinite(year) || !Number.isFinite(month)) return current;
  if (month === 1) return `${String(year - 1).padStart(4, "0")}-12`;
  return `${String(year).padStart(4, "0")}-${String(month - 1).padStart(2, "0")}`;
}

function problemMessage(error: unknown): string | null {
  if (error instanceof ApiProblem) return error.problem.detail;
  if (error instanceof Error) return error.message;
  return null;
}

function formatCnyAmount(
  value: string | null | undefined,
  currency: string = "CNY",
): string {
  const amount = Number(value);
  if (value == null || value === "-" || value === "" || !Number.isFinite(amount)) {
    return "—";
  }
  try {
    return new Intl.NumberFormat("zh-CN", { style: "currency", currency }).format(amount);
  } catch {
    return `${value} ${currency}`;
  }
}

function ProjectLedgerDrawer({
  projectId,
  currency,
}: {
  projectId: string;
  currency: string;
}) {
  const ledger = useQuery({
    queryKey: ["video-project-ledger", projectId],
    queryFn: ({ signal }) => api.getVideoProjectLedger(projectId, { signal }),
    retry: false,
  });

  if (ledger.isPending) {
    return <div className="state-card">正在读取项目账本明细…</div>;
  }
  if (ledger.isError) {
    return (
      <ErrorStateCard
        title="账本明细读取失败"
        message={problemMessage(ledger.error) ?? "请稍后重试。"}
        code={ledger.error instanceof ApiProblem ? ledger.error.problem.code : undefined}
        onRetry={() => void ledger.refetch()}
      />
    );
  }
  if (!ledger.data || ledger.data.entries.length === 0) {
    return (
      <div className="state-card">
        该项目暂无账本分录（历史未计价项目不编造金额）。
      </div>
    );
  }

  return (
    <div className="billing-table-wrap billing-ledger-wrap" data-testid={`ledger-detail-${projectId}`}>
      <table className="billing-table">
        <thead>
          <tr>
            <th>序号</th>
            <th>类型</th>
            <th>操作</th>
            <th>步骤</th>
            <th>模型</th>
            <th>点数</th>
            <th>金额</th>
            <th>价卡版本</th>
            <th>标记</th>
            <th>时间</th>
          </tr>
        </thead>
        <tbody>
          {ledger.data.entries.map((entry) => (
            <tr key={entry.id}>
              <td>{entry.sequence}</td>
              <td>{ENTRY_TYPE_LABELS[entry.entry_type] ?? entry.entry_type}</td>
              <td>{OPERATION_LABELS[entry.operation] ?? entry.operation}</td>
              <td>{entry.step_key ?? "—"}</td>
              <td>
                <code>{entry.model}</code>
              </td>
              <td>{entry.credits}</td>
              <td>{formatCnyAmount(entry.estimated_cost_cny, currency)}</td>
              <td>
                <code>{entry.price_card_version}</code>
              </td>
              <td>
                {entry.cost_cap_breach_post_hoc && (
                  <span className="billing-badge billing-badge-warn">成本熔断超标</span>
                )}
                {entry.usage_estimated && (
                  <span className="billing-badge">估算用量</span>
                )}
                {!entry.cost_cap_breach_post_hoc && !entry.usage_estimated && "—"}
              </td>
              <td>{formatTimeZh(entry.created_at)}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

function ProjectUsageRow({
  item,
  currency,
  expanded,
  onToggle,
}: {
  item: ProjectUsageAttribution;
  currency: string;
  expanded: boolean;
  onToggle: () => void;
}) {
  return (
    <>
      <tr data-testid={`project-usage-row-${item.project_id}`}>
        <td>
          <Link to={`/video-projects/${item.project_id}`}>{item.project_title}</Link>
        </td>
        <td>{SCENE_LABELS[item.scene_key] ?? item.scene_key}</td>
        <td>{item.credits_settled}</td>
        <td>{item.credits_reserved_active}</td>
        <td>{item.credits_released}</td>
        <td>
          {item.is_legacy_unpriced
            ? "—"
            : formatCnyAmount(item.estimated_cost_cny, currency)}
        </td>
        <td>
          {item.is_legacy_unpriced ? (
            <span className="billing-badge">历史未计价</span>
          ) : (
            <span className="billing-badge billing-badge-synthetic">
              {item.pricing_mode === "synthetic" ? "合成价卡" : "正式价卡"}
            </span>
          )}
          {item.price_card_versions.length > 0 && (
            <span className="billing-versions">
              {" "}
              {item.price_card_versions.map((ver) => (
                <code key={ver}>{ver}</code>
              ))}
            </span>
          )}
        </td>
        <td>
          <button
            type="button"
            className="button button-secondary billing-expand-btn"
            onClick={onToggle}
            aria-expanded={expanded}
          >
            {expanded ? "收起明细" : "查看明细"}
          </button>
        </td>
      </tr>
      {expanded && (
        <tr className="billing-ledger-row">
          <td colSpan={8}>
            <ProjectLedgerDrawer projectId={item.project_id} currency={currency} />
          </td>
        </tr>
      )}
    </>
  );
}

export function BillingPage() {
  const [initialUtc] = useState(currentUtcMonth);
  const [monthInput, setMonthInput] = useState<string | null>(null);
  const [periodMode, setPeriodMode] = useState<"auto" | "month" | "all">("auto");
  const [selectedMonth, setSelectedMonth] = useState(initialUtc);
  const [expandedProjectId, setExpandedProjectId] = useState<string | null>(null);

  const requestedMonth: string | null =
    periodMode === "all" ? null : periodMode === "month" ? selectedMonth : initialUtc;

  // Caliber 1: Tenant project-level points ledger & cost attribution (M3-1).
  const projectsUsage = useQuery({
    queryKey: ["billing-projects-usage", requestedMonth ?? "all"],
    queryFn: ({ signal }) =>
      api.getBillingProjectsUsage(requestedMonth, { signal }),
    retry: false,
  });

  const serverCurrentMonth = projectsUsage.data?.current_month || initialUtc;
  const serverPreviousMonth =
    projectsUsage.data?.previous_month || previousUtcMonth(serverCurrentMonth);
  const submittedMonth: string | null =
    periodMode === "all"
      ? null
      : periodMode === "month"
        ? selectedMonth
        : serverCurrentMonth;
  const month = monthInput ?? submittedMonth ?? serverCurrentMonth;

  // Caliber 2: Tencent Cloud monthly product summary (separate from project attribution).
  const billing = useQuery({
    queryKey: ["billing-summary", submittedMonth],
    queryFn: ({ signal }) =>
      api.getBillingSummary(submittedMonth ?? "", { signal }),
    enabled: Boolean(submittedMonth),
    retry: false,
  });

  const periodTimezone = projectsUsage.data?.period_timezone ?? "UTC";
  const usageCurrency = projectsUsage.data?.currency ?? "CNY";
  const billCurrency = billing.data?.currency ?? "CNY";

  const permissionRequired =
    billing.error instanceof ApiProblem &&
    billing.error.problem.code === "BILLING_PERMISSION_REQUIRED";
  const billingCredentialMissing =
    billing.error instanceof ApiProblem &&
    billing.error.problem.code === "TENCENT_BILLING_CREDENTIAL_MISSING";

  const selectPeriod = (nextMonth: string | null) => {
    setExpandedProjectId(null);
    if (nextMonth === null) {
      setPeriodMode("all");
      if (periodMode === "all") void projectsUsage.refetch();
      return;
    }
    setMonthInput(null);
    setSelectedMonth(nextMonth);
    setPeriodMode("month");
    if (nextMonth === requestedMonth && periodMode !== "all") {
      void projectsUsage.refetch();
      void billing.refetch();
    }
  };

  return (
    <section className="page page-wide billing-page">
      <div className="page-heading">
        <div>
          <h1>账单对账</h1>
          <p>
            本页分开呈现两个独立口径：上方为平台项目级点数账本归因，下方为腾讯云账户月度产品账单，请勿混同。
          </p>
        </div>
      </div>

      <form
        className="editor-form billing-form"
        onSubmit={(event) => {
          event.preventDefault();
          selectPeriod(month);
        }}
      >
        <label>
          账单月份（{periodTimezone} 账期口径）
          <input
            type="month"
            value={month}
            onChange={(event) => setMonthInput(event.target.value)}
            required
          />
        </label>
        <div className="form-actions billing-form-actions">
          <button
            className="button button-primary"
            type="submit"
            disabled={!month || projectsUsage.isFetching || billing.isFetching}
          >
            {projectsUsage.isFetching || billing.isFetching ? "查询中…" : "查询账单"}
          </button>
          <button
            className="button button-secondary"
            type="button"
            onClick={() => selectPeriod(serverCurrentMonth)}
          >
            本月（{serverCurrentMonth}）
          </button>
          <button
            className="button button-secondary"
            type="button"
            onClick={() => selectPeriod(serverPreviousMonth)}
          >
            上月（最近完整账期）
          </button>
          <button
            className="button button-secondary"
            type="button"
            onClick={() => selectPeriod(null)}
          >
            全部月份（项目级）
          </button>
        </div>
      </form>

      {/* --- Caliber 1: Platform Project-Level Points Ledger --- */}
      <section className="billing-section" aria-label="项目级用量与成本（平台点数账本）">
        <div className="section-heading">
          <div>
            <h2>口径一：项目级用量与成本（平台点数账本）</h2>
            <p className="provider-hint">
              按 {periodTimezone} 自然月聚合当前租户的点数预留、实扣、释放与价卡估算成本。
              {submittedMonth ? ` 当前展示账期：${submittedMonth}。` : " 当前展示：全部历史项目。"}
            </p>
          </div>
        </div>

        {projectsUsage.data && !projectsUsage.data.live_charge_enabled && (
          <div className="wizard-notice" role="status" data-testid="billing-synthetic-notice">
            当前为<strong>合成价卡计量模式</strong>，未启用真实扣费（历史启用账本前的项目显示“历史未计价”，不编造金额）。
          </div>
        )}

        {projectsUsage.isPending && <div className="state-card">正在读取项目级用量…</div>}
        {projectsUsage.isError && (
          <ErrorStateCard
            title="项目级用量读取失败"
            message={problemMessage(projectsUsage.error) ?? "请稍后重试。"}
            code={
              projectsUsage.error instanceof ApiProblem
                ? projectsUsage.error.problem.code
                : undefined
            }
            onRetry={() => void projectsUsage.refetch()}
          />
        )}

        {projectsUsage.data && (
          <>
            <div className="billing-summary" data-testid="project-usage-summary">
              <div>
                <span>已结算点数</span>
                <strong>{projectsUsage.data.total_credits_settled}</strong>
              </div>
              <div>
                <span>预留中点数</span>
                <strong>{projectsUsage.data.total_credits_reserved_active}</strong>
              </div>
              <div>
                <span>已释放点数</span>
                <strong>{projectsUsage.data.total_credits_released}</strong>
              </div>
              <div>
                <span>项目估算总成本</span>
                <strong>
                  {formatCnyAmount(
                    projectsUsage.data.total_estimated_cost_cny,
                    usageCurrency,
                  )}
                </strong>
              </div>
            </div>

            {projectsUsage.data.projects.length === 0 ? (
              <div className="state-card" data-testid="project-usage-empty">
                <p>
                  {submittedMonth
                    ? `${submittedMonth}（${periodTimezone}）暂无项目级用量记录。`
                    : "当前租户暂无项目级用量记录。"}
                </p>
                <p>
                  完成配置后新建并运行首个视频项目，点数与成本明细会自动记录在此处。
                </p>
                <div className="form-actions">
                  <Link className="button button-primary" to="/video-projects">
                    去新建第一个项目
                  </Link>
                  <button
                    className="button button-secondary"
                    type="button"
                    onClick={() => selectPeriod(null)}
                  >
                    查看全部月份
                  </button>
                </div>
              </div>
            ) : (
              <div className="billing-table-wrap">
                <table className="billing-table" data-testid="project-usage-table">
                  <thead>
                    <tr>
                      <th>项目</th>
                      <th>场景</th>
                      <th>已结算点数</th>
                      <th>预留中点数</th>
                      <th>已释放点数</th>
                      <th>估算成本</th>
                      <th>口径与价卡版本</th>
                      <th>明细</th>
                    </tr>
                  </thead>
                  <tbody>
                    {projectsUsage.data.projects.map((item) => (
                      <ProjectUsageRow
                        key={item.project_id}
                        item={item}
                        currency={usageCurrency}
                        expanded={expandedProjectId === item.project_id}
                        onToggle={() =>
                          setExpandedProjectId((prev) =>
                            prev === item.project_id ? null : item.project_id,
                          )
                        }
                      />
                    ))}
                  </tbody>
                </table>
              </div>
            )}
          </>
        )}
      </section>

      {/* --- Caliber 2: Tencent Cloud Monthly Product Billing --- */}
      <section className="billing-section" aria-label="腾讯云月度产品账单（云商财务口径）">
        <div className="section-heading">
          <div>
            <h2>口径二：腾讯云月度产品账单（云商财务口径）</h2>
            <p className="provider-hint">
              查询腾讯云账户产品级月度合计，不含其他模型供应商，不可直接等同于上方项目级合成成本归因。
            </p>
          </div>
        </div>

        {!submittedMonth && (
          <div className="state-card">
            当前为“全部月份（项目级）”视图。如需查询腾讯云产品级月账单，请选择具体月份或点击“本月 / 上月”。
          </div>
        )}

        {submittedMonth && billing.isPending && (
          <div className="state-card">正在查询 {submittedMonth} 腾讯云产品账单…</div>
        )}

        {submittedMonth && permissionRequired && (
          <div className="state-card state-error billing-permission">
            <strong>需要财务只读权限</strong>
            <p>
              当前账单连接凭据缺少财务只读权限，请联系管理员核对只读账单授权后重试。上方项目级用量不受影响。
            </p>
          </div>
        )}

        {submittedMonth && billingCredentialMissing && (
          <div className="state-card" role="status" data-testid="billing-credential-missing">
            <strong>尚未配置腾讯云账单凭据</strong>
            <p>
              如需查看腾讯云产品级月度账单，请先在设置页配置腾讯云 VOD AIGC 凭据。上方项目级点数成本仍可正常查看。
            </p>
            <Link className="button button-secondary" to="/settings/providers">
              前往配置
            </Link>
          </div>
        )}

        {submittedMonth && billing.isError && !permissionRequired && !billingCredentialMissing && (
          <ErrorStateCard
            title="账单读取失败"
            message={problemMessage(billing.error) ?? "请稍后重试查询账单。"}
            code={billing.error instanceof ApiProblem ? billing.error.problem.code : undefined}
            onRetry={() => void billing.refetch()}
          />
        )}

        {submittedMonth && billing.data && (
          <>
            <div className="billing-summary" data-testid="tencent-billing-summary">
              <div>
                <span>月份</span>
                <strong>{billing.data.month}</strong>
              </div>
              <div>
                <span>数据状态</span>
                <strong>
                  {billing.data.ready === 1 ? "已就绪" : "准备中"}
                </strong>
              </div>
              <div>
                <span>折后总费用</span>
                <strong>
                  {formatCnyAmount(
                    billing.data.total?.real_total_cost,
                    billCurrency,
                  )}
                </strong>
              </div>
              <div>
                <span>现金支出</span>
                <strong>
                  {formatCnyAmount(
                    billing.data.total?.cash_pay_amount,
                    billCurrency,
                  )}
                </strong>
              </div>
            </div>

            <p className="provider-hint">月度账单为产品级合计，估算不可用，对账暂缓；不提供项目级金额归因。</p>

            {billing.data.ready !== 1 && (
              <div className="state-card" role="status">
                账单仍在初始化，稍后请重新查询。
              </div>
            )}

            {billing.data.products.length === 0 ? (
              <div className="state-card">
                该月没有产品账单数据，或腾讯云账单数据尚未就绪。
              </div>
            ) : (
              <div className="billing-table-wrap">
                <table className="billing-table" data-testid="tencent-billing-table">
                  <thead>
                    <tr>
                      <th>产品</th>
                      <th>产品编码</th>
                      <th>折后总费用</th>
                      <th>现金支出</th>
                    </tr>
                  </thead>
                  <tbody>
                    {billing.data.products.map((product) => (
                      <tr key={`${product.business_code}:${product.bill_month}`}>
                        <td>{product.business_code_name}</td>
                        <td>
                          <code>{product.business_code}</code>
                        </td>
                        <td>{formatCnyAmount(product.real_total_cost, billCurrency)}</td>
                        <td>{formatCnyAmount(product.cash_pay_amount, billCurrency)}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
          </>
        )}
      </section>
    </section>
  );
}
