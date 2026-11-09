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
      http.patch("/api/v1/products/:productId/facts/:factId", async ({ params, request }) => {
        transitions.push({
          factId: String(params.factId),
          status: (await request.json() as { status: unknown }).status,
        });
        return HttpResponse.json({});
      }),
    );
    const confirm = vi.fn().mockReturnValue(false);
    vi.stubGlobal("confirm", confirm);
    const user = userEvent.setup();
    render(<TestApp initialEntries={["/products/product-1"]} />);

    await user.click(await screen.findByRole("button", { name: "锁定" }));

    expect(confirm).toHaveBeenCalledWith(LOCK_CONFIRM_TEXT);
    expect(transitions).toHaveLength(0);
  });

  it("locks the fact when the user accepts the confirmation", async () => {
    const transitions: Array<{ factId: string; status: unknown }> = [];
    server.use(
      http.patch("/api/v1/products/:productId/facts/:factId", async ({ params, request }) => {
        transitions.push({
          factId: String(params.factId),
          status: (await request.json() as { status: unknown }).status,
        });
        return HttpResponse.json({});
      }),
    );
    vi.stubGlobal("confirm", vi.fn().mockReturnValue(true));
    const user = userEvent.setup();
    render(<TestApp initialEntries={["/products/product-1"]} />);

    await user.click(await screen.findByRole("button", { name: "锁定" }));

    await waitFor(() => expect(transitions).toHaveLength(1));
    expect(transitions[0]).toEqual({ factId: "fact-1", status: "locked" });
  });
});

describe("promotion fact form", () => {
  it("shows the fixed scope and blocks an invalid timestamp before submit", async () => {
    const creations: Array<Record<string, unknown>> = [];
    server.use(
      http.post("/api/v1/products/:productId/promotion-facts", async ({ request }) => {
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
