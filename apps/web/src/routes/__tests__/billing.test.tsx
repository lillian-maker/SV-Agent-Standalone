import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { http, HttpResponse } from "msw";
import { describe, expect, it } from "vitest";

import { TestApp } from "../../test/TestApp";
import { server } from "../../test/server";

function usageFixture(overrides: Record<string, unknown> = {}) {
  return {
    month: "2026-12",
    current_month: "2026-12",
    previous_month: "2026-11",
    period_timezone: "UTC",
    currency: "CNY",
    live_charge_enabled: false,
    total_credits_reserved_active: 10,
    total_credits_settled: 60,
    total_credits_released: 5,
    total_estimated_cost_cny: "1234.560000",
    projects: [
      {
        project_id: "proj-priced",
        project_title: "已计价合成项目",
        scene_key: "fast_mode",
        credits_reserved_active: 10,
        credits_settled: 60,
        credits_released: 5,
        estimated_cost_cny: "1234.560000",
        price_card_versions: ["synthetic-2026-12-v1"],
        pricing_mode: "synthetic",
        is_legacy_unpriced: false,
        entry_count: 2,
        last_entry_at: "2026-12-20T08:00:00Z",
      },
      {
        project_id: "proj-legacy",
        project_title: "历史未计价项目",
        scene_key: "product_direct",
        credits_reserved_active: 0,
        credits_settled: 0,
        credits_released: 0,
        estimated_cost_cny: null,
        price_card_versions: [],
        pricing_mode: "legacy_unpriced",
        is_legacy_unpriced: true,
        entry_count: 0,
        last_entry_at: null,
      },
    ],
    ...overrides,
  };
}

