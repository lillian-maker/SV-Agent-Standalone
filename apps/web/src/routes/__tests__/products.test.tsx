import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { http, HttpResponse } from "msw";
import { afterEach, describe, expect, it, vi } from "vitest";

import { TestApp } from "../../test/TestApp";
import { server } from "../../test/server";

describe("product facts workspace", () => {
  afterEach(() => {
    vi.unstubAllGlobals();
  });

  it("creates a manual product and shows proposed facts", async () => {
    const user = userEvent.setup();
    render(<TestApp initialEntries={["/products/new"]} />);

    await user.type(screen.getByLabelText("商品名称"), "Pulse Mix");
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
    vi.stubGlobal("confirm", vi.fn().mockReturnValue(true));
    server.use(
      http.patch("/api/v1/products/:productId/facts/:factId", () =>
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

    expect(await screen.findByRole("alert")).toHaveTextContent(
      "Locked facts cannot be changed in place.",
    );
  });

  it("queues a public URL import without rendering remote HTML", async () => {
    server.use(
      http.get("/api/v1/jobs/import-job-1", () =>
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

    await user.click(screen.getByRole("button", { name: "公开 URL 导入" }));
    await user.type(screen.getByLabelText(/^公开商品 URL/), "https://example.com/product"); // taste-skill-ignore: RFC 2606 reserved domain for fixtures, not user-visible data
    await user.click(screen.getByRole("button", { name: "开始安全导入" }));

    expect(await screen.findByRole("status")).toHaveTextContent("等待安全导入");
  });

  it("uses a fresh idempotency key after a successful URL import", async () => {
    const keys: string[] = [];
    server.use(
      http.post("/api/v1/product-imports", ({ request }) => {
        keys.push(request.headers.get("idempotency-key") ?? "");
        return HttpResponse.json(
          { id: `import-job-${keys.length}`, state: "queued", source_id: "source-1" },
          { status: 202 },
        );
      }),
      http.get("/api/v1/jobs/:id", () =>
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
    await user.click(screen.getByRole("button", { name: "公开 URL 导入" }));
    await user.type(screen.getByLabelText(/^公开商品 URL/), "https://example.com/product"); // taste-skill-ignore: RFC 2606 reserved domain for fixtures, not user-visible data
    await user.click(screen.getByRole("button", { name: "开始安全导入" }));
    await screen.findByRole("status");
    first.unmount();

    render(<TestApp initialEntries={["/products/new"]} />);
    await user.click(screen.getByRole("button", { name: "公开 URL 导入" }));
    await user.type(screen.getByLabelText(/^公开商品 URL/), "https://example.com/product"); // taste-skill-ignore: RFC 2606 reserved domain for fixtures, not user-visible data
    await user.click(screen.getByRole("button", { name: "开始安全导入" }));
    await screen.findByRole("status");

    expect(keys).toHaveLength(2);
    expect(keys[0]).not.toBe(keys[1]);
    expect(keys.every((key) => /^[0-9a-f-]{36}$/i.test(key))).toBe(true);
  });

  it("opens the accepted job when a URL import returns HTML with Location", async () => {
    const submits: string[] = [];
    server.use(
      http.post("/api/v1/product-imports", ({ request }) => {
        submits.push(request.headers.get("idempotency-key") ?? "");
        return new HttpResponse("<html>accepted</html>", {
          status: 202,
          headers: { Location: "/api/v1/jobs/import-known" },
        });
      }),
      http.get("/api/v1/jobs/import-known", () =>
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

    await user.click(screen.getByRole("button", { name: "公开 URL 导入" }));
    await user.type(screen.getByLabelText(/^公开商品 URL/), "https://example.com/product"); // taste-skill-ignore: RFC 2606 reserved domain for fixtures, not user-visible data
    await user.click(screen.getByRole("button", { name: "开始安全导入" }));

    expect(await screen.findByRole("status")).toHaveTextContent("等待安全导入");
    expect(submits).toHaveLength(1);
  });

  it("shows a 422 URL import rejection inline without a recovery card", async () => {
    server.use(
      http.post("/api/v1/product-imports", () =>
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

    await user.click(screen.getByRole("button", { name: "公开 URL 导入" }));
    await user.type(screen.getByLabelText(/^公开商品 URL/), "https://example.com/product"); // taste-skill-ignore: RFC 2606 reserved domain for fixtures, not user-visible data
    await user.click(screen.getByRole("button", { name: "开始安全导入" }));

    expect(await screen.findByRole("alert")).toHaveTextContent(
      "导入地址不在允许范围，仅支持公开 HTTP/HTTPS 商品页。",
    );
    expect(screen.queryByRole("button", { name: "恢复原请求" })).not.toBeInTheDocument();
  });

  it("offers recovery after a URL import network failure", async () => {
    server.use(http.post("/api/v1/product-imports", () => HttpResponse.error()));
    const user = userEvent.setup();
    render(<TestApp initialEntries={["/products/new"]} />);

    await user.click(screen.getByRole("button", { name: "公开 URL 导入" }));
    await user.type(screen.getByLabelText(/^公开商品 URL/), "https://example.com/product"); // taste-skill-ignore: RFC 2606 reserved domain for fixtures, not user-visible data
    await user.click(screen.getByRole("button", { name: "开始安全导入" }));

    expect(await screen.findByRole("alert")).toHaveTextContent("请求状态未知");
    expect(screen.getByRole("button", { name: "恢复原请求" })).toBeInTheDocument();
  });

  it("replays an unknown URL import with the exact same request after refresh", async () => {
    const requests: Array<{ key: string; body: unknown }> = [];
    server.use(
      http.post("/api/v1/product-imports", async ({ request }) => {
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
      http.get("/api/v1/jobs/import-recovered", () =>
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
    await user.click(screen.getByRole("button", { name: "公开 URL 导入" }));
    await user.type(screen.getByLabelText(/^公开商品 URL/), "https://example.com/product"); // taste-skill-ignore: RFC 2606 reserved domain for fixtures, not user-visible data
    await user.click(screen.getByRole("button", { name: "开始安全导入" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("请求状态未知");
    first.unmount();

    render(<TestApp initialEntries={["/products/new"]} />);
    await user.click(screen.getByRole("button", { name: "公开 URL 导入" }));
    await user.click(await screen.findByRole("button", { name: "恢复原请求" }));

    expect(await screen.findByRole("status")).toHaveTextContent("等待安全导入");
    expect(requests).toHaveLength(2);
    expect(requests[1]).toEqual(requests[0]);
  });

  it("links a failed import job back to the URL form with the submitted URL", async () => {
    server.use(
      http.get("/api/v1/jobs/import-job-1", () =>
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

    await user.click(screen.getByRole("button", { name: "公开 URL 导入" }));
    await user.type(screen.getByLabelText(/^公开商品 URL/), "https://example.com/product"); // taste-skill-ignore: RFC 2606 reserved domain for fixtures, not user-visible data
    await user.click(screen.getByRole("button", { name: "开始安全导入" }));

    expect(await screen.findByRole("status")).toHaveTextContent("任务失败");
    expect(await screen.findByRole("link", { name: "返回修改 URL 后重新导入" })).toHaveAttribute(
      "href",
      "/products/new?url=https%3A%2F%2Fexample.com%2Fproduct",
    );
  });

  it("prefills the URL field from a valid url query parameter", () => {
    // taste-skill-ignore: RFC 2606 reserved domain for fixtures, not user-visible data
    render(<TestApp initialEntries={["/products/new?url=https%3A%2F%2Fexample.com%2Fp"]} />);

    expect(screen.getByLabelText(/^公开商品 URL/)).toHaveValue("https://example.com/p"); // taste-skill-ignore: RFC 2606 reserved domain for fixtures, not user-visible data
  });

  it("ignores a non-HTTP url query parameter", () => {
    render(<TestApp initialEntries={["/products/new?url=javascript:alert(1)"]} />);

    expect(screen.queryByLabelText(/^公开商品 URL/)).not.toBeInTheDocument();
    expect(screen.getByLabelText("商品名称")).toBeInTheDocument();
  });

  it("links a failed generation job back to its product", async () => {
    server.use(
      http.get("/api/v1/products/product-1", () =>
        HttpResponse.json({
          product_id: "product-1",
          snapshot: { id: "snapshot-1", source_id: "product-1", title: "Pulse Mix", description: null, category_path: [], images: [], price_amount: null, price_currency: null, canonical_digest: "a".repeat(64), created_at: "2026-08-12T12:00:00Z" },
          facts: [
            { id: "fact-a", snapshot_id: "snapshot-1", claim_type: "feature", claim: "First fact", value: {}, evidence_kind: "user_assertion", evidence_locator: "manual-form", evidence_excerpt: "First", confidence: "1", status: "confirmed", updated_at: "2026-08-12T12:00:00Z" },
          ],
        }),
      ),
      http.get("/api/v1/jobs/job-1", () =>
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

    expect(await screen.findByRole("status")).toHaveTextContent("任务失败");
    expect(await screen.findByRole("link", { name: "返回商品详情" })).toHaveAttribute(
      "href",
      "/products/product-1",
    );
  });
});
