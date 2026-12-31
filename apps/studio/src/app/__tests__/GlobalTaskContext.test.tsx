import { act, render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import type { ProjectStreamEvent } from "../../api/types";
import type { UseProjectEventStreamOptions } from "../../features/events/useProjectEventStream";
import { GlobalTaskProvider } from "../GlobalTaskContext";
import { useGlobalTasks } from "../useGlobalTasks";

let capturedOnEvent: ((event: ProjectStreamEvent) => void) | undefined;

vi.mock("../../features/events/useProjectEventStream", () => ({
  useProjectEventStream: (opts: UseProjectEventStreamOptions) => {
    capturedOnEvent = opts.onEvent;
    return {
      status: opts.enabled ? "connected" : "idle",
      events: [],
      lastSequence: 0,
      errorCode: null,
    };
  },
}));

function Consumer() {
  const { tasks, trackProject } = useGlobalTasks();
  const task = tasks[0];
  return (
    <div>
      <button type="button" onClick={() => trackProject({ projectId: "proj-1", title: "测试项目" })}>
        track
      </button>
      {task ? (
        <div data-testid="task-state">
          <span data-testid="status">{task.status}</span>
          <span data-testid="progress">{task.progress ?? "none"}</span>
          <span data-testid="summary">{task.summary}</span>
        </div>
      ) : null}
    </div>
  );
}

function makeEvent(event_type: string, payload: Record<string, unknown>, sequence = 1): ProjectStreamEvent {
  return {
    sequence,
    event_type,
    project_id: "proj-1",
    occurred_at: "2026-12-31T00:00:00Z",
    payload,
  };
}

describe("GlobalTaskProvider SSE contract mapping", () => {
  it("maps shot.progress, shot.reconcile_required, shot.failed, assembly.failed, project.cancelled, and project.completed per event-stream-contract.md", () => {
    capturedOnEvent = undefined;
    render(
      <GlobalTaskProvider>
        <Consumer />
      </GlobalTaskProvider>,
    );

    act(() => {
      screen.getByRole("button", { name: "track" }).click();
    });
    expect(screen.getByTestId("status")).toHaveTextContent("running");
    expect(screen.getByTestId("summary")).toHaveTextContent("测试项目");

    act(() => {
      capturedOnEvent?.(makeEvent("shot.progress", { progress_percent: 42, stage: "rendering" }, 1));
    });
    expect(screen.getByTestId("status")).toHaveTextContent("running");
    expect(screen.getByTestId("progress")).toHaveTextContent("42");

    act(() => {
      capturedOnEvent?.(
        makeEvent(
          "shot.reconcile_required",
          {
            shot_id: "s1",
            version: 1,
            credits_frozen: 20,
            reason_code: "provider_timeout",
            user_message: "需要核对扣点状态",
          },
          2,
        ),
      );
    });
    expect(screen.getByTestId("status")).toHaveTextContent("pending_reconciliation");
    expect(screen.getByTestId("summary")).toHaveTextContent("需要核对扣点状态");

    act(() => {
      capturedOnEvent?.(makeEvent("shot.failed", { user_message: "分镜生成失败", error_code: "SHOT_ERR" }, 3));
    });
    expect(screen.getByTestId("status")).toHaveTextContent("failed");
    expect(screen.getByTestId("summary")).toHaveTextContent("分镜生成失败");

    act(() => {
      capturedOnEvent?.(makeEvent("assembly.failed", { user_message: "成片合成失败" }, 4));
    });
    expect(screen.getByTestId("status")).toHaveTextContent("failed");
    expect(screen.getByTestId("summary")).toHaveTextContent("成片合成失败");

    act(() => {
      capturedOnEvent?.(makeEvent("project.cancelled", {}, 5));
    });
    expect(screen.getByTestId("status")).toHaveTextContent("failed");

    act(() => {
      capturedOnEvent?.(makeEvent("project.completed", {}, 6));
    });
    expect(screen.getByTestId("status")).toHaveTextContent("completed");
    expect(screen.getByTestId("progress")).toHaveTextContent("100");
  });

  it("ignores legacy non-contract field names (progress, message, project.pending_reconciliation)", () => {
    capturedOnEvent = undefined;
    render(
      <GlobalTaskProvider>
        <Consumer />
      </GlobalTaskProvider>,
    );

    act(() => {
      screen.getByRole("button", { name: "track" }).click();
    });
    act(() => {
      capturedOnEvent?.(
        makeEvent(
          "project.pending_reconciliation",
          { progress: 77, message: "legacy-should-ignore" },
          1,
        ),
      );
    });
    expect(screen.getByTestId("status")).toHaveTextContent("running");
    expect(screen.getByTestId("progress")).toHaveTextContent("none");
    expect(screen.getByTestId("summary")).toHaveTextContent("测试项目");
  });
});
