import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import axe from "axe-core";
import { http, HttpResponse } from "msw";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { I18nProvider } from "../../../../i18n/I18nContext";
import { resetStudioMockState } from "../../../../mocks/handlers";
import { server } from "../../../../mocks/server";
import { resetProjectListScrollForTests } from "../listState";
import { ProjectListPage } from "../ProjectListPage";

function renderList(initialEntry = "/projects") {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={client}>
      <I18nProvider initialLocale="zh-CN">
        <MemoryRouter initialEntries={[initialEntry]}>
          <Routes>
            <Route path="/projects" element={<ProjectListPage />} />
            <Route path="/projects/:projectId" element={<div>workspace-page</div>} />
            <Route path="/create" element={<div>create-page</div>} />
          </Routes>
        </MemoryRouter>
      </I18nProvider>
    </QueryClientProvider>,
  );
}

describe("ProjectListPage", () => {
  beforeEach(() => {
    resetStudioMockState({ signedIn: true });
    resetProjectListScrollForTests();
  });

  it("renders product_title, fast_mode, is_archived separation, and passes axe", async () => {
    const user = userEvent.setup();
    const { container } = renderList();

    await waitFor(() => {
      expect(screen.getByText("Northwind 便携恒温随行杯 15秒竖版")).toBeInTheDocument();
    });
    // Archived item hidden by default
    expect(screen.queryByText("Northwind 随行杯 冬季归档成片")).not.toBeInTheDocument();
    expect(screen.getAllByText("快速模式").length).toBeGreaterThan(0);
    expect(screen.getAllByText(/Northwind 便携恒温随行杯（SKU-DEMO-MUG-01）/).length).toBeGreaterThan(0);

    // Toggle include_archived
    await user.click(screen.getByRole("checkbox", { name: "显示已归档" }));
    await waitFor(() => {
      expect(screen.getByText("Northwind 随行杯 冬季归档成片")).toBeInTheDocument();
    });
    const archivedCard = screen.getByTestId("project-card-22222222-2222-4222-8222-222222222206");
    expect(archivedCard).toHaveAttribute("data-archived", "true");
    expect(screen.getByText("已归档")).toBeInTheDocument();

    const axeRes = await axe.run(container);
    expect(axeRes.violations).toEqual([]);
  });

  it("deduplicates concurrent newly-inserted projects across cursor pages", async () => {
    const user = userEvent.setup();
    const page1 = {
      items: [
        {
          id: "p1",
          title: "项目一",
          status: "completed",
          thumbnail_url: null,
          target_duration_seconds: 15,
          aspect_ratio: "9:16",
          shot_count: 5,
          completed_shot_count: 5,
          credits_used: 520,
          provisional: true,
          product_title: "商品A",
          fast_mode: false,
          is_archived: false,
          updated_at: "2026-12-27T08:03:00Z",
        },
        {
          id: "p2",
          title: "项目二",
          status: "running",
          thumbnail_url: null,
          target_duration_seconds: 15,
          aspect_ratio: "9:16",
          shot_count: 4,
          completed_shot_count: 2,
          credits_used: 200,
          provisional: true,
          product_title: null,
          fast_mode: true,
          is_archived: false,
          updated_at: "2026-12-27T08:02:00Z",
        },
      ],
      next_cursor: "cur-2",
      has_more: true,
    };
    const page2 = {
      items: [
        // Simulate overlap caused by a concurrent insert shifting the cursor window
        page1.items[1],
        {
          id: "p3",
          title: "项目三",
          status: "failed",
          thumbnail_url: null,
          target_duration_seconds: 15,
          aspect_ratio: "1:1",
          shot_count: 3,
          completed_shot_count: 1,
          credits_used: 100,
          provisional: true,
          product_title: "商品B",
          fast_mode: false,
          is_archived: false,
          updated_at: "2026-12-27T08:01:00Z",
        },
      ],
      next_cursor: null,
      has_more: false,
    };

    server.use(
      http.get("/api/v1/studio/video-projects", ({ request }) => {
        const cur = new URL(request.url).searchParams.get("cursor");
        return HttpResponse.json(cur === "cur-2" ? page2 : page1);
      }),
    );

    renderList();
    await waitFor(() => expect(screen.getByText("项目一")).toBeInTheDocument());
    await user.click(screen.getByRole("button", { name: "加载更多" }));

    await waitFor(() => expect(screen.getByText("项目三")).toBeInTheDocument());
    expect(screen.getAllByTestId(/^project-card-/)).toHaveLength(3);
    expect(screen.getAllByText("项目二")).toHaveLength(1);
    expect(screen.getByText("部分失败")).toBeInTheDocument();
  });

  it("handles archive/unarchive, empty, error, and 403 states", async () => {
    const user = userEvent.setup();
    let archiveCalled = false;
    server.use(
      http.post("/api/v1/video-projects/:id/archive", () => {
        archiveCalled = true;
        return HttpResponse.json({ is_archived: true });
      }),
    );
    const { unmount } = renderList();
    await waitFor(() => expect(screen.getByText("Northwind 便携恒温随行杯 15秒竖版")).toBeInTheDocument());
    await user.click(screen.getAllByRole("button", { name: "归档" })[0]);
    await waitFor(() => expect(archiveCalled).toBe(true));
    unmount();

    // Empty state
    server.use(
      http.get("/api/v1/studio/video-projects", () =>
        HttpResponse.json({ items: [], next_cursor: null, has_more: false }),
      ),
    );
    const emptyRes = renderList();
    await waitFor(() => expect(screen.getByText("还没有视频项目")).toBeInTheDocument());
    emptyRes.unmount();

    // Error state
    server.use(
      http.get("/api/v1/studio/video-projects", () =>
        HttpResponse.json({ code: "INTERNAL_ERROR", detail: "DB down" }, { status: 500 }),
      ),
    );
    const errRes = renderList();
    await waitFor(() => expect(screen.getByTestId("projects-error-banner")).toBeInTheDocument());
    errRes.unmount();

    // 403 state
    server.use(
      http.get("/api/v1/studio/video-projects", () =>
        HttpResponse.json({ code: "ACCOUNT_FORBIDDEN", detail: "No access" }, { status: 403 }),
      ),
    );
    renderList();
    await waitFor(() => expect(screen.getByText("当前团队无权查看视频项目")).toBeInTheDocument());
  });

  it("restores filters from URL query params when returning from workspace", async () => {
    const scrollSpy = vi.spyOn(window, "scrollTo").mockImplementation(() => {});
    try {
      renderList("/projects?status=completed&archived=1");
      await waitFor(() => {
        expect(screen.getByText("Northwind 随行杯 冬季归档成片")).toBeInTheDocument();
      });
      expect(screen.queryByText("Northwind 随行杯 快速草稿 30秒")).not.toBeInTheDocument();
    } finally {
      scrollSpy.mockRestore();
    }
  });
});
