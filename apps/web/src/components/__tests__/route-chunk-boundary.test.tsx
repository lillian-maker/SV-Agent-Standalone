import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { lazy } from "react";
import { describe, expect, it, vi } from "vitest";

import { RouteChunkBoundary } from "../RouteChunkBoundary";

describe("RouteChunkBoundary", () => {
  it("renders Chinese loading status while a lazy route chunk is pending", () => {
    const PendingComponent = lazy(
      () => new Promise<{ default: () => null }>(() => {}),
    );

    render(
      <RouteChunkBoundary resetKey="/pending">
        <PendingComponent />
      </RouteChunkBoundary>,
    );

    expect(screen.getByRole("status")).toHaveTextContent("正在加载页面…");
  });

  it("shows update refresh prompt and reloads when a stale chunk returns 404 / ChunkLoadError", async () => {
    const errorSpy = vi.spyOn(console, "error").mockImplementation(() => {});
    const onReload = vi.fn();
    const BrokenComponent = lazy(() =>
      Promise.reject(new Error("ChunkLoadError: failed to fetch dynamically imported module")),
    );

    const user = userEvent.setup();
    render(
      <RouteChunkBoundary resetKey="/broken-chunk" onReload={onReload}>
        <BrokenComponent />
      </RouteChunkBoundary>,
    );

    expect(await screen.findByRole("alert")).toHaveTextContent("页面已更新，请刷新");
    await user.click(screen.getByRole("button", { name: "刷新页面" }));
    expect(onReload).toHaveBeenCalledTimes(1);
    errorSpy.mockRestore();
  });

  it("renders generic ErrorBoundary recovery UI for non-chunk render failures", async () => {
    const errorSpy = vi.spyOn(console, "error").mockImplementation(() => {});
    const FailingComponent = lazy(() =>
      Promise.reject(new Error("Unexpected render boom")),
    );

    render(
      <RouteChunkBoundary resetKey="/broken-generic">
        <FailingComponent />
      </RouteChunkBoundary>,
    );

    expect(await screen.findByRole("alert")).toHaveTextContent("页面发生意外错误");
    expect(screen.getByRole("button", { name: "重试当前视图" })).toBeInTheDocument();
    errorSpy.mockRestore();
  });
});
