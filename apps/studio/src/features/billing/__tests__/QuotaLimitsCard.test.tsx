import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { afterEach, describe, expect, it, vi } from "vitest";

import { I18nProvider } from "../../../i18n/I18nContext";
import { QuotaLimitsCard } from "../components/QuotaLimitsCard";

const mockGetQuotas = vi.fn();

vi.mock("../../../api/studio", () => ({
  studioApi: {
    getQuotas: (...args: unknown[]) => mockGetQuotas(...args),
  },
}));

function renderCard() {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={qc}>
      <I18nProvider>
        <MemoryRouter>
          <QuotaLimitsCard />
        </MemoryRouter>
      </I18nProvider>
    </QueryClientProvider>,
  );
}

describe("QuotaLimitsCard", () => {
  afterEach(() => {
    vi.clearAllMocks();
  });

  it("renders quota metrics, timezone, and limit-reached badge", async () => {
    mockGetQuotas.mockResolvedValue({
      quota_timezone: "Asia/Shanghai",
      daily_credit_limit: 5000,
      daily_credits_used: 3200,
      monthly_credit_limit: 50000,
      monthly_credits_used: 50000,
      single_run_credit_limit: 2000,
      batch_credit_limit: 3000,
      max_variants_per_batch: 10,
      max_concurrent_projects: 3,
      active_concurrent_projects: 1,
      max_concurrent_shots: 4,
      active_concurrent_shots: 4,
      policy_source: "tenant_override",
    });

    renderCard();

    await waitFor(() => {
      expect(screen.getByTestId("billing-quotas-card")).toBeInTheDocument();
    });
    expect(screen.getByText("团队定制配额")).toBeInTheDocument();
    expect(screen.getByText("3,200 / 5,000")).toBeInTheDocument();
    expect(screen.getAllByText("已达上限").length).toBe(2);
  });

  it("shows retryable error state without fake zero values", async () => {
    mockGetQuotas.mockRejectedValue(new Error("boom"));
    renderCard();
    await waitFor(() => {
      expect(screen.getByRole("alert")).toHaveTextContent("暂时无法获取配额信息");
    });
    expect(screen.queryByText("0 / 0")).not.toBeInTheDocument();
  });
});
