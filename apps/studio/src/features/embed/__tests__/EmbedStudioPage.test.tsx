import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import axe from "axe-core";
import { http, HttpResponse } from "msw";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { afterEach, describe, expect, it, vi } from "vitest";

import { EmbedProvider } from "../../../app/EmbedContext";
import { GlobalTaskProvider } from "../../../app/GlobalTaskContext";
import { ShellLayout } from "../../../app/ShellLayout";
import { AuthProvider } from "../../auth/AuthContext";
import { I18nProvider } from "../../../i18n/I18nContext";
import { server } from "../../../mocks/server";
import { EMBED_PROTOCOL } from "../embedBridge";
import { EmbedStudioPage } from "../EmbedStudioPage";

const HOST_ORIGIN = "https://shell.example.test";
const TENANT_ID = "11111111-1111-4111-8111-111111111101";
const OTHER_TENANT_ID = "99999999-9999-4999-8999-999999999909";
const PROJECT_ID = "22222222-2222-4222-8222-222222222201";
const CTX = {
  tenant_id: TENANT_ID,
  scope_id: "scope-test",
  matter_id: "MAT-UNIT-01",
  case_id: "case-unit-01",
  metric_version: "v1.4",
};

function dispatchHostMessage(
  source: unknown,
  origin: string,
  data: Record<string, unknown>,
) {
  const evt = new MessageEvent("message", { origin, data });
  Object.defineProperty(evt, "source", { value: source });
  window.dispatchEvent(evt);
}

function renderEmbed(initialEntry = "/embed-studio") {
  const queryClient = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  return render(
    <I18nProvider initialLocale="zh-CN">
      <QueryClientProvider client={queryClient}>
        <MemoryRouter initialEntries={[initialEntry]}>
          <Routes>
            <Route path="/embed-studio" element={<EmbedStudioPage />} />
            <Route path="/login" element={<div data-testid="login-page">LOGIN</div>} />
          </Routes>
        </MemoryRouter>
      </QueryClientProvider>
    </I18nProvider>,
  );
}

afterEach(() => {
  vi.restoreAllMocks();
  window.history.replaceState(null, "", "/");
});

