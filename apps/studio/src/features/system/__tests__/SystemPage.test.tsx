import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import axe from "axe-core";
import { http, HttpResponse } from "msw";
import { MemoryRouter } from "react-router-dom";
import { beforeEach, describe, expect, it } from "vitest";

import { I18nProvider } from "../../../i18n/I18nContext";
import { resetStudioMockState } from "../../../mocks/handlers";
import { server } from "../../../mocks/server";
import { SystemPage } from "../SystemPage";

function renderSystem(locale: "zh-CN" | "en-US" = "zh-CN") {
  const queryClient = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  return render(
    <QueryClientProvider client={queryClient}>
      <I18nProvider initialLocale={locale}>
        <MemoryRouter initialEntries={["/account/about"]}>
          <SystemPage />
        </MemoryRouter>
      </I18nProvider>
    </QueryClientProvider>,
  );
}

describe("SystemPage", () => {
  beforeEach(() => {
    resetStudioMockState({ signedIn: true });
  });

  it("renders help, about/version from PRODUCT_IDENTITY, and config-driven legal links with zero axe violations", async () => {
    const { container } = renderSystem("zh-CN");

    expect(await screen.findByRole("link", { name: /打开帮助与反馈/ })).toHaveAttribute(
      "href",
      "https://help.sagegogo.com/studio",
    );
    expect(screen.getAllByText("0.1.0").length).toBeGreaterThanOrEqual(1);
    expect(screen.getByRole("link", { name: /服务条款/ })).toHaveAttribute(
      "href",
      "https://sagegogo.com/terms",
    );
    expect(screen.getByRole("link", { name: /隐私政策/ })).toHaveAttribute(
      "href",
      "https://sagegogo.com/privacy",
    );

    const results = await axe.run(container);
    expect(results.violations).toEqual([]);
  });

  it("handles unconfigured null links cleanly without hardcoding URLs", async () => {
    server.use(
      http.get("/api/v1/studio/metadata", () =>
        HttpResponse.json({
          durations_seconds: [15, 30],
          aspect_ratios: ["9:16", "16:9", "1:1"],
          quality_tiers: [],
          transitions: [],
          voices: [],
          upload_limits: {
            image_max_bytes: 1024,
            video_max_bytes: 1024,
            image_mime_types: [],
            video_mime_types: [],
          },
          feature_flags: {
            reference_video_intent: false,
            viral_replication: false,
            batch_variants: false,
            multi_aspect_ratio: false,
            avatar_dubbing: false,
            ticket_auth: false,
          },
          links: {
            billing_manage_url: null,
            help_url: null,
            terms_url: null,
            privacy_url: null,
          },
        }),
      ),
    );

    renderSystem("en-US");
    expect(await screen.findByText(/Help center link is not configured/)).toBeInTheDocument();
    expect(
      screen.getByText("Structured short-video production workbench backed by verified product facts"),
    ).toBeInTheDocument();
    expect(screen.queryByText("商品事实与结构化短视频生产工作台")).not.toBeInTheDocument();
    expect(screen.getAllByText("Not configured").length).toBeGreaterThanOrEqual(2);
    expect(screen.queryByRole("link", { name: /help & feedback/i })).not.toBeInTheDocument();
  });

  it("handles 500 error with retry recovery and 403 forbidden state", async () => {
    let attempts = 0;
    server.use(
      http.get("/api/v1/studio/metadata", () => {
        attempts += 1;
        if (attempts === 1) {
          return HttpResponse.json(
            {
              type: "/problems/unavailable",
              title: "Unavailable",
              status: 500,
              detail: "Temporary error",
              code: "INTERNAL_ERROR",
              request_id: "req-sys-1",
            },
            { status: 500 },
          );
        }
        return HttpResponse.json({
          durations_seconds: [15],
          aspect_ratios: ["9:16"],
          quality_tiers: [],
          transitions: [],
          voices: [],
          upload_limits: {
            image_max_bytes: 1024,
            video_max_bytes: 1024,
            image_mime_types: [],
            video_mime_types: [],
          },
          feature_flags: {
            reference_video_intent: false,
            viral_replication: false,
            batch_variants: false,
            multi_aspect_ratio: false,
            avatar_dubbing: false,
            ticket_auth: false,
          },
          links: {
            billing_manage_url: null,
            help_url: "https://help.sagegogo.com/studio",
            terms_url: null,
            privacy_url: null,
          },
        });
      }),
    );

    const user = userEvent.setup();
    renderSystem("zh-CN");
    expect(await screen.findByRole("alert")).toHaveTextContent("暂时无法获取平台链接与版本信息");
    await user.click(screen.getByRole("button", { name: "重试" }));
    await waitFor(() =>
      expect(screen.getByRole("link", { name: /打开帮助与反馈/ })).toBeInTheDocument(),
    );

    server.use(
      http.get("/api/v1/studio/metadata", () =>
        HttpResponse.json(
          {
            type: "/problems/forbidden",
            title: "Forbidden",
            status: 403,
            detail: "Denied",
            code: "FORBIDDEN",
            request_id: "req-sys-403",
          },
          { status: 403 },
        ),
      ),
    );

    renderSystem("zh-CN");
    expect(await screen.findByText("无权查看此页面")).toBeInTheDocument();
  });
});
