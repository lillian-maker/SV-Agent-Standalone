import { render, screen } from "@testing-library/react";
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

  it("renders ErrorBoundary recovery UI when a lazy route chunk fails to load", async () => {
    const errorSpy = vi.spyOn(console, "error").mockImplementation(() => {});
    const BrokenComponent = lazy(() =>
      Promise.reject(new Error("ChunkLoadError: failed to fetch dynamic module")),
    );

    render(
      <RouteChunkBoundary resetKey="/broken">
        <BrokenComponent />
      </RouteChunkBoundary>,
    );

    expect(await screen.findByRole("alert")).toHaveTextContent("页面发生意外错误");
    expect(screen.getByRole("button", { name: "重试当前视图" })).toBeInTheDocument();
    errorSpy.mockRestore();
  });
});
