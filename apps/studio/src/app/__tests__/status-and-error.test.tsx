import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import axe from "axe-core";
import { MemoryRouter } from "react-router-dom";
import { describe, expect, it, vi } from "vitest";

import { reportNetworkOffline, reportNetworkOnline, resetNetworkStatusForTests } from "../../api/networkStatus";
import { I18nProvider } from "../../i18n/I18nContext";
import { ErrorBoundary } from "../ErrorBoundary";
import { filterVisibleGlobalTasks } from "../globalTaskFilter";
import { GlobalTaskProvider } from "../GlobalTaskContext";
import { resetNavigationProgressForTests, trackLazyLoad } from "../navigationProgress";
import { NavigationProgressBar } from "../NavigationProgressBar";
import { OfflineBanner } from "../OfflineBanner";
import { ForbiddenPage, NotFoundPage, SessionExpiredPage } from "../StatusPages";
import { useGlobalTasks } from "../useGlobalTasks";

function ThrowOnce({ flag }: { flag: { shouldThrow: boolean } }) {
  if (flag.shouldThrow) {
    throw new Error("boom");
  }
  return <p>ok</p>;
}

function TaskDriver() {
  const { tasks, upsertTask, dismissTask } = useGlobalTasks();
  return (
    <div>
      <button
        type="button"
        onClick={() =>
          upsertTask({
            id: "task-1",
            projectId: "proj-1",
            title: "背景任务",
            summary: "处理中",
            progress: 50,
            status: "running",
          })
        }
      >
        add-task
      </button>
      <button type="button" onClick={() => dismissTask("task-1")}>
        clear-task
      </button>
      <span data-testid="task-count">{tasks.length}</span>
    </div>
  );
}

