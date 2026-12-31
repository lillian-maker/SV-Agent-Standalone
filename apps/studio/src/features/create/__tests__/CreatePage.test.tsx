import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import axe from "axe-core";
import { http, HttpResponse } from "msw";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { I18nProvider } from "../../../i18n/I18nContext";
import { resetStudioMockState } from "../../../mocks/handlers";
import { server } from "../../../mocks/server";
import { setActiveRecoveryScope } from "../../operationRecovery";
import { CreatePage } from "../CreatePage";
import { clearPendingIntent, createPendingIntent } from "../intentRecovery";

const TEST_SCOPE = {
  tenant_id: "11111111-1111-4111-8111-111111111101",
  user_id: "usr_demo_001",
};

function renderCreate(locale: "zh-CN" | "en-US" = "zh-CN") {
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  return render(
    <QueryClientProvider client={client}>
      <I18nProvider initialLocale={locale}>
        <MemoryRouter initialEntries={["/create"]}>
          <Routes>
            <Route path="/create" element={<CreatePage />} />
            <Route path="/products/:productId" element={<div>product-detail-target</div>} />
            <Route path="/projects/:projectId" element={<div>project-workspace-target</div>} />
            <Route path="/projects" element={<div>projects-list-target</div>} />
            <Route path="/billing" element={<div>billing-target</div>} />
          </Routes>
        </MemoryRouter>
      </I18nProvider>
    </QueryClientProvider>,
  );
}