describe("billing reconciliation", () => {
  it("auto-queries current UTC month on first paint and unifies CNY formatting across both calibers", async () => {
    const requestedMonths: Array<string | null> = [];
    server.use(
      http.get("/api/desktop/v1/billing/projects-usage", ({ request }) => {
        requestedMonths.push(new URL(request.url).searchParams.get("month"));
        return HttpResponse.json(usageFixture());
      }),
      http.get("/api/desktop/v1/billing/summary", () =>
        HttpResponse.json({
          month: "2026-12",
          ready: 1,
          currency: "CNY",
          total: {
            real_total_cost: "1234.50",
            cash_pay_amount: "1000.00",
            incentive_pay_amount: "234.50",
            voucher_pay_amount: "0.00",
            transfer_pay_amount: "0.00",
            total_cost: "1500.00",
          },
          products: [
            {
              business_code: "vod",
              business_code_name: "云点播",
              real_total_cost: "1200.00",
              cash_pay_amount: "900.00",
              incentive_pay_amount: "0.00",
              voucher_pay_amount: "0.00",
              transfer_pay_amount: "0.00",
              bill_month: "2026-12",
              total_cost: "1200.00",
            },
          ],
          source: "tencent_billing",
          attention: "Monthly product totals.",
        }),
      ),
      http.get("/api/desktop/v1/video-projects/proj-priced/ledger", () =>
        HttpResponse.json({
          project_id: "proj-priced",
          entry_count: 1,
          credits_reserved_active: 0,
          credits_settled: 60,
          credits_released: 0,
          estimated_cost_cny: "1234.560000",
          price_card_versions: ["synthetic-2026-12-v1"],
          pricing_mode: "synthetic",
          is_legacy_unpriced: false,
          live_charge_enabled: false,
          entries: [
            {
              id: "entry-1",
              sequence: 1,
              reservation_id: "res-1",
              entry_type: "settle",
              scope_type: "video_project",
              step_key: "seedance_clips",
              operation: "video",
              provider: "tokenhub",
              model: "pixverse-video-c1",
              price_card_version: "synthetic-2026-12-v1",
              pricing_mode: "synthetic",
              live_charge_applied: false,
              credits: 60,
              estimated_cost_cny: "1234.560000",
              cost_per_credit_cny: "0.020000",
              units: { seconds: 5 },
              outcome: "succeeded",
              reason_code: null,
              reporting_mode: "local_only",
              cost_cap_breach_post_hoc: true,
              usage_estimated: true,
              created_at: "2026-12-20T08:00:00Z",
            },
          ],
        }),
      ),
    );

    const user = userEvent.setup();
    render(<TestApp initialEntries={["/billing"]} />);

    expect(await screen.findByTestId("billing-synthetic-notice")).toBeVisible();
    expect(requestedMonths[0]).toMatch(/^\d{4}-\d{2}$/);

    // Unified CNY formatting on summary cards AND product table AND project table
    expect(screen.getByTestId("project-usage-summary")).toHaveTextContent("¥1,234.56");
    expect(screen.getByTestId("tencent-billing-summary")).toHaveTextContent("¥1,234.50");
    expect(screen.getByTestId("tencent-billing-table")).toHaveTextContent("¥1,200.00");
    expect(screen.getByTestId("tencent-billing-table")).toHaveTextContent("¥900.00");

    // Legacy unpriced project renders "历史未计价" and "—" instead of ¥0.00
    const legacyRow = screen.getByTestId("project-usage-row-proj-legacy");
    expect(legacyRow).toHaveTextContent("历史未计价");
    expect(legacyRow).not.toHaveTextContent("¥0.00");

    // Expand project ledger drawer and verify breach & estimated badges
    const pricedRow = screen.getByTestId("project-usage-row-proj-priced");
    await user.click(within(pricedRow).getByRole("button", { name: "查看明细" }));
    const drawer = await screen.findByTestId("ledger-detail-proj-priced");
    expect(drawer).toHaveTextContent("成本熔断超标");
    expect(drawer).toHaveTextContent("估算用量");
    expect(drawer).toHaveTextContent("¥1,234.56");
  });

  it("shows empty-state guidance and switches to previous UTC month", async () => {
    const requested: Array<string | null> = [];
    server.use(
      http.get("/api/desktop/v1/billing/projects-usage", ({ request }) => {
        const m = new URL(request.url).searchParams.get("month");
        requested.push(m);
        return HttpResponse.json(
          usageFixture({
            month: m,
            total_credits_settled: 0,
            total_credits_reserved_active: 0,
            total_credits_released: 0,
            total_estimated_cost_cny: "0.000000",
            projects: [],
          }),
        );
      }),
      http.get("/api/desktop/v1/billing/summary", ({ request }) =>
        HttpResponse.json({
          month: new URL(request.url).searchParams.get("month") ?? "2026-12",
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

    expect(await screen.findByTestId("project-usage-empty")).toBeVisible();
    expect(screen.getByRole("link", { name: "去新建第一个项目" })).toHaveAttribute(
      "href",
      "/video-projects",
    );
    expect(screen.getByText("准备中")).toBeVisible();
    expect(screen.getByText("账单仍在初始化，稍后请重新查询。")).toBeVisible();

    await user.click(screen.getByRole("button", { name: "上月（最近完整账期）" }));
    expect(requested).toContain("2026-11");
  });

  it("keeps project usage visible when Tencent billing returns BILLING_PERMISSION_REQUIRED", async () => {
    server.use(
      http.get("/api/desktop/v1/billing/projects-usage", () =>
        HttpResponse.json(usageFixture()),
      ),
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

    render(<TestApp initialEntries={["/billing"]} />);

    expect(await screen.findByText("需要财务只读权限")).toBeVisible();
    expect(screen.getByTestId("project-usage-table")).toHaveTextContent("已计价合成项目");
    expect(screen.queryByText(/QcloudFinanceReadOnlyAccess/)).toBeNull();
    expect(screen.queryByText(/DescribeBillSummaryByProduct/)).toBeNull();
    expect(screen.queryByText(/cam\/policy/)).toBeNull();
  });
});
