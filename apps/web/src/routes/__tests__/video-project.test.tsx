import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { http, HttpResponse } from "msw";
import { describe, expect, it } from "vitest";

import type { VideoProject, VideoProjectStep } from "../../api/client";
import { TestApp } from "../../test/TestApp";
import { server } from "../../test/server";

const NOW = "2026-11-07T12:00:00Z";

function step(
  key: string,
  label: string,
  overrides: Partial<VideoProjectStep> = {},
): VideoProjectStep {
  return {
    key,
    label,
    gate_after: null,
    status: "pending",
    output: null,
    error_code: null,
    error_message: null,
    started_at: null,
    finished_at: null,
    ...overrides,
  };
}

function project(overrides: Partial<VideoProject> = {}): VideoProject {
  return {
    id: "project-1",
    scene_key: "product_direct",
    title: "Bottle warmer launch",
    brief: { prompt: "A bottle warmer on a kitchen counter" },
    status: "running",
    current_step_index: 0,
    steps: [
      step("strategy", "生成内容策略"),
      step("scripts", "撰写视频脚本", { gate_after: "script" }),
      step("compliance", "合规检查"),
    ],
    revision: 1,
    created_at: NOW,
    updated_at: NOW,
    ...overrides,
  };
}

describe("video project workspace", () => {
  it("runs the next step and renders its output", async () => {
    let runCalls = 0;
    const afterRun = project({
      current_step_index: 1,
      steps: [
        step("strategy", "生成内容策略", {
          status: "completed",
          output: { status: "placeholder", step: "strategy" },
        }),
        step("scripts", "撰写视频脚本", { gate_after: "script" }),
        step("compliance", "合规检查"),
      ],
    });
    server.use(
      http.get("/api/v1/video-projects/project-1", () =>
        HttpResponse.json(project()),
      ),
      http.get("/api/v1/video-projects/project-1/receipts", () =>
        HttpResponse.json([]),
      ),
      http.post("/api/v1/video-projects/project-1/run-next", () => {
        runCalls += 1;
        return HttpResponse.json(afterRun);
      }),
    );

    const user = userEvent.setup();
    render(<TestApp initialEntries={["/video-projects/project-1"]} />);

    await user.click(
      await screen.findByRole("button", { name: "运行下一步" }),
    );

    await waitFor(() => expect(runCalls).toBe(1));
    expect(await screen.findByText("查看输出")).toBeVisible();
    expect(screen.getByRole("button", { name: "运行下一步" })).toBeVisible();
  });

  it("shows gate decisions and resumes after approval", async () => {
    const atGate = project({
      status: "awaiting_approval",
      current_step_index: 1,
      steps: [
        step("strategy", "生成内容策略", { status: "completed" }),
        step("scripts", "撰写视频脚本", {
          gate_after: "script",
          status: "completed",
          output: { script: "draft" },
        }),
        step("compliance", "合规检查"),
      ],
    });
    const afterApproval = project({
      status: "running",
      current_step_index: 2,
      steps: [
        step("strategy", "生成内容策略", { status: "completed" }),
        step("scripts", "撰写视频脚本", {
          gate_after: "script",
          status: "completed",
          output: { gate_decision: "approved" },
        }),
        step("compliance", "合规检查"),
      ],
    });
    server.use(
      http.get("/api/v1/video-projects/project-1", () =>
        HttpResponse.json(atGate),
      ),
      http.get("/api/v1/video-projects/project-1/receipts", () =>
        HttpResponse.json([]),
      ),
      http.post("/api/v1/video-projects/project-1/approve", () =>
        HttpResponse.json(afterApproval),
      ),
    );

    const user = userEvent.setup();
    render(<TestApp initialEntries={["/video-projects/project-1"]} />);

    expect(
      await screen.findByRole("button", { name: "审批通过" }),
    ).toBeVisible();
    expect(screen.getByRole("button", { name: "驳回" })).toBeVisible();

    await user.click(screen.getByRole("button", { name: "审批通过" }));

    expect(
      await screen.findByRole("button", { name: "运行下一步" }),
    ).toBeVisible();
  });

  it("shows provider usage receipts and totals", async () => {
    const completed = project({
      status: "completed",
      current_step_index: 3,
    });
    server.use(
      http.get("/api/v1/video-projects/project-1", () =>
        HttpResponse.json(completed),
      ),
      http.get("/api/v1/video-projects/project-1/receipts", () =>
        HttpResponse.json([
          {
            sequence: 1,
            event_type: "video.project.provider_completed",
            payload: {
              operation: "image",
              provider: "tencent_vod_aigc",
              model: "OG:image2_high",
              units: { images: 1 },
              status: "succeeded",
            },
            created_at: NOW,
          },
          {
            sequence: 2,
            event_type: "video.project.provider_completed",
            payload: {
              operation: "tts",
              provider: "tencent_mps",
              model: "tts-l1-v3",
              units: { characters: 12, seconds: 2.8 },
              status: "succeeded",
            },
            created_at: NOW,
          },
        ]),
      ),
    );

    render(<TestApp initialEntries={["/video-projects/project-1"]} />);

    expect(await screen.findByText("Provider 用量")).toBeVisible();
    expect(
      await screen.findByText("tencent_vod_aigc · OG:image2_high"),
    ).toBeVisible();
    expect(await screen.findByText("characters 12 · seconds 2.8")).toBeVisible();
    expect(screen.getByText("配音字符")).toBeVisible();
    expect(screen.getByText("配音时长")).toBeVisible();
  });
});
