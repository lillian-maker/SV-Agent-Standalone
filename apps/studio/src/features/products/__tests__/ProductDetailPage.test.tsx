import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import axe from "axe-core";
import { http, HttpResponse } from "msw";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { beforeEach, describe, expect, it } from "vitest";

import type { StudioProductDetailOutput } from "../../../api/types";
import { I18nProvider } from "../../../i18n/I18nContext";
import { resetStudioMockState } from "../../../mocks/handlers";
import { server } from "../../../mocks/server";
import { ProductDetailPage } from "../ProductDetailPage";

const sampleDetail: StudioProductDetailOutput = {
  product_id: "prod-1",
  title: "Northwind 随行杯",
  description: "380ml 双层真空随行杯",
  images: [],
  updated_at: "2026-12-27T08:00:00Z",
  facts: [
    {
      id: "f-proposed-1",
      claim_type: "feature",
      claim: "6 小时保温测试达标",
      evidence_kind: "source_field",
      evidence_excerpt: "商品详情页 Schema.org 字段",
      status: "proposed",
      referenced_project_count: 0,
      referenced_projects: [],
      updated_at: "2026-12-27T08:00:00Z",
    },
    {
      id: "f-proposed-2",
      claim_type: "material",
      claim: "食品级 304 不锈钢",
      evidence_kind: "user_assertion",
      evidence_excerpt: "包装铭牌说明",
      status: "proposed",
      referenced_project_count: 0,
      referenced_projects: [],
      updated_at: "2026-12-27T08:00:00Z",
    },
    {
      id: "f-confirmed-ref",
      claim_type: "feature",
      claim: "一键按压防漏杯盖",
      evidence_kind: "source_field",
      evidence_excerpt: "结构化参数表",
      status: "confirmed",
      referenced_project_count: 7,
      referenced_projects: [
        { project_id: "p1", title: "项目A" },
        { project_id: "p2", title: "项目B" },
        { project_id: "p3", title: "项目C" },
        { project_id: "p4", title: "项目D" },
        { project_id: "p5", title: "项目E" },
      ],
      updated_at: "2026-12-27T08:00:00Z",
    },
  ],
};

function renderDetail(entry = "/products/prod-1") {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={client}>
      <I18nProvider initialLocale="zh-CN">
        <MemoryRouter initialEntries={[entry]}>
          <Routes>
            <Route path="/products/:productId" element={<ProductDetailPage />} />
            <Route path="/products" element={<div>products-list</div>} />
            <Route path="/projects/:projectId" element={<div>project-target</div>} />
          </Routes>
        </MemoryRouter>
      </I18nProvider>
    </QueryClientProvider>,
  );
}

