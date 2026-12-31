import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import axe from "axe-core";
import { http, HttpResponse } from "msw";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { AuthProvider } from "../../auth/AuthContext";
import { clearCsrfToken } from "../../../api/http";
import { GlobalTaskProvider } from "../../../app/GlobalTaskContext";
import { I18nProvider } from "../../../i18n/I18nContext";
import { resetStudioMockState } from "../../../mocks/handlers";
import { server } from "../../../mocks/server";
import { clearThumbnailTicketCache } from "../assetsApi";
import { AssetsPage } from "../AssetsPage";

function renderAssets(initialEntries = ["/assets"], locale: "zh-CN" | "en-US" = "zh-CN") {
  const queryClient = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  return render(
    <QueryClientProvider client={queryClient}>
      <I18nProvider initialLocale={locale}>
        <MemoryRouter initialEntries={initialEntries}>
          <AuthProvider>
            <GlobalTaskProvider>
              <Routes>
                <Route path="/assets" element={<AssetsPage />} />
                <Route path="/projects/:projectId" element={<div data-testid="project-dest">Project</div>} />
                <Route path="/create" element={<div data-testid="create-dest">Create</div>} />
                <Route path="/login" element={<div data-testid="login-dest">Login</div>} />
              </Routes>
            </GlobalTaskProvider>
          </AuthProvider>
        </MemoryRouter>
      </I18nProvider>
    </QueryClientProvider>,
  );
}

function makeAsset(idx: number) {
  const id = `66666666-6666-4666-8666-${String(idx).padStart(12, "0")}`;
  return {
    id,
    title: `演示资产 ${idx}`,
    asset_kind: idx % 3 === 0 ? "final_video" : idx % 3 === 1 ? "keyframe_image" : "voiceover_audio",
    source_project_id: "22222222-2222-4222-8222-222222222201",
    source_project_title: "Northwind 便携恒温随行杯 15秒竖版",
    duration_seconds: idx % 3 === 1 ? null : 15,
    mime_type: idx % 3 === 0 ? "video/mp4" : idx % 3 === 1 ? "image/png" : "audio/mpeg",
    file_url: `/api/v1/media-assets/${id}/file`,
    thumbnail_url: idx % 3 === 2 ? null : `/api/v1/media-assets/${id}/file?rendition=proxy_thumbnail`,
    aspect_ratio: idx % 3 === 2 ? null : "9:16",
    downloadable: true,
    reusable: idx % 3 !== 2,
    tags: ["随行杯", `tag-${idx % 5}`],
    created_at: "2026-12-27T08:03:00Z",
  };
}

