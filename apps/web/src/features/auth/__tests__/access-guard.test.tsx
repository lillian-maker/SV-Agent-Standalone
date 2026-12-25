import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { http, HttpResponse } from "msw";
import { afterEach, describe, expect, it, vi } from "vitest";

import { TestApp } from "../../../test/TestApp";
import { server } from "../../../test/server";
import { clearAccessToken, clearUnauthorized, setAccessToken } from "../accessGuard";

afterEach(() => {
  clearAccessToken();
  clearUnauthorized();
  vi.restoreAllMocks();
});

describe("access guard", () => {
  it("injects X-Access-Token at the single client point", async () => {
    let seenToken: string | null = null;
    setAccessToken("demo-access-token");
    server.use(
      http.get("/api/v1/products", ({ request }) => {
        seenToken = request.headers.get("x-access-token");
        return HttpResponse.json([]);
      }),
    );

    render(<TestApp initialEntries={["/products"]} />);

    await waitFor(() => expect(seenToken).toBe("demo-access-token"));
  });

  it("shows a Chinese prompt on 401 and retries after the user enters a token", async () => {
    const seenTokens: Array<string | null> = [];
    server.use(
      http.get("/api/v1/products", ({ request }) => {
        const token = request.headers.get("x-access-token");
        seenTokens.push(token);
        if (token !== "valid-token") {
          return HttpResponse.json(
            {
              type: "about:blank",
              title: "Authentication required",
              status: 401,
              detail: "A valid access credential is required.",
              code: token ? "ACCESS_TOKEN_INVALID" : "ACCESS_TOKEN_REQUIRED",
              request_id: "req-401",
            },
            { status: 401, headers: { "Content-Type": "application/problem+json" } },
          );
        }
        return HttpResponse.json([]);
      }),
    );

    const user = userEvent.setup();
    render(<TestApp initialEntries={["/products"]} />);

    expect(await screen.findByText("需要访问凭据才能继续")).toBeVisible();
    await user.type(screen.getByLabelText("访问凭据"), "valid-token");
    await user.click(screen.getByRole("button", { name: "保存并重试" }));

    await waitFor(() => expect(seenTokens).toContain("valid-token"));
    await waitFor(() => expect(screen.queryByText("需要访问凭据才能继续")).toBeNull());
  });

  it("falls back to memory storage when sessionStorage throws SecurityError", async () => {
    vi.spyOn(Storage.prototype, "getItem").mockImplementation(() => {
      throw new DOMException("Storage denied", "SecurityError");
    });
    vi.spyOn(Storage.prototype, "setItem").mockImplementation(() => {
      throw new DOMException("Storage denied", "SecurityError");
    });
    let seenToken: string | null = null;
    server.use(
      http.get("/api/v1/products", ({ request }) => {
        seenToken = request.headers.get("x-access-token");
        return HttpResponse.json([]);
      }),
    );

    setAccessToken("memory-only-token");
    render(<TestApp initialEntries={["/products"]} />);

    await waitFor(() => expect(seenToken).toBe("memory-only-token"));
  });
});
