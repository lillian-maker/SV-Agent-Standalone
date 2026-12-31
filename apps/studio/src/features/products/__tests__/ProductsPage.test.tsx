import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import axe from "axe-core";
import { http, HttpResponse } from "msw";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { beforeEach, describe, expect, it } from "vitest";

import { I18nProvider } from "../../../i18n/I18nContext";
import { resetStudioMockState } from "../../../mocks/handlers";
import { server } from "../../../mocks/server";
import { ProductsPage } from "../ProductsPage";

function renderProducts() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={client}>
      <I18nProvider initialLocale="zh-CN">
        <MemoryRouter initialEntries={["/products"]}>
          <Routes>
            <Route path="/products" element={<ProductsPage />} />
            <Route path="/products/:productId" element={<div>product-detail-route</div>} />
          </Routes>
        </MemoryRouter>
      </I18nProvider>
    </QueryClientProvider>,
  );
}

describe("ProductsPage", () => {
  beforeEach(() => {
    resetStudioMockState({ signedIn: true });
  });

  it("renders product list, 4-state fact counts, and passes axe", async () => {
    const { container } = renderProducts();
    await waitFor(() => {
      expect(screen.getByText("Northwind 便携恒温随行杯（SKU-DEMO-MUG-01）")).toBeInTheDocument();
    });
    expect(screen.getByText("待确认 1")).toBeInTheDocument();
    expect(screen.getByText("已确认 2")).toBeInTheDocument();
    expect(screen.getByText("已锁定 1")).toBeInTheDocument();

    const axeRes = await axe.run(container);
    expect(axeRes.violations).toEqual([]);
  });

  it("supports manual product creation and handles link import failure", async () => {
    const user = userEvent.setup();
    server.use(
      http.post("/api/v1/product-imports", () =>
        HttpResponse.json(
          {
            code: "SOURCE_URL_BLOCKED",
            detail: "Blocked by SSRF check",
          },
          { status: 422 },
        ),
      ),
    );

    renderProducts();
    await waitFor(() => {
      expect(screen.getByText("Northwind 便携恒温随行杯（SKU-DEMO-MUG-01）")).toBeInTheDocument();
    });

    await user.click(screen.getByRole("button", { name: "导入商品链接" }));
    await user.type(screen.getByLabelText("商品页面链接"), "https://internal.example.com/item");
    await user.click(screen.getByRole("button", { name: "开始导入" }));
    await waitFor(() => {
      expect(screen.getByTestId("product-import-error")).toHaveTextContent(/安全策略拦截/);
    });

    await user.click(screen.getByRole("button", { name: "改为手动新增" }));
    await user.type(screen.getByLabelText("商品名称"), "测试新品保温杯");
    await user.click(screen.getByRole("button", { name: "创建商品" }));
    await waitFor(() => {
      expect(screen.getByText("product-detail-route")).toBeInTheDocument();
    });
  });

  it("renders empty, error, and 403 states", async () => {
    server.use(
      http.get("/api/v1/studio/products", () =>
        HttpResponse.json({ items: [], next_cursor: null, has_more: false }),
      ),
    );
    const r1 = renderProducts();
    await waitFor(() => expect(screen.getByText("还没有商品")).toBeInTheDocument());
    r1.unmount();

    server.use(
      http.get("/api/v1/studio/products", () =>
        HttpResponse.json({ code: "INTERNAL_ERROR", detail: "boom" }, { status: 500 }),
      ),
    );
    const r2 = renderProducts();
    await waitFor(() => expect(screen.getByText("商品列表暂时无法加载")).toBeInTheDocument());
    r2.unmount();

    server.use(
      http.get("/api/v1/studio/products", () =>
        HttpResponse.json({ code: "ACCOUNT_FORBIDDEN", detail: "denied" }, { status: 403 }),
      ),
    );
    renderProducts();
    await waitFor(() => expect(screen.getByText("当前团队无权访问或编辑商品")).toBeInTheDocument());
  });
});