describe("AssetsPage", () => {
  beforeEach(() => {
    clearCsrfToken();
    resetStudioMockState({ signedIn: true });
    clearThumbnailTicketCache();
  });

  it("renders mock assets with new contract fields, filters via URL search params, and passes axe", async () => {
    const user = userEvent.setup();
    const { container } = renderAssets(["/assets"], "zh-CN");

    expect(await screen.findByText("Northwind 随行杯 15秒成片")).toBeInTheDocument();
    expect(screen.getAllByText(/Northwind 便携恒温随行杯 15秒竖版/).length).toBeGreaterThanOrEqual(1);
    expect(screen.getAllByText("9:16").length).toBeGreaterThanOrEqual(1);

    await user.click(screen.getByRole("tab", { name: "成片" }));
    await waitFor(() => {
      expect(screen.getByText("Northwind 随行杯 15秒成片")).toBeInTheDocument();
      expect(screen.queryByText("Northwind 随行杯 温柔女声旁白")).not.toBeInTheDocument();
    });

    const results = await axe.run(container);
    expect(results.violations).toEqual([]);
  });

  it("opens detail drawer, shows human-readable delivery info without raw schema keys, and supports download & reuse", async () => {
    let ticketCalls = 0;
    let reuseBody: Record<string, unknown> | null = null;
    server.use(
      http.post("/api/v1/auth/resource-tickets", async ({ request }) => {
        ticketCalls += 1;
        const body = (await request.json()) as { resource_path: string };
        return HttpResponse.json({
          resource_path: body.resource_path,
          expires_in_seconds: 120,
        });
      }),
      http.post("/api/v1/studio/media-assets/:assetId/reuse", async ({ request }) => {
        reuseBody = (await request.json()) as Record<string, unknown>;
        return HttpResponse.json(
          {
            id: "22222222-2222-4222-8222-222222222299",
            title: String(reuseBody.title ?? "复用项目"),
            status: "draft",
            target_duration_seconds: 15,
            aspect_ratio: "9:16",
            storyboard_id: null,
            is_legacy_single_clip: false,
            gates: [],
            credits_reserved: 0,
            credits_settled: 0,
            credits_released: 0,
            provisional: true,
            latest_event_sequence: 1,
            final_video_url: null,
            delivery_envelope_ready: false,
            context_pointers: {
              tenant_id: "11111111-1111-4111-8111-111111111101",
              scope_id: null,
              matter_id: null,
              case_id: null,
              metric_version: null,
            },
            created_at: "2026-12-27T08:06:00Z",
            updated_at: "2026-12-27T08:06:00Z",
          },
          { status: 201 },
        );
      }),
    );

    const anchorClick = vi.spyOn(HTMLAnchorElement.prototype, "click").mockImplementation(() => {});
    const user = userEvent.setup();
    renderAssets(["/assets"], "zh-CN");

    const titleEl = await screen.findByText("Northwind 随行杯 15秒成片");
    await user.click(titleEl);

    const drawer = await screen.findByRole("dialog", { name: "资产详情" });
    expect(within(drawer).getByText("交付信息")).toBeInTheDocument();
    expect(within(drawer).getByText("已自动存入资产库")).toBeInTheDocument();
    expect(within(drawer).getByText(/已核验的商品卖点快照/)).toBeInTheDocument();
    expect(within(drawer).getByText(/本样例为合成演示数据/)).toBeInTheDocument();

    // Must never leak raw contract field names or raw UUIDs
    const drawerText = drawer.textContent ?? "";
    expect(drawerText).not.toMatch(/content_hash|evidence_refs|known_unknowns|schema_ver|acceptance_status/);
    expect(drawerText).not.toMatch(/[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}/i);

    // Toggle fingerprint disclosure
    await user.click(within(drawer).getByRole("button", { name: "查看内容指纹" }));
    expect(within(drawer).getByText(/aaaaaaaaaaaaaaaa/)).toBeInTheDocument();

    // Download acquires resource ticket
    const beforeDownloadTickets = ticketCalls;
    await user.click(within(drawer).getByRole("button", { name: "下载" }));
    await waitFor(() => {
      expect(ticketCalls).toBeGreaterThan(beforeDownloadTickets);
    });
    anchorClick.mockRestore();

    // Reuse dialog cancel then submit
    await user.click(within(drawer).getByRole("button", { name: "复用到新项目" }));
    const reuseDialog = await screen.findByRole("dialog", { name: "基于此资产创建新项目" });
    await user.click(within(reuseDialog).getByRole("button", { name: "取消" }));
    expect(reuseBody).toBeNull();

    await user.click(within(drawer).getByRole("button", { name: "复用到新项目" }));
    const reuseDialog2 = await screen.findByRole("dialog", { name: "基于此资产创建新项目" });
    const titleInput = within(reuseDialog2).getByLabelText("新项目标题");
    await user.clear(titleInput);
    await user.type(titleInput, "随行杯冬季复用版");
    await user.click(within(reuseDialog2).getByRole("button", { name: "创建并进入项目" }));
    await waitFor(() => {
      expect(screen.getByTestId("project-dest")).toBeInTheDocument();
    });
    expect(reuseBody).toMatchObject({
      title: "随行杯冬季复用版",
      target_duration_seconds: 15,
      aspect_ratio: "9:16",
    });
  });

  it("virtualizes 1,000 assets without loading offscreen thumbnails", async () => {
    const requestedTickets: string[] = [];
    const items = Array.from({ length: 1000 }, (_, i) => makeAsset(i + 1));

    server.use(
      http.get("/api/v1/studio/media-assets", () =>
        HttpResponse.json({
          items,
          next_cursor: null,
          has_more: false,
        }),
      ),
      http.post("/api/v1/auth/resource-tickets", async ({ request }) => {
        const body = (await request.json()) as { resource_path: string };
        requestedTickets.push(body.resource_path);
        return HttpResponse.json({
          resource_path: body.resource_path,
          expires_in_seconds: 120,
        });
      }),
    );

    const start = performance.now();
    renderAssets(["/assets"], "zh-CN");
    await screen.findByText("演示资产 1");
    const elapsedMs = performance.now() - start;

    const renderedCards = screen.getAllByTestId("asset-card");
    expect(renderedCards.length).toBeLessThan(40);
    // In jsdom IntersectionObserver is absent or offscreen items are never eagerly triggered
    expect(requestedTickets.length).toBeLessThan(25);
    expect(elapsedMs).toBeLessThan(5000);
  });

  it("renders empty, filtered empty, error, and 403 states", async () => {
    server.use(
      http.get("/api/v1/studio/media-assets", () =>
        HttpResponse.json({ items: [], next_cursor: null, has_more: false }),
      ),
    );
    const { unmount } = renderAssets(["/assets"], "zh-CN");
    expect(await screen.findByText("资产库还是空的")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "去创作" })).toBeInTheDocument();
    unmount();

    const { unmount: unmount2 } = renderAssets(["/assets?kind=final_video"], "zh-CN");
    expect(await screen.findByText("没有匹配的资产")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "重置筛选" })).toBeInTheDocument();
    unmount2();

    server.use(
      http.get("/api/v1/studio/media-assets", () =>
        HttpResponse.json(
          {
            type: "/problems/unavailable",
            title: "Error",
            status: 500,
            detail: "Service error",
            code: "INTERNAL_ERROR",
            request_id: "req-a-500",
          },
          { status: 500 },
        ),
      ),
    );
    const { unmount: unmount3 } = renderAssets(["/assets"], "zh-CN");
    expect(await screen.findByText("暂时无法加载资产库")).toBeInTheDocument();
    unmount3();

    server.use(
      http.get("/api/v1/studio/media-assets", () =>
        HttpResponse.json(
          {
            type: "/problems/forbidden",
            title: "Forbidden",
            status: 403,
            detail: "Denied",
            code: "FORBIDDEN",
            request_id: "req-a-403",
          },
          { status: 403 },
        ),
      ),
    );
    renderAssets(["/assets"], "zh-CN");
    expect(await screen.findByText("无权访问资产库")).toBeInTheDocument();
  });

  it("renders singular asset type badges on cards while keeping plural filter tabs in en-US", async () => {
    renderAssets(["/assets"], "en-US");
    expect(await screen.findByText("Northwind 随行杯 15秒成片")).toBeInTheDocument();

    // Filter tabs remain plural
    expect(screen.getByRole("tab", { name: "Final videos" })).toBeInTheDocument();
    expect(screen.getByRole("tab", { name: "Images" })).toBeInTheDocument();

    // Individual asset cards render singular badges
    const cards = screen.getAllByTestId("asset-card");
    const cardTexts = cards.map((card) => card.textContent ?? "").join("\n");
    expect(cardTexts).toContain("Final video");
    expect(cardTexts).not.toContain("Final videos");
    expect(cardTexts).toContain("Image");
    expect(cardTexts).not.toContain("Images");
    expect(cardTexts).toContain("Voiceover");
  });

  it("disables download and reuse buttons with visible reasons when flags are false, and shows friendly 409 errors (F-ACC-013)", async () => {
    const waivedItem = {
      ...makeAsset(91),
      id: "66666666-6666-4666-8666-000000000091",
      title: "免扣冻结成片",
      asset_kind: "final_video",
      downloadable: false,
      download_block_reason: "ARTIFACT_WAIVED_NOT_DELIVERABLE",
      reusable: false,
      reuse_block_reason: "ARTIFACT_WAIVED_NOT_DELIVERABLE",
    };
    const reuseOnlyBlocked = {
      ...makeAsset(92),
      id: "66666666-6666-4666-8666-000000000092",
      title: "仅禁复用资产",
      asset_kind: "video_clip",
      downloadable: true,
      reusable: false,
    };
    const downloadBlocked409 = {
      ...makeAsset(93),
      id: "66666666-6666-4666-8666-000000000093",
      title: "后端409拦截资产",
      asset_kind: "final_video",
      downloadable: true,
      reusable: true,
    };

    server.use(
      http.get("/api/v1/studio/media-assets", () =>
        HttpResponse.json({
          items: [waivedItem, reuseOnlyBlocked, downloadBlocked409],
          next_cursor: null,
          has_more: false,
        }),
      ),
      http.get("/api/v1/studio/media-assets/:assetId", ({ params }) => {
        const match = [waivedItem, reuseOnlyBlocked, downloadBlocked409].find(
          (i) => i.id === params.assetId,
        );
        return HttpResponse.json({
          ...(match ?? waivedItem),
          content_hash: "a".repeat(64),
          known_unknowns: [],
        });
      }),
      http.post("/api/v1/auth/resource-tickets", async ({ request }) => {
        const body = (await request.json()) as { resource_path: string };
        return HttpResponse.json({ resource_path: body.resource_path, expires_in_seconds: 120 });
      }),
      http.get("/api/v1/media-assets/:assetId/file", () =>
        HttpResponse.json(
          {
            type: "/problems/artifact-waived",
            title: "Not deliverable",
            status: 409,
            detail: "Waived",
            code: "ARTIFACT_WAIVED_NOT_DELIVERABLE",
            request_id: "req-409-dl",
          },
          { status: 409, headers: { "Content-Type": "application/problem+json" } },
        ),
      ),
      http.post("/api/v1/studio/media-assets/:assetId/reuse", () =>
        HttpResponse.json(
          {
            type: "/problems/artifact-waived",
            title: "Not deliverable",
            status: 409,
            detail: "Waived",
            code: "ARTIFACT_WAIVED_NOT_DELIVERABLE",
            request_id: "req-409-reuse",
          },
          { status: 409, headers: { "Content-Type": "application/problem+json" } },
        ),
      ),
    );

    const anchorClick = vi.spyOn(HTMLAnchorElement.prototype, "click").mockImplementation(() => {});
    const user = userEvent.setup();
    renderAssets(["/assets"], "zh-CN");

    const cards = await screen.findAllByTestId("asset-card");
    expect(cards).toHaveLength(3);

    // Card 0: both disabled + reason visible on card
    expect(within(cards[0]).getByRole("button", { name: "下载" })).toBeDisabled();
    expect(within(cards[0]).getByRole("button", { name: "复用到新项目" })).toBeDisabled();
    expect(cards[0].textContent).toMatch(/免扣|冻结|未通过交付校验/);

    // Card 1: only reuse disabled + reason visible
    expect(within(cards[1]).getByRole("button", { name: "下载" })).not.toBeDisabled();
    expect(within(cards[1]).getByRole("button", { name: "复用到新项目" })).toBeDisabled();
    expect(within(cards[1]).getByText(/暂不支持复用到新项目/)).toBeInTheDocument();

    // Open drawer for waived card -> buttons disabled
    await user.click(within(cards[0]).getByRole("button", { name: "免扣冻结成片" }));
    const drawer = await screen.findByRole("dialog", { name: "资产详情" });
    expect(within(drawer).getByRole("button", { name: "下载" })).toBeDisabled();
    expect(within(drawer).getByRole("button", { name: "复用到新项目" })).toBeDisabled();
    await user.keyboard("{Escape}");

    // Card 2: enabled locally, backend returns 409 -> friendly alert and no anchor click
    await user.click(within(cards[2]).getByRole("button", { name: "下载" }));
    const alert = await screen.findByRole("alert");
    expect(alert).toHaveTextContent(/未通过交付校验|免扣|冻结/);
    expect(anchorClick).not.toHaveBeenCalled();

    // Reuse dialog 409 shows friendly error
    await user.click(within(cards[2]).getByRole("button", { name: "复用到新项目" }));
    const reuseDialog = await screen.findByRole("dialog", { name: "基于此资产创建新项目" });
    await user.click(within(reuseDialog).getByRole("button", { name: "创建并进入项目" }));
    expect(await within(reuseDialog).findByRole("alert")).toHaveTextContent(/未通过交付校验/);

    anchorClick.mockRestore();
  });

  it("maps all backend asset_kind values accurately (never falling back to '全部') and loads more cards past 24 (INFO-05)", async () => {
    const kinds = [
      "final_video",
      "video_clip",
      "keyframe_image",
      "thumbnail_image",
      "voiceover_audio",
      "subtitle_track",
      "mystery_kind",
    ];
    const kindItems = kinds.map((kind, i) => ({
      ...makeAsset(i + 1),
      id: `66666666-6666-4666-8666-${String(i + 200).padStart(12, "0")}`,
      title: `类型测试-${kind}`,
      asset_kind: kind,
    }));
    const seenKindQueries: Array<string | null> = [];

    server.use(
      http.get("/api/v1/studio/media-assets", ({ request }) => {
        const url = new URL(request.url);
        seenKindQueries.push(url.searchParams.get("asset_kind"));
        const cursor = url.searchParams.get("cursor");
        if (cursor === "page-2") {
          return HttpResponse.json({
            items: Array.from({ length: 24 }, (_, i) => makeAsset(25 + i)),
            next_cursor: "page-3",
            has_more: true,
          });
        }
        if (cursor === "page-3") {
          return HttpResponse.json({
            items: Array.from({ length: 24 }, (_, i) => makeAsset(49 + i)),
            next_cursor: null,
            has_more: false,
          });
        }
        return HttpResponse.json({
          items: Array.from({ length: 24 }, (_, i) =>
            i < kindItems.length ? kindItems[i] : makeAsset(i + 1),
          ),
          next_cursor: "page-2",
          has_more: true,
        });
      }),
      http.get("/api/v1/studio/media-assets/:assetId", ({ params }) => {
        const found = kindItems.find((i) => i.id === params.assetId) ?? makeAsset(1);
        return HttpResponse.json({ ...found, content_hash: "b".repeat(64), known_unknowns: [] });
      }),
    );

    const user = userEvent.setup();
    renderAssets(["/assets"], "zh-CN");

    expect(await screen.findByText("类型测试-final_video")).toBeInTheDocument();
    const cards = screen.getAllByTestId("asset-card");
    expect(cards).toHaveLength(24);
    expect(cards[0]).toHaveTextContent("成片");
    expect(cards[1]).toHaveTextContent("片段");
    expect(cards[2]).toHaveTextContent("图片");
    expect(cards[3]).toHaveTextContent("图片");
    expect(cards[4]).toHaveTextContent("配音");
    expect(cards[5]).toHaveTextContent("字幕");
    expect(cards[6]).not.toHaveTextContent("全部");

    // Drawer badge for final_video & mystery_kind never displays "全部"
    await user.click(within(cards[0]).getByRole("button", { name: "类型测试-final_video" }));
    const drawer = await screen.findByRole("dialog", { name: "资产详情" });
    expect(within(drawer).getByText("成片")).toBeInTheDocument();
    expect(within(drawer).queryByText("全部")).not.toBeInTheDocument();
    await user.keyboard("{Escape}");

    await user.click(within(cards[6]).getByRole("button", { name: "类型测试-mystery_kind" }));
    const drawer2 = await screen.findByRole("dialog", { name: "资产详情" });
    expect(within(drawer2).queryByText("全部")).not.toBeInTheDocument();
    await user.keyboard("{Escape}");

    // Clicking "加载更多" increases DOM cards from 24 -> 48
    await user.click(screen.getByRole("button", { name: "加载更多" }));
    await waitFor(() => expect(screen.getByText("演示资产 25")).toBeInTheDocument());
    expect(screen.getAllByTestId("asset-card").length).toBeGreaterThan(24);
    expect(screen.getByText(/已加载 48 项资产/)).toBeInTheDocument();

    // Clicking "加载更多" again loads 72 total (virtualization keeps DOM bounded)
    await user.click(screen.getByRole("button", { name: "加载更多" }));
    await waitFor(() => expect(screen.getByText(/已加载 72 项资产/)).toBeInTheDocument());

    // Clicking "片段" tab sends canonical backend enum value "video_clip"
    await user.click(screen.getByRole("tab", { name: "片段" }));
    await waitFor(() => expect(seenKindQueries).toContain("video_clip"));
  });

  it("distinguishes pending review, waived/frozen, unknown block reasons, and approved final badges in zh-CN & en-US (F-ACC-R2-003)", async () => {
    const items = [
      {
        ...makeAsset(101),
        id: "66666666-6666-4666-8666-000000000101",
        title: "待审核付费成片",
        asset_kind: "final_video",
        downloadable: false,
        download_block_reason: "MEDIA_ASSET_REVIEW_NOT_PASSED",
        reusable: false,
        reuse_block_reason: "MEDIA_ASSET_REVIEW_NOT_PASSED",
      },
      {
        ...makeAsset(102),
        id: "66666666-6666-4666-8666-000000000102",
        title: "免扣冻结测试成片",
        asset_kind: "final_video",
        downloadable: false,
        download_block_reason: "ARTIFACT_WAIVED_NOT_DELIVERABLE",
        reusable: false,
        reuse_block_reason: "ARTIFACT_WAIVED_NOT_DELIVERABLE",
      },
      {
        ...makeAsset(103),
        id: "66666666-6666-4666-8666-000000000103",
        title: "未知原因拦截成片",
        asset_kind: "final_video",
        downloadable: false,
        download_block_reason: "SOME_INTERNAL_REASON_XYZ",
        reusable: false,
        reuse_block_reason: "SOME_INTERNAL_REASON_XYZ",
      },
      {
        ...makeAsset(104),
        id: "66666666-6666-4666-8666-000000000104",
        title: "已批准成片",
        asset_kind: "final_video",
        downloadable: true,
        download_block_reason: null,
        reusable: true,
        reuse_block_reason: null,
      },
    ];

    server.use(
      http.get("/api/v1/studio/media-assets", () =>
        HttpResponse.json({ items, next_cursor: null, has_more: false }),
      ),
      http.get("/api/v1/studio/media-assets/:assetId", ({ params }) => {
        const match = items.find((i) => i.id === params.assetId) ?? items[0];
        return HttpResponse.json({
          ...match,
          content_hash: "c".repeat(64),
          known_unknowns: [],
        });
      }),
    );

    const user = userEvent.setup();
    const { unmount } = renderAssets(["/assets"], "zh-CN");
    const cardsZh = await screen.findAllByTestId("asset-card");
    expect(cardsZh).toHaveLength(4);

    // Pending review card: pending badge & approve hint, NEVER waived/frozen or passed checkmark.
    expect(cardsZh[0]).toHaveTextContent("待审核");
    expect(cardsZh[0]).toHaveTextContent(/批准成片/);
    expect(cardsZh[0]).not.toHaveTextContent(/免扣|冻结/);
    expect(cardsZh[0].querySelector(".bg-primary-soft svg.lucide-check")).toBeNull();

    // Waived card: waived/frozen copy, blocked risk badge (no checkmark).
    expect(cardsZh[1]).toHaveTextContent(/免扣或冻结/);
    expect(cardsZh[1].querySelector("svg.lucide-check")).toBeNull();

    // Unknown reason card: generic copy, NEVER leaks internal code or waived/frozen wording.
    expect(cardsZh[2]).not.toHaveTextContent("SOME_INTERNAL_REASON_XYZ");
    expect(cardsZh[2]).not.toHaveTextContent(/免扣|冻结/);
    expect(cardsZh[2].querySelector("svg.lucide-check")).toBeNull();

    // Approved card: keeps passed checkmark badge.
    expect(cardsZh[3].querySelector("svg.lucide-check")).not.toBeNull();

    // Open drawer for pending review asset: shows pending review badge & hint (not auto-saved passed badge).
    await user.click(within(cardsZh[0]).getByRole("button", { name: "待审核付费成片" }));
    const drawerZh = await screen.findByRole("dialog", { name: "资产详情" });
    expect(drawerZh).toHaveTextContent("待审核");
    expect(drawerZh).toHaveTextContent(/批准成片/);
    expect(drawerZh).not.toHaveTextContent(/免扣|冻结/);
    expect(drawerZh).not.toHaveTextContent("已自动存入资产库");
    unmount();

    // en-US verification
    renderAssets(["/assets"], "en-US");
    const cardsEn = await screen.findAllByTestId("asset-card");
    expect(cardsEn[0]).toHaveTextContent("Pending review");
    expect(cardsEn[0]).toHaveTextContent(/approve the final video/i);
    expect(cardsEn[0]).not.toHaveTextContent(/waived|frozen/i);
    expect(cardsEn[1]).toHaveTextContent(/waived or frozen/i);
    expect(cardsEn[2]).not.toHaveTextContent("SOME_INTERNAL_REASON_XYZ");
    expect(cardsEn[2]).not.toHaveTextContent(/waived|frozen/i);
  });
});
