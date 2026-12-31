import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import axe from "axe-core";
import { http, HttpResponse } from "msw";
import { MemoryRouter } from "react-router-dom";
import { beforeEach, describe, expect, it } from "vitest";

import { AuthProvider } from "../../auth/AuthContext";
import { I18nProvider } from "../../../i18n/I18nContext";
import { resetStudioMockState } from "../../../mocks/handlers";
import { server } from "../../../mocks/server";
import { BillingPage } from "../BillingPage";

function renderBilling(locale: "zh-CN" | "en-US" = "zh-CN") {
  const queryClient = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  return render(
    <QueryClientProvider client={queryClient}>
      <I18nProvider initialLocale={locale}>
        <MemoryRouter initialEntries={["/billing"]}>
          <AuthProvider>
            <BillingPage />
          </AuthProvider>
        </MemoryRouter>
      </I18nProvider>
    </QueryClientProvider>,
  );
}

describe("BillingPage", () => {
  beforeEach(() => {
    resetStudioMockState({ signedIn: true });
  });

  it("renders thousand-separated balance, 3 entry types, provisional badges, manage link, and zero axe violations", async () => {
    const user = userEvent.setup();
    const { container } = renderBilling("zh-CN");

    expect(await screen.findByText("2,480")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: /套餐与充值管理/ })).toHaveAttribute(
      "href",
      "https://account.sagegogo.com/credits",
    );

    // Three entry types visible
    expect(screen.getAllByText("预扣").length).toBeGreaterThanOrEqual(1);
    expect(screen.getAllByText("已结算").length).toBeGreaterThanOrEqual(1);
    expect(screen.getAllByText("已退回（未扣点）").length).toBeGreaterThanOrEqual(1);
    expect(screen.getAllByText("暂定").length).toBeGreaterThanOrEqual(1);

    // Failed release clearly states no charge
    expect(screen.getAllByText(/没有扣点/).length).toBeGreaterThanOrEqual(1);

    // Never leaks cost prices, internal price card slugs, or provider names
    const pageText = container.textContent ?? "";
    expect(pageText).not.toMatch(/0\.025|TokenHub|PixVerse|Kling|estimated_cost_cny|sell-provisional-v1/i);

    // Filter ledger by release
    await user.click(screen.getByRole("tab", { name: "已退回（未扣点）" }));
    await waitFor(() => {
      expect(screen.getAllByText(/镜头生成未成功/).length).toBeGreaterThanOrEqual(1);
    });

    const results = await axe.run(container);
    expect(results.violations).toEqual([]);
  });

  it("shows temporarily unavailable (never 0) when balance endpoint returns 503", async () => {
    server.use(
      http.get("/api/v1/credits/balance", () =>
        HttpResponse.json(
          {
            type: "/problems/credits-ledger-unavailable",
            title: "Unavailable",
            status: 503,
            detail: "Ledger down",
            code: "CREDITS_LEDGER_UNAVAILABLE",
            request_id: "req-b-503",
          },
          { status: 503 },
        ),
      ),
    );

    renderBilling("zh-CN");
    const availCard = await screen.findByTestId("balance-available-card");
    expect(availCard).toHaveTextContent("暂时无法获取");
    expect(availCard).not.toHaveTextContent(/\b0\b/);

    // Partial failure: projects usage still renders
    expect((await screen.findAllByText("Northwind 便携恒温随行杯 15秒竖版")).length).toBeGreaterThanOrEqual(1);
  });

  it("explains reconciling entries in plain language and supports legacy unpriced & null manage_url", async () => {
    server.use(
      http.get("/api/v1/credits/balance", () =>
        HttpResponse.json({
          available_credits: 1200,
          reserved_credits: 200,
          reconciling_credits: 300,
          unit_note: "1 点 = ¥0.1",
          manage_url: null,
          updated_at: "2026-12-27T08:03:00Z",
        }),
      ),
      http.get("/api/v1/studio/metadata", () =>
        HttpResponse.json({
          durations_seconds: [15],
          aspect_ratios: ["9:16"],
          quality_tiers: [],
          transitions: [],
          voices: [],
          upload_limits: {
            image_max_bytes: 1024,
            video_max_bytes: 1024,
            image_mime_types: [],
            video_mime_types: [],
          },
          feature_flags: {
            reference_video_intent: false,
            viral_replication: false,
            batch_variants: false,
            multi_aspect_ratio: false,
            avatar_dubbing: false,
            ticket_auth: false,
          },
          links: {
            billing_manage_url: null,
            help_url: null,
            terms_url: null,
            privacy_url: null,
          },
        }),
      ),
      http.get("/api/v1/credits/projects-usage", () =>
        HttpResponse.json({
          items: [
            {
              project_id: "22222222-2222-4222-8222-222222222209",
              project_title: "历史测试项目",
              credits_reserved: 0,
              credits_settled: 0,
              credits_released: 0,
              price_card_version: null,
              provisional: false,
              is_legacy_unpriced: true,
              last_entry_at: "2026-11-01T00:00:00Z",
            },
          ],
          next_cursor: null,
          has_more: false,
        }),
      ),
      http.get("/api/v1/credits/ledger", () =>
        HttpResponse.json({
          items: [
            {
              id: "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaa99",
              sequence: 9,
              project_id: "22222222-2222-4222-8222-222222222201",
              project_title: "核实中项目",
              entry_type: "reserve",
              status_label: "等待对账冻结",
              credits: 300,
              price_card_version: "sell-provisional-v1",
              provisional: true,
              reason_code: "WAIVER_DAILY_LIMIT_EXCEEDED",
              created_at: "2026-12-27T08:04:00Z",
            },
          ],
          next_cursor: null,
          has_more: false,
        }),
      ),
    );

    renderBilling("zh-CN");
    expect((await screen.findAllByText("1,200")).length).toBeGreaterThanOrEqual(1);
    expect(screen.getAllByText(/核实前相应点数先冻结，不会重复扣/).length).toBeGreaterThanOrEqual(2);
    expect(screen.getByText("历史项目（未计价）")).toBeInTheDocument();
    expect(screen.queryByRole("link", { name: /套餐与充值管理/ })).not.toBeInTheDocument();
  });

  it("renders empty and 403 forbidden states", async () => {
    server.use(
      http.get("/api/v1/credits/projects-usage", () =>
        HttpResponse.json({ items: [], next_cursor: null, has_more: false }),
      ),
      http.get("/api/v1/credits/ledger", () =>
        HttpResponse.json({ items: [], next_cursor: null, has_more: false }),
      ),
    );
    const { unmount } = renderBilling("zh-CN");
    expect(await screen.findByText("暂无项目用量")).toBeInTheDocument();
    expect(await screen.findByText("暂无点数记录")).toBeInTheDocument();
    unmount();

    server.use(
      http.get("/api/v1/credits/balance", () =>
        HttpResponse.json(
          {
            type: "/problems/forbidden",
            title: "Forbidden",
            status: 403,
            detail: "Denied",
            code: "FORBIDDEN",
            request_id: "req-b-403",
          },
          { status: 403 },
        ),
      ),
    );
    renderBilling("zh-CN");
    expect(await screen.findByText("无权查看用量与点数")).toBeInTheDocument();
  });
});