describe("EmbedStudioPage & ShellLayout embed mode", () => {
  it("blocks standalone top-level open without calling storage", () => {
    const getSpy = vi.spyOn(Storage.prototype, "getItem");
    const setSpy = vi.spyOn(Storage.prototype, "setItem");

    renderEmbed();
    expect(screen.getByRole("alert")).toHaveTextContent("请在授权宿主中打开");
    expect(getSpy).not.toHaveBeenCalled();
    expect(setSpy).not.toHaveBeenCalled();
  });

  it("strips forbidden credential params from URL and blocks loading", () => {
    window.history.replaceState(null, "", "/embed-studio?token=ephemeral-test-token");
    renderEmbed("/embed-studio?token=ephemeral-test-token");

    expect(screen.getByRole("alert")).toHaveTextContent("检测到地址包含禁止参数，已中止加载");
    expect(window.location.search).toBe("");
    expect(window.location.href).not.toContain("ephemeral-test-token");
  });

  it("completes handshake, ticket exchange, onboarding creation, and deliverable handback", async () => {
    const postMessage = vi.fn();
    const fakeParent = { postMessage } as unknown as Window;
    const otherWindow = { postMessage: vi.fn() } as unknown as Window;
    vi.spyOn(window, "parent", "get").mockReturnValue(fakeParent);
    const consoleLog = vi.spyOn(console, "log").mockImplementation(() => undefined);
    const consoleError = vi.spyOn(console, "error").mockImplementation(() => undefined);

    const createdPayloads: unknown[] = [];
    const ephemeralTicket = "ticket-unit-ephemeral-0123456789";

    server.use(
      http.get("/embed-config.json", () =>
        HttpResponse.json({ allowed_frame_ancestors: [HOST_ORIGIN] }),
      ),
      http.post("/api/v1/auth/exchange", async ({ request }) => {
        const body = (await request.json()) as { ticket?: string };
        expect(body.ticket).toBe(ephemeralTicket);
        return HttpResponse.json({
          user_id: "usr-unit-1",
          display_name: "Unit Tester",
          email_masked: "u***@example.test",
          active_tenant: { tenant_id: TENANT_ID, name: "Demo Team", kind: "team", role: "member" },
          tenants: [{ tenant_id: TENANT_ID, name: "Demo Team", kind: "team", role: "member" }],
          expires_at: "2027-01-01T00:00:00Z",
        });
      }),
      http.get("/api/v1/auth/csrf", () =>
        HttpResponse.json({ csrf_token: "csrf-unit", header_name: "X-CSRF-Token", expires_at: "2027-01-01T00:00:00Z" }),
      ),
      http.get("/api/v1/studio/products", () =>
        HttpResponse.json({ items: [], next_cursor: null, has_more: false }),
      ),
      http.post("/api/v1/studio/video-projects", async ({ request }) => {
        const body = await request.json();
        createdPayloads.push(body);
        return HttpResponse.json(
          {
            id: PROJECT_ID,
            title: "Embedded Demo Video",
            status: "completed",
            target_duration_seconds: 15,
            aspect_ratio: "9:16",
            storyboard_id: null,
            product_id: null,
            gates: [],
            credits_reserved: 0,
            credits_settled: 0,
            credits_released: 0,
            provisional: true,
            latest_event_sequence: 1,
            final_video_url: null,
            delivery_envelope_ready: true,
            context_pointers: CTX,
            created_at: "2026-12-31T00:00:00Z",
            updated_at: "2026-12-31T00:00:00Z",
          },
          { status: 201 },
        );
      }),
      http.get(`/api/v1/video-projects/${PROJECT_ID}/delivery-envelope`, () =>
        HttpResponse.json({
          artifact_id: "env-unit-v1",
          source_project_id: PROJECT_ID,
          case_id: CTX.case_id,
          stage_id: "STG-05",
          producer_role_label: "视觉视频与素材生产",
          schema_ver: "video-delivery-envelope.v1",
          version: 1,
          supersedes_artifact_id: null,
          content_hash: "b".repeat(64),
          evidence_refs: ["ev-unit-1"],
          known_unknowns: [],
          acceptance_status: "accepted",
          context_pointers: CTX,
          created_at: "2026-12-31T00:00:00Z",
        }),
      ),
    );

    const { container } = renderEmbed();

    await waitFor(() => {
      expect(postMessage).toHaveBeenCalledWith(
        { protocol: EMBED_PROTOCOL, type: "sage.embed.ready", entry: "embed-studio" },
        HOST_ORIGIN,
      );
    });

    // Malformed, unauthorized-origin, and same-origin non-parent messages are silently ignored.
    dispatchHostMessage(fakeParent, "https://evil.example.test", {
      protocol: EMBED_PROTOCOL,
      type: "sage.embed.session",
      ticket: ephemeralTicket,
    });
    dispatchHostMessage(otherWindow, HOST_ORIGIN, {
      protocol: EMBED_PROTOCOL,
      type: "sage.embed.session",
      ticket: "wrong-source-ticket-0123456789",
      context_pointers: CTX,
    });

    dispatchHostMessage(fakeParent, HOST_ORIGIN, {
      protocol: EMBED_PROTOCOL,
      type: "sage.embed.session",
      ticket: ephemeralTicket,
      context_pointers: CTX,
    });

    const titleInput = await screen.findByLabelText("项目标题");
    expect(screen.getByTestId("embed-source-summary")).toHaveTextContent("MAT-UNIT-01");
    expect(screen.getByTestId("embed-source-summary")).not.toHaveTextContent(TENANT_ID);

    fireEvent.change(titleInput, { target: { value: "Embedded Demo Video" } });
    fireEvent.click(screen.getByTestId("embed-create-project-btn"));

    const returnBtn = await screen.findByTestId("embed-card-return-btn");
    await waitFor(() => expect(returnBtn).toBeEnabled());
    expect(createdPayloads).toHaveLength(1);
    expect(createdPayloads[0]).toMatchObject({ context_pointers: CTX });

    fireEvent.click(returnBtn);

    await screen.findByTestId("embed-return-success");
    expect(postMessage).toHaveBeenLastCalledWith(
      expect.objectContaining({
        protocol: EMBED_PROTOCOL,
        type: "sage.embed.deliverable",
        deliverable: expect.objectContaining({
          artifact_id: "env-unit-v1",
          context_pointers: CTX,
        }),
      }),
      HOST_ORIGIN,
    );

    // Ensure no console log ever leaked the ephemeral ticket and zero wildcard targetOrigin used.
    for (const call of postMessage.mock.calls) {
      expect(call[1]).not.toBe("*");
    }
    expect(JSON.stringify(consoleLog.mock.calls)).not.toContain(ephemeralTicket);
    expect(JSON.stringify(consoleError.mock.calls)).not.toContain(ephemeralTicket);

    const results = await axe.run(container);
    expect(results.violations).toEqual([]);
  });

  it("shows expired card without redirecting to /login on ticket replay", async () => {
    const postMessage = vi.fn();
    const fakeParent = { postMessage } as unknown as Window;
    vi.spyOn(window, "parent", "get").mockReturnValue(fakeParent);

    server.use(
      http.get("/embed-config.json", () =>
        HttpResponse.json({ allowed_frame_ancestors: [HOST_ORIGIN] }),
      ),
      http.post("/api/v1/auth/exchange", () =>
        HttpResponse.json(
          {
            type: "/problems/ticket-already-used",
            title: "Already used",
            status: 401,
            detail: "Already redeemed.",
            code: "TICKET_ALREADY_USED",
            request_id: "req-1",
          },
          { status: 401 },
        ),
      ),
    );

    renderEmbed();
    await waitFor(() => expect(postMessage).toHaveBeenCalled());

    dispatchHostMessage(fakeParent, HOST_ORIGIN, {
      protocol: EMBED_PROTOCOL,
      type: "sage.embed.session",
      ticket: "replayed-ticket-0123456789",
      context_pointers: CTX,
    });

    expect(await screen.findByRole("alert")).toHaveTextContent("嵌入凭证已失效，请从宿主重新打开");
    expect(screen.queryByTestId("login-page")).toBeNull();
  });

  it("logs out the newly issued session before displaying forbidden_tenant on tenant mismatch", async () => {
    const postMessage = vi.fn();
    const fakeParent = { postMessage } as unknown as Window;
    vi.spyOn(window, "parent", "get").mockReturnValue(fakeParent);
    const logoutBodies: unknown[] = [];

    server.use(
      http.get("/embed-config.json", () =>
        HttpResponse.json({ allowed_frame_ancestors: [HOST_ORIGIN] }),
      ),
      http.post("/api/v1/auth/exchange", () =>
        HttpResponse.json({
          user_id: "usr-unit-1",
          display_name: "Unit Tester",
          email_masked: "u***@example.test",
          active_tenant: { tenant_id: TENANT_ID, name: "Demo Team", kind: "team", role: "member" },
          tenants: [{ tenant_id: TENANT_ID, name: "Demo Team", kind: "team", role: "member" }],
          expires_at: "2027-01-01T00:00:00Z",
        }),
      ),
      http.get("/api/v1/auth/csrf", () =>
        HttpResponse.json({
          csrf_token: "csrf-unit",
          header_name: "X-CSRF-Token",
          expires_at: "2027-01-01T00:00:00Z",
        }),
      ),
      http.post("/api/v1/auth/logout", async ({ request }) => {
        logoutBodies.push(await request.json());
        return HttpResponse.json({ logged_out: true, redirect_url: null });
      }),
    );

    renderEmbed();
    await waitFor(() => expect(postMessage).toHaveBeenCalled());

    dispatchHostMessage(fakeParent, HOST_ORIGIN, {
      protocol: EMBED_PROTOCOL,
      type: "sage.embed.session",
      ticket: "mismatch-ticket-0123456789",
      context_pointers: { ...CTX, tenant_id: OTHER_TENANT_ID },
    });

    expect(await screen.findByRole("alert")).toHaveTextContent("当前账号无权访问此工单所属团队");
    expect(logoutBodies).toEqual([{ all_devices: false }]);
  });

  it("hides sidebar, topbar, and account menu inside ShellLayout when isEmbedded is true", async () => {
    server.use(
      http.get("/api/v1/auth/session", () =>
        HttpResponse.json({
          user_id: "usr-unit-1",
          display_name: "Unit Tester",
          email_masked: "u***@example.test",
          active_tenant: { tenant_id: TENANT_ID, name: "Demo Team", kind: "team", role: "member" },
          tenants: [{ tenant_id: TENANT_ID, name: "Demo Team", kind: "team", role: "member" }],
          expires_at: "2027-01-01T00:00:00Z",
        }),
      ),
    );

    const queryClient = new QueryClient({
      defaultOptions: { queries: { retry: false } },
    });

    render(
      <I18nProvider initialLocale="zh-CN">
        <QueryClientProvider client={queryClient}>
          <MemoryRouter initialEntries={["/projects"]}>
            <AuthProvider>
              <GlobalTaskProvider>
                <EmbedProvider isEmbedded hostOrigin={HOST_ORIGIN} contextPointers={CTX}>
                  <Routes>
                    <Route path="/" element={<ShellLayout />}>
                      <Route path="projects" element={<div data-testid="inner-page">OK</div>} />
                    </Route>
                  </Routes>
                </EmbedProvider>
              </GlobalTaskProvider>
            </AuthProvider>
          </MemoryRouter>
        </QueryClientProvider>
      </I18nProvider>,
    );

    await screen.findByTestId("inner-page");
    expect(screen.queryByRole("navigation", { name: "主导航" })).toBeNull();
    expect(screen.queryByTestId("studio-topbar-narrow")).toBeNull();
    expect(screen.queryByRole("button", { name: /打开账户菜单/ })).toBeNull();
  });
});