describe("CreatePage", () => {
  beforeEach(() => {
    resetStudioMockState({ signedIn: true });
    window.sessionStorage.clear();
    setActiveRecoveryScope(TEST_SCOPE);
    clearPendingIntent();
  });

  afterEach(() => {
    setActiveRecoveryScope(null);
  });

  it("renders strictly 3 input tabs (no reference video / templates / batch) and passes axe", async () => {
    const { container } = renderCreate();
    await waitFor(() => {
      expect(screen.getByTestId("create-submit-btn")).toBeEnabled();
    });

    const inputTablist = screen.getByRole("tablist", { name: "输入方式" });
    expect(inputTablist.querySelectorAll('[role="tab"]')).toHaveLength(3);
    expect(screen.queryByText(/参考视频|Reference video/i)).not.toBeInTheDocument();
    expect(screen.queryByText(/批量|模板|Batch|Template/i)).not.toBeInTheDocument();
    expect(screen.getByText("没有已确认卖点时仍会停在卖点核对")).toBeInTheDocument();
    expect(screen.getByText("暂定")).toBeInTheDocument();

    const axeRes = await axe.run(container);
    expect(axeRes.violations).toEqual([]);
  });

  it("auto-detects pasted URL in idea mode and allows switching back", async () => {
    const user = userEvent.setup();
    renderCreate();
    await waitFor(() => expect(screen.getByTestId("create-submit-btn")).toBeEnabled());

    await user.click(screen.getByRole("tab", { name: "一句想法" }));
    const ideaInput = screen.getByLabelText("写一句想法");
    await user.click(ideaInput);
    await user.paste("https://shop.example.com/item/123");

    expect(screen.getByText("已识别为链接，已自动切换至「商品链接」。")).toBeInTheDocument();
    expect(screen.getByLabelText("公开商品页面链接")).toHaveValue("https://shop.example.com/item/123");

    await user.click(screen.getByRole("button", { name: "仍作为想法描述" }));
    expect(screen.getByLabelText("写一句想法")).toBeInTheDocument();
  });

  it("updates estimate on duration change, blocks submit on estimate failure and insufficient balance", async () => {
    const user = userEvent.setup();
    server.use(
      http.post("/api/v1/credits/estimate", async ({ request }) => {
        const body = (await request.json()) as { target_duration_seconds: number };
        if (body.target_duration_seconds === 30) {
          return HttpResponse.json({
            estimated_credits: 1220,
            breakdown: [{ item_key: "shots", label: "6 个镜头", credits: 1220 }],
            price_card_version: "sell-provisional-v1",
            provisional: true,
            available_credits: 400,
            sufficient_balance: false,
          });
        }
        return HttpResponse.json({
          estimated_credits: 520,
          breakdown: [{ item_key: "shots", label: "5 个镜头", credits: 520 }],
          price_card_version: "sell-provisional-v1",
          provisional: true,
          available_credits: 2480,
          sufficient_balance: true,
        });
      }),
    );

    renderCreate();
    await waitFor(() => expect(screen.getByTestId("create-submit-btn")).toBeEnabled());

    await user.click(screen.getByRole("tab", { name: "30 秒" }));
    await waitFor(() => {
      expect(screen.getByTestId("insufficient-balance-banner")).toBeInTheDocument();
    });
    expect(screen.getByText(/还差 820 点/)).toBeInTheDocument();
    expect(screen.getByTestId("create-submit-btn")).toBeDisabled();

    // Estimate failure blocks submit on a fresh spec (16:9) while keeping page browsable
    server.use(
      http.post("/api/v1/credits/estimate", () =>
        HttpResponse.json(
          {
            type: "/problems/price-unavailable",
            title: "Unavailable",
            status: 503,
            detail: "Pricing service temporarily unavailable.",
            code: "PRICE_UNAVAILABLE",
            request_id: "req-est-fail",
          },
          { status: 503 },
        ),
      ),
    );
    await user.click(screen.getByTestId("create-aspect-select"));
    await user.click(screen.getByRole("option", { name: "横屏 16:9" }));
    await waitFor(() => {
      expect(screen.getByTestId("estimate-error-banner")).toBeInTheDocument();
    });
    expect(screen.getByLabelText("公开商品页面链接")).toBeInTheDocument();
  });

  it("shows distinct messages and switch-to-media guidance for each link import failure", async () => {
    const user = userEvent.setup();
    const cases = [
      { code: "PRODUCT_DATA_MISSING", expected: /页面未包含受支持的结构化商品数据/ },
      { code: "SOURCE_URL_BLOCKED", expected: /被安全检查拦截/ },
      { code: "SOURCE_FETCH_TIMEOUT", expected: /访问商品链接超时/ },
    ];

    for (const item of cases) {
      server.use(
        http.post("/api/v1/studio/intents", () =>
          HttpResponse.json(
            {
              type: "/problems/link-error",
              title: "Link error",
              status: 422,
              detail: `Server detail for ${item.code}`,
              code: item.code,
              request_id: "req-link-err",
            },
            { status: 422 },
          ),
        ),
      );
      const { unmount } = renderCreate();
      await waitFor(() => expect(screen.getByTestId("create-submit-btn")).toBeEnabled());

      await user.type(screen.getByLabelText("公开商品页面链接"), "https://shop.example.com/item/1");
      await user.click(screen.getByTestId("create-submit-btn"));

      await waitFor(() => {
        expect(screen.getByTestId("create-submit-error")).toHaveTextContent(item.expected);
      });
      expect(screen.getByLabelText("公开商品页面链接")).toHaveValue("https://shop.example.com/item/1");

      await user.click(screen.getByRole("button", { name: "改用上传图文" }));
      expect(screen.getByText("上传商品图片")).toBeInTheDocument();
      unmount();
    }
  });

  it("prevents duplicate project creation on rapid double click", async () => {
    const user = userEvent.setup();
    let intentCalls = 0;
    let resolveIntent: () => void = () => {};
    server.use(
      http.post("/api/v1/studio/intents", async () => {
        intentCalls += 1;
        await new Promise<void>((resolve) => {
          resolveIntent = resolve;
        });
        return HttpResponse.json(
          {
            product_id: "33333333-3333-4333-8333-333333333301",
            project_id: "22222222-2222-4222-8222-222222222201",
            import_job_id: null,
            next_step: "workspace",
            proposed_fact_count: 0,
            estimated_credits: 520,
            provisional: true,
          },
          { status: 201 },
        );
      }),
    );

    renderCreate();
    await waitFor(() => expect(screen.getByTestId("create-submit-btn")).toBeEnabled());
    await user.click(screen.getByRole("tab", { name: "一句想法" }));
    await user.type(screen.getByLabelText("写一句想法"), "做一条随行杯通勤短视频");

    const btn = screen.getByTestId("create-submit-btn");
    await user.dblClick(btn);

    expect(intentCalls).toBe(1);
    resolveIntent();
    await waitFor(() => expect(screen.getByText("project-workspace-target")).toBeInTheDocument());
  });

  it("recovers an interrupted submission on reload using the same idempotency key", async () => {
    const seeded = createPendingIntent({
      intent_kind: "idea_text",
      idea_text: "恢复测试",
      target_duration_seconds: 15,
      aspect_ratio: "9:16",
      fast_mode: false,
    });
    const seenKeys: string[] = [];
    server.use(
      http.post("/api/v1/studio/intents", ({ request }) => {
        seenKeys.push(request.headers.get("Idempotency-Key") ?? "");
        return HttpResponse.json(
          {
            product_id: null,
            project_id: "22222222-2222-4222-8222-222222222299",
            import_job_id: null,
            next_step: "workspace",
            proposed_fact_count: 0,
            estimated_credits: 520,
            provisional: true,
          },
          { status: 201 },
        );
      }),
    );

    renderCreate();
    await waitFor(() => expect(screen.getByText("project-workspace-target")).toBeInTheDocument());
    expect(seenKeys).toEqual([seeded.idempotency_key]);
  });

  it("prechecks image type/size and shows server error, cancel, and retry on upload", async () => {
    const user = userEvent.setup({ applyAccept: false });
    const origXhr = globalThis.XMLHttpRequest;

    let mode: "fail" | "hang" | "succeed" = "fail";
    class MockXhr {
      status = 200;
      responseText = "";
      upload: { onprogress: ((e: { lengthComputable: boolean; loaded: number; total: number }) => void) | null } = {
        onprogress: null,
      };
      onload: (() => void) | null = null;
      onerror: (() => void) | null = null;
      onabort: (() => void) | null = null;
      private aborted = false;
      open = vi.fn();
      setRequestHeader = vi.fn();
      withCredentials = false;
      getResponseHeader = vi.fn(() => null);
      abort = vi.fn(() => {
        this.aborted = true;
        this.onabort?.();
      });
      send = vi.fn(() => {
        if (mode === "hang") {
          this.upload.onprogress?.({ lengthComputable: true, loaded: 30, total: 100 });
          return;
        }
        queueMicrotask(() => {
          if (this.aborted) return;
          this.upload.onprogress?.({ lengthComputable: true, loaded: 50, total: 100 });
          if (mode === "fail") {
            mode = "succeed";
            this.status = 422;
            this.responseText = JSON.stringify({
              code: "UPLOAD_CONTENT_MISMATCH",
              detail: "Server rejected file signature.",
            });
          } else {
            this.status = 200;
            this.responseText = JSON.stringify({ upload_id: "u1", received_bytes: 10 });
          }
          this.onload?.();
        });
      });
    }
    vi.stubGlobal("XMLHttpRequest", MockXhr);

    try {
      const { container } = renderCreate();
      await waitFor(() => expect(screen.getByTestId("create-submit-btn")).toBeEnabled());
      await user.click(screen.getByRole("tab", { name: "商品图文" }));

      const fileInput = container.querySelector('input[type="file"]') as HTMLInputElement;
      expect(fileInput).toBeTruthy();

      // 1. Precheck rejects unsupported file type
      const badType = new File(["x"], "bad.txt", { type: "text/plain" });
      await user.upload(fileInput, badType);
      expect(screen.getByText(/文件格式不符合要求/)).toBeInTheDocument();

      // 2. Precheck rejects oversized image
      const huge = new File([new Uint8Array(10)], "huge.png", { type: "image/png" });
      Object.defineProperty(huge, "size", { value: 25 * 1024 * 1024 });
      await user.upload(fileInput, huge);
      expect(screen.getByText(/文件超出大小上限/)).toBeInTheDocument();

      // 3. Valid image rejected by server then retried to success
      const good = new File(["pngbytes"], "mug.png", { type: "image/png" });
      await user.upload(fileInput, good);
      await waitFor(() => {
        expect(screen.getByText(/Server rejected file signature/)).toBeInTheDocument();
      });

      await user.click(screen.getByRole("button", { name: "重试上传" }));
      await waitFor(() => {
        expect(screen.getByText("已校验")).toBeInTheDocument();
      });

      // 4. Cancel an in-flight upload removes it cleanly while preserving verified image
      mode = "hang";
      const second = new File(["png2"], "second.png", { type: "image/png" });
      await user.upload(fileInput, second);
      await waitFor(() => {
        expect(screen.getByRole("button", { name: "取消上传" })).toBeInTheDocument();
      });
      await user.click(screen.getByRole("button", { name: "取消上传" }));
      await waitFor(() => {
        expect(screen.queryByText("second.png")).not.toBeInTheDocument();
      });
      expect(screen.getByText("mug.png")).toBeInTheDocument();
    } finally {
      vi.stubGlobal("XMLHttpRequest", origXhr);
    }
  });

  it("renders empty and 403 recent project states cleanly", async () => {
    server.use(
      http.get("/api/v1/studio/video-projects", () =>
        HttpResponse.json({ items: [], next_cursor: null, has_more: false }),
      ),
    );
    const { unmount } = renderCreate();
    await waitFor(() => {
      expect(screen.getByText("还没有项目，在上方输入商品信息即可开工。")).toBeInTheDocument();
    });
    unmount();

    server.use(
      http.get("/api/v1/studio/video-projects", () =>
        HttpResponse.json({ code: "ACCOUNT_FORBIDDEN", detail: "Forbidden" }, { status: 403 }),
      ),
    );
    renderCreate();
    await waitFor(() => {
      expect(screen.getByText("当前团队无权查看最近项目。")).toBeInTheDocument();
    });
  });

  it("shows partial failure badge for partially completed failed recent project and plain failed when 0 shots done", async () => {
    const { unmount } = renderCreate();
    await waitFor(() => {
      expect(screen.getByText("Northwind 露营茶壶 15秒方版")).toBeInTheDocument();
    });

    const partialCard = screen.getByText("Northwind 露营茶壶 15秒方版").closest("article");
    expect(partialCard).not.toBeNull();
    expect(within(partialCard as HTMLElement).getByText("部分失败")).toBeInTheDocument();
    expect(within(partialCard as HTMLElement).queryByText("失败")).not.toBeInTheDocument();
    unmount();

    server.use(
      http.get("/api/v1/studio/video-projects", () =>
        HttpResponse.json({
          items: [
            {
              id: "proj-failed-zero",
              title: "零完成失败项目",
              status: "failed",
              thumbnail_url: null,
              target_duration_seconds: 15,
              aspect_ratio: "9:16",
              shot_count: 3,
              completed_shot_count: 0,
              credits_used: 0,
              provisional: true,
              product_title: "测试商品",
              fast_mode: false,
              is_archived: false,
              updated_at: "2026-12-27T08:00:00Z",
            },
          ],
          next_cursor: null,
          has_more: false,
        }),
      ),
    );

    renderCreate();
    await waitFor(() => {
      expect(screen.getByText("零完成失败项目")).toBeInTheDocument();
    });

    const zeroCard = screen.getByText("零完成失败项目").closest("article");
    expect(zeroCard).not.toBeNull();
    expect(within(zeroCard as HTMLElement).getByText("失败")).toBeInTheDocument();
    expect(within(zeroCard as HTMLElement).queryByText("部分失败")).not.toBeInTheDocument();
  });
});
