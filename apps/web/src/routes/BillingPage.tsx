import { useQuery } from "@tanstack/react-query";
import { useState } from "react";

import { ApiProblem, api } from "../api/client";

function currentMonth(): string {
  return new Date().toISOString().slice(0, 7);
}

function problemMessage(error: unknown): string | null {
  if (error instanceof ApiProblem) return error.problem.detail;
  if (error instanceof Error) return error.message;
  return null;
}

function valueOrDash(value: string | null | undefined): string {
  return value && value !== "-" ? value : "—";
}

function formatCnyAmount(value: string | null | undefined, currency: string): string {
  const amount = Number(value);
  if (value == null || value === "-" || !Number.isFinite(amount)) return "—";
  try {
    return new Intl.NumberFormat("zh-CN", { style: "currency", currency }).format(amount);
  } catch {
    return `${value} ${currency}`;
  }
}

export function BillingPage() {
  const [month, setMonth] = useState(currentMonth);
  const [submittedMonth, setSubmittedMonth] = useState("");
  const billing = useQuery({
    queryKey: ["billing-summary", submittedMonth],
    queryFn: () => api.getBillingSummary(submittedMonth),
    enabled: Boolean(submittedMonth),
    retry: false,
  });
  const permissionRequired =
    billing.error instanceof ApiProblem &&
    billing.error.problem.code === "BILLING_PERMISSION_REQUIRED";

  return (
    <section className="page page-wide billing-page">
      <div className="page-heading">
        <div>
          <h1>账单对账</h1>
          <p>
            查询腾讯云月度产品账单，与项目 Provider 用量回执分开对账。账单是产品/月维度，
            不是项目级归因。
          </p>
        </div>
      </div>

      <form
        className="editor-form billing-form"
        onSubmit={(event) => {
          event.preventDefault();
          if (submittedMonth === month) {
            void billing.refetch();
          } else {
            setSubmittedMonth(month);
          }
        }}
      >
        <label>
          账单月份
          <input
            type="month"
            value={month}
            onChange={(event) => setMonth(event.target.value)}
            required
          />
        </label>
        <div className="form-actions">
          <button
            className="button button-primary"
            type="submit"
            disabled={!month || billing.isFetching}
          >
            {billing.isFetching ? "查询中…" : "查询账单"}
          </button>
        </div>
      </form>

      {permissionRequired && (
        <div className="state-card state-error billing-permission">
          <strong>需要腾讯云财务只读权限</strong>
          <p>
            当前 key 缺少 <code>finance:DescribeBillSummaryByProduct</code>。
            请给 Tencent VOD AIGC 使用的子账号授予{" "}
            <code>QcloudFinanceReadOnlyAccess</code>，或添加同名自定义策略。
          </p>
          <a
            className="button button-secondary"
            href="https://console.cloud.tencent.com/cam/policy"
            target="_blank"
            rel="noreferrer"
          >
            打开 CAM 策略控制台
          </a>
        </div>
      )}

      {billing.isError && !permissionRequired && (
        <div className="state-card state-error">
          账单读取失败：{problemMessage(billing.error)}
        </div>
      )}

      {billing.data && (
        <>
          <div className="billing-summary">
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
                  billing.data.currency,
                )}
              </strong>
            </div>
            <div>
              <span>现金支出</span>
              <strong>
                {formatCnyAmount(
                  billing.data.total?.cash_pay_amount,
                  billing.data.currency,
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

          <p className="provider-hint">{billing.data.attention}</p>

          {billing.data.products.length === 0 ? (
            <div className="state-card">
              该月没有产品账单数据，或腾讯云账单数据尚未就绪。
            </div>
          ) : (
            <div className="billing-table-wrap">
              <table className="billing-table">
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
                      <td>{valueOrDash(product.real_total_cost)}</td>
                      <td>{valueOrDash(product.cash_pay_amount)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </>
      )}
    </section>
  );
}
