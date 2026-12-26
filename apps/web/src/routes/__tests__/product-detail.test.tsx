import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { http, HttpResponse } from "msw";
import { afterEach, describe, expect, it, vi } from "vitest";

import { TestApp } from "../../test/TestApp";
import { server } from "../../test/server";

const LOCK_CONFIRM_TEXT = "锁定后不可撤销，锁定的事实才能支撑商品宣称。确定锁定这条事实吗？";

afterEach(() => {
  vi.unstubAllGlobals();
});

describe("product fact lock confirmation", () => {  it("does not lock a fact when the user declines the confirmation", async () => {
    const transitions: Array<{ factId: string; status: unknown }> = [];
    server.use(
      http.patch("/api/desktop/v1/products/:productId/facts/:factId", async ({ params, request }) => {
        transitions.push({
          factId: String(params.factId),
          status: (await request.json() as { status: unknown }).status,
        });
        return HttpResponse.json({});
      }),
    );
    const user = userEvent.setup();
    render(<TestApp initialEntries={["/products/product-1"]} />);

    await user.click(await screen.findByRole("button", { name: "锁定" }));
    const dialog = await screen.findByRole("dialog");
    expect(dialog).toHaveTextContent(LOCK_CONFIRM_TEXT);
    await user.click(dialog.querySelector(".button-secondary") as HTMLButtonElement);

    expect(screen.queryByRole("dialog")).toBeNull();
    expect(transitions).toHaveLength(0);
  });

  it("locks the fact when the user accepts the confirmation", async () => {
    const transitions: Array<{ factId: string; status: unknown }> = [];
    server.use(
      http.patch("/api/desktop/v1/products/:productId/facts/:factId", async ({ params, request }) => {
        transitions.push({
          factId: String(params.factId),
          status: (await request.json() as { status: unknown }).status,
        });
        return HttpResponse.json({});
      }),
    );
    const user = userEvent.setup();
    render(<TestApp initialEntries={["/products/product-1"]} />);

    await user.click(await screen.findByRole("button", { name: "锁定" }));
    const dialog = await screen.findByRole("dialog");
    await user.click(dialog.querySelector(".button-danger") as HTMLButtonElement);

    await waitFor(() => expect(transitions).toHaveLength(1));
    expect(transitions[0]).toEqual({ factId: "fact-1", status: "locked" });
  });
});

describe("promotion fact form", () => {
  it("shows the fixed scope and blocks an invalid timestamp before submit", async () => {
    const creations: Array<Record<string, unknown>> = [];
    server.use(
      http.post("/api/desktop/v1/products/:productId/promotion-facts", async ({ request }) => {
        creations.push((await request.json()) as Record<string, unknown>);
        return HttpResponse.json({ id: "promo-1" }, { status: 201 });
      }),
    );
    const user = userEvent.setup();
    render(<TestApp initialEntries={["/products/product-1"]} />);

    expect(await screen.findByText(/America\/Los_Angeles/)).toBeVisible();
    expect(screen.getByText(/tiktok_shop/)).toBeVisible();

    await user.type(screen.getByLabelText("百分比"), "10");
    await user.type(
      screen.getByLabelText("开始（含 UTC offset）"),
      "2026-08-14 09:00",
    );
    await user.type(
      screen.getByLabelText("结束（含 UTC offset）"),
      "2026-08-15T23:59:59-07:00",
    );
    await user.type(screen.getByLabelText("人工证据摘录"), "Screenshot of offer");

    const submitButton = screen.getByRole("button", { name: "添加 Promotion Fact" });
    expect(submitButton).toBeDisabled();
    expect(
      screen.getByText(/时间格式需为含时区偏移的 ISO 8601/),
    ).toBeVisible();
    expect(creations).toHaveLength(0);

    const startInput = screen.getByLabelText("开始（含 UTC offset）");
    await user.clear(startInput);
    await user.type(startInput, "2026-08-14T09:00:00-07:00");
    await user.click(submitButton);

    await waitFor(() => expect(creations).toHaveLength(1));
  });
});