describe("ProductDetailPage", () => {
  beforeEach(() => {
    resetStudioMockState({ signedIn: true });
    server.use(
      http.get("/api/v1/studio/products/prod-1", () => HttpResponse.json(sampleDetail)),
    );
  });

  it("keeps proposed facts unchecked by default, omits confirm-all shortcut, shows warnings and referenced projects cap", async () => {
    const { container } = renderDetail();
    await waitFor(() => expect(screen.getByText("6 小时保温测试达标")).toBeInTheDocument());

    // Zero "confirm all pending" shortcut
    expect(screen.queryByRole("button", { name: /一键确认全部|Confirm all pending/i })).not.toBeInTheDocument();

    // Every checkbox starts unchecked
    const checkboxes = screen.getAllByRole("checkbox");
    for (const cb of checkboxes) {
      expect(cb).toHaveAttribute("aria-checked", "false");
    }

    // Proposed warning & source badges & verbatim attribute
    expect(screen.getAllByText(/还不能用于口播和字幕/).length).toBeGreaterThan(0);
    expect(screen.getAllByText("页面结构化提取").length).toBeGreaterThan(0);
    expect(screen.getAllByText("商家填写").length).toBeGreaterThan(0);
    expect(screen.getByText("6 小时保温测试达标")).toHaveAttribute("data-verbatim", "true");

    // Referenced projects cap: 5 links + "另有 2 个项目"
    const refRow = screen.getByTestId("fact-row-f-confirmed-ref");
    expect(within(refRow).getByText("项目A")).toBeInTheDocument();
    expect(within(refRow).getByText("项目E")).toBeInTheDocument();
    expect(within(refRow).getByText("另有 2 个项目")).toBeInTheDocument();

    const axeRes = await axe.run(container);
    expect(axeRes.violations).toEqual([]);
  });

  it("scopes select-all to visible rows only and shows exact count before batch confirmation", async () => {
    const user = userEvent.setup();
    let capturedBody: { fact_ids: string[]; status: string } | null = null;
    server.use(
      http.post("/api/v1/products/prod-1/facts/batch-status", async ({ request }) => {
        capturedBody = (await request.json()) as { fact_ids: string[]; status: string };
        return HttpResponse.json({ updated_count: capturedBody.fact_ids.length, impacted_project_ids: [] });
      }),
    );

    renderDetail();
    await waitFor(() => expect(screen.getByText("6 小时保温测试达标")).toBeInTheDocument());

    await user.click(screen.getByRole("tab", { name: "待确认" }));
    await user.click(screen.getByRole("checkbox", { name: /全选当前可见（0\/2）/ }));
    expect(screen.getByRole("checkbox", { name: /全选当前可见（2\/2）/ })).toHaveAttribute(
      "aria-checked",
      "true",
    );

    await user.click(screen.getByRole("button", { name: "批量确认所选" }));
    const dialog = screen.getByRole("dialog");
    expect(within(dialog).getByText(/即将确认 2 条卖点/)).toBeInTheDocument();
    await user.click(within(dialog).getByRole("button", { name: "确认" }));

    await waitFor(() => {
      expect(capturedBody).toEqual({
        fact_ids: ["f-proposed-1", "f-proposed-2"],
        status: "confirmed",
      });
    });
  });

  it("warns about impacted projects when rejecting a referenced fact and rolls back on failure", async () => {
    const user = userEvent.setup();
    server.use(
      http.patch("/api/v1/products/prod-1/facts/f-confirmed-ref", () =>
        HttpResponse.json(
          { code: "FACT_STATE_CONFLICT", detail: "Locked by another editor." },
          { status: 409 },
        ),
      ),
    );

    renderDetail();
    await waitFor(() => expect(screen.getByText("一键按压防漏杯盖")).toBeInTheDocument());

    const row = screen.getByTestId("fact-row-f-confirmed-ref");
    await user.click(within(row).getByRole("button", { name: "驳回" }));

    const dialog = screen.getByRole("dialog");
    expect(within(dialog).getByText(/项目A/)).toBeInTheDocument();
    expect(within(dialog).getByText(/另有 2 个项目/)).toBeInTheDocument();

    await user.click(within(dialog).getByRole("button", { name: "驳回" }));
    await waitFor(() => {
      expect(screen.getByTestId("facts-error-banner")).toHaveTextContent(/已自动回滚/);
    });
    // Rollback restored original confirmed status
    expect(within(screen.getByTestId("fact-row-f-confirmed-ref")).getByText("已确认")).toBeInTheDocument();
  });

  it("highlights deep-linked #fact-:id row and handles empty/error/403 states", async () => {
    const r1 = renderDetail("/products/prod-1#fact-f-proposed-2");
    await waitFor(() => {
      expect(screen.getByTestId("fact-row-f-proposed-2")).toHaveAttribute(
        "data-highlighted",
        "true",
      );
    });
    r1.unmount();

    server.use(
      http.get("/api/v1/studio/products/prod-1", () =>
        HttpResponse.json({ ...sampleDetail, facts: [] }),
      ),
    );
    const r2 = renderDetail();
    await waitFor(() => expect(screen.getByText("还没有卖点记录")).toBeInTheDocument());
    r2.unmount();

    server.use(
      http.get("/api/v1/studio/products/prod-1", () =>
        HttpResponse.json({ code: "ACCOUNT_FORBIDDEN", detail: "no access" }, { status: 403 }),
      ),
    );
    renderDetail();
    await waitFor(() => expect(screen.getByText("当前团队无权访问或编辑商品")).toBeInTheDocument());
  });
});
