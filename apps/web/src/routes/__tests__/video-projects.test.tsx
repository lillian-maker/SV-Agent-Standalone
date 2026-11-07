import { render, screen } from "@testing-library/react";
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

describe("video projects workspace", () => {
  it("lists the six scenes and existing projects", async () => {
    server.use(
      http.get("/api/v1/video-projects", () =>
        HttpResponse.json([project()]),
      ),
    );

    render(<TestApp initialEntries={["/video-projects"]} />);

    expect(
      await screen.findByRole("heading", { name: "视频创作场景" }),
    ).toBeVisible();
    for (const label of [
      "商品直拍",
      "品牌宣传片",
      "网红二创",
      "实拍素材生成",
      "品牌VLOG",
      "快速模式",
    ]) {
      expect(screen.getByRole("heading", { name: label })).toBeVisible();
    }
    expect(await screen.findByText("Bottle warmer launch")).toBeVisible();
    expect(screen.getByText("进行中")).toBeVisible();
  });

  it("loads verified and system TTS voices", async () => {
    server.use(
      http.get("/api/v1/video-projects", () => HttpResponse.json([])),
      http.get("/api/v1/settings/providers/tencent_mps/voices", () =>
        HttpResponse.json({
          verified_voice_id: "5mZxJZhSmJTjL7GoYfYI",
          warning:
            "System voices may belong to other engines. Prefer the verified voice.",
          voices: [
            {
              voice_id: "5mZxJZhSmJTjL7GoYfYI",
              name: "TTS-L1 default (verified)",
              category: "default",
              gender: null,
              languages: [],
              compatible: true,
            },
            {
              voice_id: "s1_test_voice",
              name: "Test voice",
              category: "system",
              gender: "female",
              languages: ["zh"],
              compatible: null,
            },
          ],
        }),
      ),
    );

    const user = userEvent.setup();
    render(<TestApp initialEntries={["/video-projects"]} />);

    await user.click(
      await screen.findByRole("button", { name: "查询音色" }),
    );

    expect(
      await screen.findByText(/System voices may belong/),
    ).toBeVisible();
    expect(
      document.querySelector('option[value="s1_test_voice"]'),
    ).not.toBeNull();
  });

  it("creates a project and opens its workspace", async () => {
    const created = project({
      id: "project-2",
      title: "New project",
      current_step_index: 0,
    });
    server.use(
      http.get("/api/v1/video-projects", () => HttpResponse.json([])),
      http.post("/api/v1/video-projects", () => HttpResponse.json(created)),
      http.get("/api/v1/video-projects/project-2", () =>
        HttpResponse.json(created),
      ),
    );

    const user = userEvent.setup();
    render(<TestApp initialEntries={["/video-projects"]} />);

    await user.type(screen.getByLabelText("项目标题"), "New project");
    await user.click(screen.getByRole("button", { name: "创建项目" }));

    expect(
      await screen.findByRole("heading", { name: "New project" }),
    ).toBeVisible();
    expect(
      screen.getByRole("heading", { name: "生成内容策略" }),
    ).toBeVisible();
  });
});
