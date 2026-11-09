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

describe("product fact lock confirmation", () => {
  it("does not lock a fact when the user declines the confirmation", async () => {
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
