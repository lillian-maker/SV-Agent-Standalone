import { act, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { http, HttpResponse } from "msw";
import { afterEach, describe, expect, it, vi } from "vitest";

import type { FactStatus, Product } from "../../api/client";
import { beginOperation, markOperationUnknown } from "../../features/operationRecovery";
import { TestApp } from "../../test/TestApp";
import { server } from "../../test/server";

function listProduct(
  id: string,
  title: string,
  description: string | null,
  price: { amount: string | null; currency: string | null },
  factStatuses: FactStatus[],
): Product {
  return {
    product_id: id,
    snapshot: {
      id: `${id}-snapshot`,
      source_id: id,
      title,
      description,
      category_path: [],
      images: [],
      price_amount: price.amount,
      price_currency: price.currency,
      canonical_digest: "b".repeat(64),
      created_at: "2026-08-10T12:00:00Z",
    },
    facts: factStatuses.map((status, index) => ({
      id: `${id}-fact-${index}`,
      snapshot_id: `${id}-snapshot`,
      claim_type: "feature",
      claim: `${title} fact ${index}`,
      value: {},
      evidence_kind: "user_assertion",
      evidence_locator: "manual-form",
      evidence_excerpt: `${title} fact ${index}`,
      confidence: "1",
      status,
      updated_at: "2026-08-10T12:00:00Z",
    })),
  };
}

describe("product facts workspace", () => {
  afterEach(() => {
    vi.unstubAllGlobals();
  });

  it("creates a manual product and shows proposed facts", async () => {
    const user = userEvent.setup();
    render(<TestApp initialEntries={["/products/new"]} />);

    await user.type(await screen.findByLabelText("商品名称", undefined, { timeout: 5000 }), "Pulse Mix");
    await user.type(screen.getByLabelText("商品描述"), "Resealable drink mix pouch");
    await user.click(screen.getByRole("button", { name: "保存商品" }));

    expect(await screen.findByRole("heading", { name: "Pulse Mix" })).toBeVisible();
    expect(screen.getByText("待确认事实")).toBeVisible();
  });

  it("restores a product detail directly from the API", async () => {
    render(<TestApp initialEntries={["/products/product-1"]} />);

    expect(await screen.findByRole("heading", { name: "Pulse Mix" })).toBeVisible();
    expect(screen.getAllByText("Resealable drink mix pouch")).toHaveLength(3);
  });

  it("shows a locked fact conflict beside the fact", async () => {
    server.use(
      http.patch("/api/desktop/v1/products/:productId/facts/:factId", () =>
        HttpResponse.json(
          {
            type: "about:blank",
            title: "Fact state conflict",
            status: 409,
            detail: "Locked facts cannot be changed in place.",
            code: "FACT_STATE_CONFLICT",
            request_id: "request-1",
          },
          { status: 409 },
        ),
      ),
    );
    const user = userEvent.setup();
    render(<TestApp initialEntries={["/products/product-1"]} />);

    await user.click(await screen.findByRole("button", { name: "锁定" }));
    const dialog = await screen.findByRole("dialog");
    await user.click(dialog.querySelector(".button-danger") as HTMLButtonElement);

    expect(await screen.findByRole("alert")).toHaveTextContent(
      "Locked facts cannot be changed in place.",
    );
  });

  it("queues a public URL import without rendering remote HTML", async () => {
    server.use(
      http.get("/api/desktop/v1/jobs/import-job-1", () =>
        HttpResponse.json({
          id: "import-job-1",
          job_type: "product_import",
          state: "queued",
          attempt_count: 0,
          error_code: null,
          error_detail: null,
          result_id: "source-1",
        }),
      ),
    );
    const user = userEvent.setup();
    render(<TestApp initialEntries={["/products/new"]} />);

    await user.click(await screen.findByRole("tab", { name: "公开 URL 导入" }, { timeout: 5000 }));
    await user.type(screen.getByLabelText(/^公开商品 URL/), "https://example.com/product"); // taste-skill-ignore: RFC 2606 reserved domain for fixtures, not user-visible data
    await user.click(screen.getByRole("button", { name: "开始安全导入" }));

    await waitFor(
      () => expect(screen.getByRole("status")).toHaveTextContent("等待安全导入"),
      { timeout: 5000 },
    );
  });

  it("uses a fresh idempotency key after a successful URL import", async () => {
    const keys: string[] = [];
    server.use(
      http.post("/api/desktop/v1/product-imports", ({ request }) => {
        keys.push(request.headers.get("idempotency-key") ?? "");
        return HttpResponse.json(
          { id: `import-job-${keys.length}`, state: "queued", source_id: "source-1" },
          { status: 202 },
        );
      }),
      http.get("/api/desktop/v1/jobs/:id", () =>
        HttpResponse.json({
          id: "import-job",
          job_type: "product_import",
          state: "queued",
          attempt_count: 0,
          error_code: null,
          error_detail: null,
          result_id: "source-1",
        }),
      ),
    );
    const user = userEvent.setup();
    const first = render(<TestApp initialEntries={["/products/new"]} />);
    await user.click(await screen.findByRole("tab", { name: "公开 URL 导入" }, { timeout: 5000 }));
    await user.type(screen.getByLabelText(/^公开商品 URL/), "https://example.com/product"); // taste-skill-ignore: RFC 2606 reserved domain for fixtures, not user-visible data
    await user.click(screen.getByRole("button", { name: "开始安全导入" }));
    await waitFor(
      () => expect(screen.getByRole("status")).toHaveTextContent("等待安全导入"),
      { timeout: 5000 },
    );
    first.unmount();

    render(<TestApp initialEntries={["/products/new"]} />);
    await user.click(await screen.findByRole("tab", { name: "公开 URL 导入" }, { timeout: 5000 }));
    await user.type(screen.getByLabelText(/^公开商品 URL/), "https://example.com/product"); // taste-skill-ignore: RFC 2606 reserved domain for fixtures, not user-visible data
    await user.click(screen.getByRole("button", { name: "开始安全导入" }));
    await waitFor(
      () => expect(screen.getByRole("status")).toHaveTextContent("等待安全导入"),
      { timeout: 5000 },
    );

    expect(keys).toHaveLength(2);
    expect(keys[0]).not.toBe(keys[1]);
    expect(keys.every((key) => /^[0-9a-f-]{36}$/i.test(key))).toBe(true);
  });

  it("opens the accepted job when a URL import returns HTML with Location", async () => {
    const submits: string[] = [];
    server.use(
      http.post("/api/desktop/v1/product-imports", ({ request }) => {
        submits.push(request.headers.get("idempotency-key") ?? "");
        return new HttpResponse("<html>accepted</html>", {
          status: 202,
          headers: { Location: "/api/v1/jobs/import-known" },
        });
      }),
      http.get("/api/desktop/v1/jobs/import-known", () =>
        HttpResponse.json({
          id: "import-known",
          job_type: "product_import",
          state: "queued",
          attempt_count: 0,
          error_code: null,
          error_detail: null,
          result_id: "source-1",
        }),
      ),
    );
    const user = userEvent.setup();
    render(<TestApp initialEntries={["/products/new"]} />);

    await user.click(await screen.findByRole("tab", { name: "公开 URL 导入" }, { timeout: 5000 }));
    await user.type(screen.getByLabelText(/^公开商品 URL/), "https://example.com/product"); // taste-skill-ignore: RFC 2606 reserved domain for fixtures, not user-visible data
    await user.click(screen.getByRole("button", { name: "开始安全导入" }));

    await waitFor(
      () => expect(screen.getByRole("status")).toHaveTextContent("等待安全导入"),
      { timeout: 5000 },
    );
    expect(submits).toHaveLength(1);
  });

  it("shows a 422 URL import rejection inline without a recovery card", async () => {
    server.use(
      http.post("/api/desktop/v1/product-imports", () =>
        HttpResponse.json(
          {
            type: "about:blank",
            title: "导入地址被拒绝",
            status: 422,
            detail: "导入地址不在允许范围，仅支持公开 HTTP/HTTPS 商品页。",
            code: "IMPORT_URL_FORBIDDEN",
            request_id: "request-422",
          },
          { status: 422 },
        ),
      ),
    );
    const user = userEvent.setup();
    render(<TestApp initialEntries={["/products/new"]} />);

    await user.click(await screen.findByRole("tab", { name: "公开 URL 导入" }, { timeout: 5000 }));
    await user.type(screen.getByLabelText(/^公开商品 URL/), "https://example.com/product"); // taste-skill-ignore: RFC 2606 reserved domain for fixtures, not user-visible data
    await user.click(screen.getByRole("button", { name: "开始安全导入" }));

    expect(await screen.findByRole("alert")).toHaveTextContent(
      "导入地址不在允许范围，仅支持公开 HTTP/HTTPS 商品页。",
    );
    expect(screen.queryByRole("button", { name: "恢复原请求" })).not.toBeInTheDocument();
  });

  it.each([
    ["SOURCE_URL_INVALID", "Invalid URL", "商品链接格式不合法"],
    ["SOURCE_FETCH_BLOCKED", "Blocked", "指向内网或受限网络"],
    ["SOURCE_TOO_MANY_REDIRECTS", "Too many redirects", "跳转次数超过上限"],
    ["PRODUCT_DATA_MISSING", "No product data", "Schema.org"],
    ["SOURCE_FETCH_TIMEOUT", "Timed out", "响应超时"],
    ["SOURCE_HTTP_ERROR", "HTTP error", "拒绝访问"],
    ["SOURCE_TOO_LARGE", "Too large", "大小上限"],
  ])(
    "renders readable Chinese failure reason for %s in import form and job page",
    async (code, englishDetail, expectedChinese) => {
      server.use(
        http.post("/api/desktop/v1/product-imports", () =>
          HttpResponse.json(
            {
              type: "about:blank",
              title: "Import failed",
              status: 422,
              detail: englishDetail,
              code,
              request_id: `req-${code}`,
            },
            { status: 422 },
          ),
        ),
        http.get(`/api/desktop/v1/jobs/job-${code}`, () =>
          HttpResponse.json({
            id: `job-${code}`,
            job_type: "product_import",
            state: "failed",
            attempt_count: 1,
            error_code: code,
            error_detail: englishDetail,
            result_id: "source-1",
          }),
        ),
        http.get(`/api/desktop/v1/jobs/job-${code}/events`, () => HttpResponse.json([])),
      );
      const user = userEvent.setup();
      const formView = render(<TestApp initialEntries={["/products/new"]} />);
      await user.click(await screen.findByRole("tab", { name: "公开 URL 导入" }, { timeout: 5000 }));
      await user.type(screen.getByLabelText(/^公开商品 URL/), "https://example.com/product"); // taste-skill-ignore: RFC 2606 reserved domain for fixtures
      await user.click(screen.getByRole("button", { name: "开始安全导入" }));
      expect(await screen.findByRole("alert")).toHaveTextContent(expectedChinese);
      formView.unmount();

      render(<TestApp initialEntries={[`/jobs/job-${code}`]} />);
      expect(await screen.findByText(new RegExp(expectedChinese))).toBeVisible();
    },
  );

  it("offers recovery after a URL import network failure", async () => {
    server.use(http.post("/api/desktop/v1/product-imports", () => HttpResponse.error()));
    const user = userEvent.setup();
    render(<TestApp initialEntries={["/products/new"]} />);

    await user.click(await screen.findByRole("tab", { name: "公开 URL 导入" }, { timeout: 5000 }));
    await user.type(screen.getByLabelText(/^公开商品 URL/), "https://example.com/product"); // taste-skill-ignore: RFC 2606 reserved domain for fixtures, not user-visible data
    await user.click(screen.getByRole("button", { name: "开始安全导入" }));

    expect(await screen.findByRole("alert")).toHaveTextContent("请求状态未知");
    expect(screen.getByRole("button", { name: "恢复原请求" })).toBeInTheDocument();
  });

  it("replays an unknown URL import with the exact same request after refresh", async () => {
    const requests: Array<{ key: string; body: unknown }> = [];
    server.use(
      http.post("/api/desktop/v1/product-imports", async ({ request }) => {
        requests.push({
          key: request.headers.get("idempotency-key") ?? "",
          body: await request.json(),
        });
        if (requests.length === 1) return HttpResponse.error();
        return HttpResponse.json(
          { id: "import-recovered", state: "queued", source_id: "source-1" },
          { status: 202 },
        );
      }),
      http.get("/api/desktop/v1/jobs/import-recovered", () =>
        HttpResponse.json({
          id: "import-recovered",
          job_type: "product_import",
          state: "queued",
          attempt_count: 0,
          error_code: null,
          error_detail: null,
          result_id: "source-1",
        }),
      ),
    );
    const user = userEvent.setup();
    const first = render(<TestApp initialEntries={["/products/new"]} />);
    await user.click(await screen.findByRole("tab", { name: "公开 URL 导入" }, { timeout: 5000 }));
    await user.type(screen.getByLabelText(/^公开商品 URL/), "https://example.com/product"); // taste-skill-ignore: RFC 2606 reserved domain for fixtures, not user-visible data
    await user.click(screen.getByRole("button", { name: "开始安全导入" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("请求状态未知");
    first.unmount();

    render(<TestApp initialEntries={["/products/new"]} />);
    await user.click(await screen.findByRole("tab", { name: "公开 URL 导入" }, { timeout: 5000 }));
    await user.click(await screen.findByRole("button", { name: "恢复原请求" }));

    await waitFor(
      () => expect(screen.getByRole("status")).toHaveTextContent("等待安全导入"),
      { timeout: 5000 },
    );
    expect(requests).toHaveLength(2);
    expect(requests[1]).toEqual(requests[0]);
  });

  it("binds the recovery offer to the failed import payload and replays it in place", async () => {
    const requests: Array<{ key: string; body: unknown }> = [];
    server.use(
      http.post("/api/desktop/v1/product-imports", async ({ request }) => {
        requests.push({
          key: request.headers.get("idempotency-key") ?? "",
          body: await request.json(),
        });
        if (requests.length === 1) return HttpResponse.error();
        return HttpResponse.json(
          { id: "import-replayed", state: "queued", source_id: "source-1" },
          { status: 202 },
        );
      }),
      http.get("/api/desktop/v1/jobs/import-replayed", () =>
        HttpResponse.json({
          id: "import-replayed",
          job_type: "product_import",
          state: "queued",
          attempt_count: 0,
          error_code: null,
          error_detail: null,
          result_id: "source-1",
        }),
      ),
    );
    const user = userEvent.setup();
    render(<TestApp initialEntries={["/products/new"]} />);

    await user.click(await screen.findByRole("tab", { name: "公开 URL 导入" }, { timeout: 5000 }));
    await user.type(screen.getByLabelText(/^公开商品 URL/), "https://example.com/product"); // taste-skill-ignore: RFC 2606 reserved domain for fixtures, not user-visible data
    await user.click(screen.getByRole("button", { name: "开始安全导入" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("请求状态未知");

    await user.click(screen.getByRole("button", { name: "恢复原请求" }));

    await waitFor(
      () => expect(screen.getByRole("status")).toHaveTextContent("等待安全导入"),
      { timeout: 5000 },
    );
    expect(requests).toHaveLength(2);
    expect(requests[1]).toEqual(requests[0]);
  });

  it("does not bind the recovery offer to a newer stored import whose digest differs", async () => {
    const requests: Array<{ key: string; body: unknown }> = [];
    let releaseFirstRequest: () => void = () => {};
    const firstRequestGate = new Promise<void>((resolve) => {
      releaseFirstRequest = resolve;
    });
    server.use(
      http.post("/api/desktop/v1/product-imports", async ({ request }) => {
        requests.push({
          key: request.headers.get("idempotency-key") ?? "",
          body: await request.json(),
        });
        if (requests.length === 1) {
          await firstRequestGate;
          return HttpResponse.error();
        }
        return HttpResponse.json(
          { id: "import-replayed", state: "queued", source_id: "source-1" },
          { status: 202 },
        );
      }),
      http.get("/api/desktop/v1/jobs/import-replayed", () =>
        HttpResponse.json({
          id: "import-replayed",
          job_type: "product_import",
          state: "queued",
          attempt_count: 0,
          error_code: null,
          error_detail: null,
          result_id: "source-1",
        }),
      ),
    );
    const user = userEvent.setup();
    render(<TestApp initialEntries={["/products/new"]} />);
    await user.click(await screen.findByRole("tab", { name: "公开 URL 导入" }, { timeout: 5000 }));
    await user.type(screen.getByLabelText(/^公开商品 URL/), "https://example.com/current"); // taste-skill-ignore: RFC 2606 reserved domain for fixtures, not user-visible data
    await user.click(screen.getByRole("button", { name: "开始安全导入" }));
    await waitFor(() => expect(requests).toHaveLength(1));

    // A later failure with a different payload lands in the ledger while this
    // request is still in flight, so the newest unknown record is not the
    // attempt this page is about to fail.
    const stale = beginOperation("product_import", {
      route: "/api/desktop/v1/product-imports",
      body: { url: "https://example.com/stale" }, // taste-skill-ignore: RFC 2606 reserved domain for fixtures, not user-visible data
    });
    markOperationUnknown(stale.idempotency_key);

    await act(async () => {
      releaseFirstRequest();
    });
    expect(await screen.findByRole("alert")).toHaveTextContent("请求状态未知");

    await user.click(screen.getByRole("button", { name: "恢复原请求" }));

    await waitFor(
      () => expect(screen.getByRole("status")).toHaveTextContent("等待安全导入"),
      { timeout: 5000 },
    );
    expect(requests).toHaveLength(2);
    expect(requests[1]).toEqual(requests[0]);
  });

  it("links a failed import job back to the URL form with the submitted URL", async () => {
    server.use(
      http.get("/api/desktop/v1/jobs/import-job-1", () =>
        HttpResponse.json({
          id: "import-job-1",
          job_type: "product_import",
          state: "failed",
          attempt_count: 1,
          error_code: "IMPORT_FETCH_FAILED",
          error_detail: "公开来源读取失败。",
          result_id: "source-1",
        }),
      ),
    );
    const user = userEvent.setup();
    render(<TestApp initialEntries={["/products/new"]} />);

    await user.click(await screen.findByRole("tab", { name: "公开 URL 导入" }, { timeout: 5000 }));
    await user.type(screen.getByLabelText(/^公开商品 URL/), "https://example.com/product"); // taste-skill-ignore: RFC 2606 reserved domain for fixtures, not user-visible data
    await user.click(screen.getByRole("button", { name: "开始安全导入" }));

    await waitFor(
      () => expect(screen.getByRole("status")).toHaveTextContent("任务失败"),
      { timeout: 5000 },
    );
    expect(await screen.findByRole("link", { name: "返回修改 URL 后重新导入" })).toHaveAttribute(
      "href",
      "/products/new?url=https%3A%2F%2Fexample.com%2Fproduct",
    );
  });

  it("prefills the URL field from a valid url query parameter", async () => {
    // taste-skill-ignore: RFC 2606 reserved domain for fixtures, not user-visible data
    render(<TestApp initialEntries={["/products/new?url=https%3A%2F%2Fexample.com%2Fp"]} />);

    expect(await screen.findByLabelText(/^公开商品 URL/, undefined, { timeout: 5000 })).toHaveValue("https://example.com/p"); // taste-skill-ignore: RFC 2606 reserved domain for fixtures, not user-visible data
  });

  it("ignores a non-HTTP url query parameter", async () => {
    render(<TestApp initialEntries={["/products/new?url=javascript:alert(1)"]} />);

    expect(await screen.findByLabelText("商品名称", undefined, { timeout: 5000 })).toBeInTheDocument();
    expect(screen.queryByLabelText(/^公开商品 URL/)).not.toBeInTheDocument();
  });

  it("links a failed generation job back to its product", async () => {
    server.use(
      http.get("/api/desktop/v1/products/product-1", () =>
        HttpResponse.json({
          product_id: "product-1",
          snapshot: { id: "snapshot-1", source_id: "product-1", title: "Pulse Mix", description: null, category_path: [], images: [], price_amount: null, price_currency: null, canonical_digest: "a".repeat(64), created_at: "2026-08-12T12:00:00Z" },
          facts: [
            { id: "fact-a", snapshot_id: "snapshot-1", claim_type: "feature", claim: "First fact", value: {}, evidence_kind: "user_assertion", evidence_locator: "manual-form", evidence_excerpt: "First", confidence: "1", status: "confirmed", updated_at: "2026-08-12T12:00:00Z" },
          ],
        }),
      ),
      http.get("/api/desktop/v1/jobs/job-1", () =>
        HttpResponse.json({
          id: "job-1",
          job_type: "script_generation",
          state: "failed",
          attempt_count: 1,
          error_code: "GENERATION_FAILED",
          error_detail: "生成服务暂不可用。",
          result_id: null,
        }),
      ),
    );
    const user = userEvent.setup();
    render(<TestApp initialEntries={["/products/product-1/generate"]} />);

    await screen.findByRole("heading", { name: "配置事实脚本" });
    await user.click(screen.getAllByRole("button", { name: "纳入" })[0]);
    await user.click(screen.getByRole("button", { name: "创建生成任务" }));

    await waitFor(
      () => expect(screen.getByRole("status")).toHaveTextContent("任务失败"),
      { timeout: 5000 },
    );
    expect(await screen.findByRole("link", { name: "返回商品详情" })).toHaveAttribute(
      "href",
      "/products/product-1",
    );
  });
});

describe("products list browsing", () => {
  const listFixture = () => [
    listProduct("product-a", "Pulse Mix", "Resealable drink mix pouch", { amount: "19.90", currency: "USD" }, ["confirmed"]),
    listProduct("product-b", "Warm Bottle", "Keeps milk at serving temperature", { amount: null, currency: null }, ["proposed"]),
    listProduct("product-c", "Night Light", null, { amount: "128", currency: "CNY" }, ["proposed", "locked"]),
  ];

  function useListFixture() {
    server.use(http.get("/api/desktop/v1/products", () => HttpResponse.json(listFixture())));
  }

  it("narrows the rendered cards as you type in the search box", async () => {
    useListFixture();
    const user = userEvent.setup();
    render(<TestApp initialEntries={["/products"]} />);

    expect(await screen.findByRole("heading", { name: "Pulse Mix" })).toBeVisible();
    expect(screen.getByRole("heading", { name: "Warm Bottle" })).toBeVisible();
    expect(screen.getByRole("heading", { name: "Night Light" })).toBeVisible();

    await user.type(screen.getByLabelText("搜索商品"), "pulse");

    expect(screen.getByRole("heading", { name: "Pulse Mix" })).toBeVisible();
    expect(screen.queryByRole("heading", { name: "Warm Bottle" })).not.toBeInTheDocument();
    expect(screen.queryByRole("heading", { name: "Night Light" })).not.toBeInTheDocument();
    expect(screen.getByText("1 / 3 个商品")).toBeVisible();
  });

  it("matches the search against descriptions case-insensitively", async () => {
    useListFixture();
    const user = userEvent.setup();
    render(<TestApp initialEntries={["/products"]} />);

    await user.type(await screen.findByLabelText("搜索商品"), "MILK");

    expect(screen.getByRole("heading", { name: "Warm Bottle" })).toBeVisible();
    expect(screen.queryByRole("heading", { name: "Pulse Mix" })).not.toBeInTheDocument();
  });

  it("filters the list by fact status", async () => {
    useListFixture();
    const user = userEvent.setup();
    render(<TestApp initialEntries={["/products"]} />);

    await user.click(await screen.findByRole("button", { name: "有已确认事实" }));
    expect(screen.getByRole("heading", { name: "Pulse Mix" })).toBeVisible();
    expect(screen.getByRole("heading", { name: "Night Light" })).toBeVisible();
    expect(screen.queryByRole("heading", { name: "Warm Bottle" })).not.toBeInTheDocument();
    expect(screen.getByText("2 / 3 个商品")).toBeVisible();

    await user.click(screen.getByRole("button", { name: "全部待确认" }));
    expect(screen.getByRole("heading", { name: "Warm Bottle" })).toBeVisible();
    expect(screen.queryByRole("heading", { name: "Pulse Mix" })).not.toBeInTheDocument();
    expect(screen.queryByRole("heading", { name: "Night Light" })).not.toBeInTheDocument();
    expect(screen.getByText("1 / 3 个商品")).toBeVisible();

    await user.click(screen.getByRole("button", { name: "全部" }));
    expect(screen.getByRole("heading", { name: "Pulse Mix" })).toBeVisible();
    expect(screen.getByRole("heading", { name: "Warm Bottle" })).toBeVisible();
    expect(screen.getByRole("heading", { name: "Night Light" })).toBeVisible();
    expect(screen.queryByText(/\/ 3 个商品/)).not.toBeInTheDocument();
  });

  it("shows a neutral empty state when the filter matches nothing", async () => {
    useListFixture();
    const user = userEvent.setup();
    render(<TestApp initialEntries={["/products"]} />);

    await user.type(await screen.findByLabelText("搜索商品"), "不存在的东西");

    expect(await screen.findByRole("heading", { name: "没有匹配的商品" })).toBeVisible();
    expect(screen.getByText("0 / 3 个商品")).toBeVisible();
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
  });

  it("renders prices with locale currency formatting", async () => {
    useListFixture();
    render(<TestApp initialEntries={["/products"]} />);

    expect((await screen.findAllByText("US$19.90")).length).toBeGreaterThan(0);
    expect(screen.getAllByText("¥128.00").length).toBeGreaterThan(0);
    expect(screen.getAllByText("未设置价格").length).toBeGreaterThan(0);
  });

  it("renders plain fact counts instead of zero-padded card indexes", async () => {
    useListFixture();
    render(<TestApp initialEntries={["/products"]} />);

    expect(await screen.findByRole("heading", { name: "Pulse Mix" })).toBeVisible();
    expect(screen.getAllByText("1 条事实").length).toBeGreaterThan(0);
    expect(screen.getAllByText("2 条事实").length).toBeGreaterThan(0);
    expect(screen.queryByText(/^0\d/)).not.toBeInTheDocument();
  });
});
