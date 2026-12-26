import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { http, HttpResponse } from "msw";
import { describe, expect, it } from "vitest";

import { TestApp } from "../../test/TestApp";
import { server } from "../../test/server";

describe("billing reconciliation", () => {
  it("renders monthly product totals", async () => {
    server.use(
      http.get("/api/desktop/v1/billing/summary", () =>
        HttpResponse.json({
          month: "2026-11",
          ready: 1,
          currency: "CNY",
          total: {
            real_total_cost: "12.34",
            cash_pay_amount: "10.00",
            incentive_pay_amount: "2.34",
            voucher_pay_amount: "0.00",
            transfer_pay_amount: "0.00",
            total_cost: "15.00",
          },
          products: [
            {
              business_code: "vod",
              business_code_name: "云点播",
              real_total_cost: "8.00",
              cash_pay_amount: "8.00",
              incentive_pay_amount: "0.00",
              voucher_pay_amount: "0.00",
              transfer_pay_amount: "0.00",
              bill_month: "2026-11",
              total_cost: "10.00",
            },
            {
              business_code: "mps",
              business_code_name: "媒体处理",
              real_total_cost: "4.34",
              cash_pay_amount: "2.00",
              incentive_pay_amount: "2.34",
              voucher_pay_amount: "0.00",
              transfer_pay_amount: "0.00",
              bill_month: "2026-11",
              total_cost: "5.00",
            },
          ],
          source: "tencent_billing",
          attention: "Monthly product totals.",
        }),
      ),
    );

    const user = userEvent.setup();
    render(<TestApp initialEntries={["/billing"]} />);

    expect(
      await screen.findByRole("heading", { name: "账单对账" }),
    ).toBeVisible();
    await user.click(screen.getByRole("button", { name: "查询账单" }));

    expect(await screen.findByText("云点播")).toBeVisible();
    expect(screen.getByText("媒体处理")).toBeVisible();
    expect(screen.getByText(/12\.34/)).toBeVisible();
    expect(screen.getByText("已就绪")).toBeVisible();
    expect(
      screen.getByText("月度账单为产品级合计，估算不可用，对账暂缓；不提供项目级金额归因。"),
    ).toBeVisible();
  });

  it("formats amounts, notes reconciliation is paused, and guides the ready=0 state", async () => {
    server.use(
      http.get("/api/desktop/v1/billing/summary", () =>
        HttpResponse.json({
          month: "2026-11",
          ready: 0,
          currency: "CNY",
          total: null,
          products: [],
          source: "tencent_billing",
          attention: "Monthly product totals.",
        }),
      ),
    );

    const user = userEvent.setup();
    render(<TestApp initialEntries={["/billing"]} />);

    await user.click(await screen.findByRole("button", { name: "查询账单" }));

    expect(screen.getByText("准备中")).toBeVisible();
    expect(screen.getByText("账单仍在初始化，稍后请重新查询。")).toBeVisible();
    expect(
      screen.getByText("月度账单为产品级合计，估算不可用，对账暂缓；不提供项目级金额归因。"),
    ).toBeVisible();
    expect(screen.getAllByText("—")).toHaveLength(2);
    expect(screen.queryByText(/CNY/)).not.toBeInTheDocument();
  });

  it("shows the required CAM permission when billing is forbidden", async () => {
    server.use(
      http.get("/api/desktop/v1/billing/summary", () =>
        HttpResponse.json(
          {
            type: "/problems/billing_permission_required",
            title: "Billing permission required",
            status: 403,
            detail:
              "The configured billing credential lacks read-only billing permission.",
            code: "BILLING_PERMISSION_REQUIRED",
            request_id: "request-1",
          },
          { status: 403 },
        ),
      ),
    );

    const user = userEvent.setup();
    render(<TestApp initialEntries={["/billing"]} />);

    await user.click(screen.getByRole("button", { name: "查询账单" }));

    expect(
      await screen.findByText("需要财务只读权限"),
    ).toBeVisible();
    expect(screen.queryByText(/QcloudFinanceReadOnlyAccess/)).toBeNull();
    expect(screen.queryByText(/DescribeBillSummaryByProduct/)).toBeNull();
    expect(screen.queryByText(/cam\/policy/)).toBeNull();
  });
});