describe("manual regular fact form and locked fact replacement (TODO-P0-11)", () => {
  it("disables 生成脚本 when no confirmed or locked facts exist and explains why", async () => {
    server.use(
      http.get("/api/desktop/v1/products/product-1", () =>
        HttpResponse.json({
          product_id: "product-1",
          snapshot: {
            id: "snapshot-1",
            source_id: "product-1",
            title: "Empty Product",
            description: null,
            category_path: [],
            images: [],
            price_amount: null,
            price_currency: null,
            canonical_digest: "a".repeat(64),
            created_at: "2026-08-10T12:00:00Z",
          },
          facts: [],
        }),
      ),
    );

    render(<TestApp initialEntries={["/products/product-1"]} />);

    const generateButton = await screen.findByRole("button", { name: "生成脚本" });
    expect(generateButton).toBeDisabled();
    expect(screen.getByText(/尚无已确认或已锁定的事实，无法生成脚本/)).toBeVisible();
  });

  it("validates, guards double-submit, surfaces failures, and submits manual facts without client provenance", async () => {
    const payloads: Array<Record<string, unknown>> = [];
    let failFirst = true;
    let resolveSecond: (() => void) | null = null;
    server.use(
      http.post("/api/desktop/v1/products/:productId/facts", async ({ request }) => {
        const body = (await request.json()) as Record<string, unknown>;
        payloads.push(body);
        if (failFirst) {
          failFirst = false;
          return HttpResponse.json(
            {
              type: "about:blank",
              title: "Validation failed",
              status: 422,
              detail: "事实内容不合法",
              code: "FACT_INVALID",
              request_id: "req-1",
            },
            { status: 422 },
          );
        }
        await new Promise<void>((resolve) => {
          resolveSecond = resolve;
        });
        return HttpResponse.json(
          {
            id: "fact-2",
            snapshot_id: "snapshot-1",
            claim_type: body.claim_type,
            claim: body.claim,
            value: body.value,
            evidence_kind: "user_assertion",
            evidence_locator: "manual-form",
            evidence_excerpt: body.evidence_excerpt,
            confidence: "1.0000",
            status: "proposed",
            updated_at: "2026-08-10T12:05:00Z",
          },
          { status: 201 },
        );
      }),
    );

    const user = userEvent.setup();
    render(<TestApp initialEntries={["/products/product-1"]} />);

    await screen.findByRole("heading", { name: "新增常规事实" });
    await user.click(screen.getByRole("button", { name: "添加常规事实" }));
    expect(screen.getByText("请填写事实声明。")).toBeVisible();
    expect(payloads).toHaveLength(0);

    await user.type(screen.getByLabelText("事实声明"), "BPA-free silicone nipple");
    await user.type(screen.getByLabelText("证据摘录"), "Manual page 2");
    await user.click(screen.getByRole("button", { name: "添加常规事实" }));
    expect(await screen.findByText(/提交失败：事实内容不合法/)).toBeVisible();

    await user.click(screen.getByRole("button", { name: "添加常规事实" }));
    const pendingBtn = await screen.findByRole("button", { name: "提交中…" });
    expect(pendingBtn).toBeDisabled();
    resolveSecond!();

    expect(await screen.findByText(/已添加常规事实/)).toBeVisible();
    expect(screen.getByLabelText("事实声明")).toHaveValue("");
    expect(screen.getByLabelText("证据摘录")).toHaveValue("");
    expect(payloads[1]).not.toHaveProperty("evidence_kind");
    expect(payloads[1]).not.toHaveProperty("evidence_locator");
  });

  it("offers a replacement flow for locked facts and records supersedes_fact_id", async () => {
    const payloads: Array<Record<string, unknown>> = [];
    server.use(
      http.get("/api/desktop/v1/products/product-1", () =>
        HttpResponse.json({
          product_id: "product-1",
          snapshot: {
            id: "snapshot-1",
            source_id: "product-1",
            title: "Pulse Mix",
            description: "Resealable pouch",
            category_path: [],
            images: [],
            price_amount: null,
            price_currency: null,
            canonical_digest: "a".repeat(64),
            created_at: "2026-08-10T12:00:00Z",
          },
          facts: [
            {
              id: "fact-locked-1",
              snapshot_id: "snapshot-1",
              claim_type: "feature",
              claim: "Dishwasher safe top rack",
              value: { text: "Dishwasher safe top rack" },
              evidence_kind: "user_assertion",
              evidence_locator: "manual-form",
              evidence_excerpt: "Label says top-rack dishwasher safe",
              confidence: "1.0000",
              status: "locked",
              updated_at: "2026-08-10T12:00:00Z",
            },
          ],
        }),
      ),
      http.post("/api/desktop/v1/products/:productId/facts", async ({ request }) => {
        const body = (await request.json()) as Record<string, unknown>;
        payloads.push(body);
        return HttpResponse.json(
          {
            id: "fact-replacement-1",
            snapshot_id: "snapshot-1",
            claim_type: body.claim_type,
            claim: body.claim,
            value: body.value,
            evidence_kind: "user_assertion",
            evidence_locator: "manual-form",
            evidence_excerpt: body.evidence_excerpt,
            confidence: "1.0000",
            status: "proposed",
            updated_at: "2026-08-10T12:05:00Z",
          },
          { status: 201 },
        );
      }),
    );

    const user = userEvent.setup();
    render(<TestApp initialEntries={["/products/product-1"]} />);

    expect(await screen.findByRole("link", { name: "生成脚本" })).toBeVisible();
    expect(screen.queryByRole("button", { name: "确认" })).not.toBeInTheDocument();

    await user.click(screen.getByRole("button", { name: "基于此条创建替代事实" }));
    expect(screen.getByLabelText("事实声明")).toHaveValue("Dishwasher safe top rack");
    await user.clear(screen.getByLabelText("事实声明"));
    await user.type(screen.getByLabelText("事实声明"), "Hand wash recommended");
    await user.click(screen.getByRole("button", { name: "提交替代事实" }));

    await waitFor(() => expect(payloads).toHaveLength(1));
    expect(payloads[0]).toMatchObject({
      claim_type: "feature",
      claim: "Hand wash recommended",
      value: { supersedes_fact_id: "fact-locked-1" },
    });
    expect(await screen.findByText(/已创建替代事实/)).toBeVisible();
  });
});