describe("Status pages, ErrorBoundary, offline banner, and global task store", () => {
  it("renders 404, 403, and session expired pages with zero axe violations", async () => {
    const views = [
      { el: <NotFoundPage />, heading: /404/ },
      { el: <ForbiddenPage />, heading: /403/ },
      { el: <SessionExpiredPage />, heading: /会话已过期/ },
    ];

    for (const view of views) {
      const { container, unmount } = render(
        <I18nProvider>
          <MemoryRouter initialEntries={["/session-expired?return_to=%2Fprojects"]}>
            {view.el}
          </MemoryRouter>
        </I18nProvider>,
      );
      expect(screen.getByRole("heading", { name: view.heading })).toBeVisible();
      const results = await axe.run(container);
      expect(results.violations).toEqual([]);
      unmount();
    }
  });

  it("catches render errors in ErrorBoundary and recovers on retry", async () => {
    const user = userEvent.setup();
    const flag = { shouldThrow: true };
    const origError = console.error;
    console.error = () => {};

    try {
      render(
        <I18nProvider>
          <ErrorBoundary onReset={() => { flag.shouldThrow = false; }}>
            <ThrowOnce flag={flag} />
          </ErrorBoundary>
        </I18nProvider>,
      );
      expect(screen.getByRole("alert")).toBeVisible();
      await user.click(screen.getByRole("button", { name: "重试" }));
      expect(screen.getByText("ok")).toBeVisible();
    } finally {
      console.error = origError;
    }
  });

  it("resets ErrorBoundary automatically when resetKey changes and omits <main> when contained", () => {
    const flag = { shouldThrow: true };
    const origError = console.error;
    console.error = () => {};

    try {
      const { container, rerender } = render(
        <I18nProvider>
          <ErrorBoundary resetKey="/billing" contained>
            <ThrowOnce flag={flag} />
          </ErrorBoundary>
        </I18nProvider>,
      );
      expect(screen.getByRole("alert")).toBeVisible();
      expect(container.querySelector("main")).toBeNull();

      flag.shouldThrow = false;
      rerender(
        <I18nProvider>
          <ErrorBoundary resetKey="/products" contained>
            <ThrowOnce flag={flag} />
          </ErrorBoundary>
        </I18nProvider>,
      );
      expect(screen.queryByRole("alert")).not.toBeInTheDocument();
      expect(screen.getByText("ok")).toBeVisible();
    } finally {
      console.error = origError;
    }
  });

  it("shows accessible OfflineBanner when browser goes offline and hides on reconnect", async () => {
    const origOnLine = Object.getOwnPropertyDescriptor(window.navigator, "onLine");
    Object.defineProperty(window.navigator, "onLine", { configurable: true, value: false });
    try {
      const { container } = render(
        <I18nProvider>
          <OfflineBanner />
        </I18nProvider>,
      );
      expect(screen.getByRole("alert")).toHaveTextContent("当前网络不可用");
      const results = await axe.run(container);
      expect(results.violations).toEqual([]);

      act(() => {
        Object.defineProperty(window.navigator, "onLine", { configurable: true, value: true });
        window.dispatchEvent(new Event("online"));
      });
      expect(screen.queryByRole("alert")).not.toBeInTheDocument();
    } finally {
      if (origOnLine) {
        Object.defineProperty(window.navigator, "onLine", origOnLine);
      }
      resetNetworkStatusForTests();
    }
  });

  it("shows OfflineBanner on transport failure even when navigator.onLine stays true (INFO-01)", () => {
    const origOnLine = Object.getOwnPropertyDescriptor(window.navigator, "onLine");
    Object.defineProperty(window.navigator, "onLine", { configurable: true, value: true });
    try {
      render(
        <I18nProvider>
          <OfflineBanner />
        </I18nProvider>,
      );
      expect(screen.queryByTestId("offline-banner")).not.toBeInTheDocument();

      act(() => {
        reportNetworkOffline();
      });
      expect(screen.getByTestId("offline-banner")).toHaveTextContent("当前网络不可用");

      act(() => {
        reportNetworkOnline();
      });
      expect(screen.queryByTestId("offline-banner")).not.toBeInTheDocument();
    } finally {
      resetNetworkStatusForTests();
      if (origOnLine) {
        Object.defineProperty(window.navigator, "onLine", origOnLine);
      }
    }
  });

  it("exposes upsertTask and dismissTask via GlobalTaskProvider", async () => {
    const user = userEvent.setup();
    const queryClient = new QueryClient();
    render(
      <QueryClientProvider client={queryClient}>
        <GlobalTaskProvider>
          <TaskDriver />
        </GlobalTaskProvider>
      </QueryClientProvider>,
    );
    expect(screen.getByTestId("task-count")).toHaveTextContent("0");
    await user.click(screen.getByRole("button", { name: "add-task" }));
    expect(screen.getByTestId("task-count")).toHaveTextContent("1");
    await user.click(screen.getByRole("button", { name: "clear-task" }));
    expect(screen.getByTestId("task-count")).toHaveTextContent("0");
  });

  it("filters out background tasks for the project currently open in workspace", () => {
    const tasks = [
      { id: "t1", projectId: "proj-1", title: "A", summary: "A", status: "running" as const },
      { id: "t2", projectId: "proj-2", title: "B", summary: "B", status: "failed" as const },
    ];
    expect(filterVisibleGlobalTasks(tasks, "/projects/proj-1").map((x) => x.id)).toEqual(["t2"]);
    expect(filterVisibleGlobalTasks(tasks, "/assets").map((x) => x.id)).toEqual(["t1", "t2"]);
    expect(filterVisibleGlobalTasks(tasks, "/projects").map((x) => x.id)).toEqual(["t1", "t2"]);
  });

  it("shows indeterminate NavigationProgressBar after 180ms delay and hides once chunk resolves", async () => {
    vi.useFakeTimers();
    resetNavigationProgressForTests();
    try {
      render(
        <I18nProvider>
          <NavigationProgressBar />
        </I18nProvider>,
      );
      expect(screen.queryByTestId("studio-nav-progress")).not.toBeInTheDocument();

      let resolveChunk!: () => void;
      const pending = new Promise<void>((resolve) => {
        resolveChunk = resolve;
      });
      const tracked = trackLazyLoad(pending);

      act(() => {
        vi.advanceTimersByTime(100);
      });
      expect(screen.queryByTestId("studio-nav-progress")).not.toBeInTheDocument();

      act(() => {
        vi.advanceTimersByTime(100);
      });
      const bar = screen.getByTestId("studio-nav-progress");
      expect(bar).toHaveAttribute("role", "progressbar");
      expect(bar).not.toHaveAttribute("aria-valuenow");

      await act(async () => {
        resolveChunk();
        await tracked;
      });
      expect(screen.queryByTestId("studio-nav-progress")).not.toBeInTheDocument();
    } finally {
      resetNavigationProgressForTests();
      vi.useRealTimers();
    }
  });
});
