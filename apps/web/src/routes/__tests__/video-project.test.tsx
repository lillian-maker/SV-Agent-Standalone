import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { http, HttpResponse } from "msw";
import { beforeEach, describe, expect, it } from "vitest";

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
    assets: [],
    ...overrides,
  };
}

beforeEach(() => {
  server.use(
    http.get("/api/desktop/v1/video-projects/project-1/budget", () =>
      HttpResponse.json({
        usage: {
          images: 1,
          video_seconds: 4,
          tts_characters: 20,
          paid_submits: 2,
        },
        limits: {
          images: 4,
          video_seconds: 30,
          tts_characters: 2000,
          paid_submits: 6,
        },
        remaining: {
          images: 3,
          video_seconds: 26,
          tts_characters: 1980,
          paid_submits: 4,
        },
        exhausted: false,
      }),
    ),
    http.get("/api/desktop/v1/video-scenes", () =>
      HttpResponse.json([
        {
          key: "product_direct",
          code: "S1",
          label: "商品直拍",
          description: "",
          inputs: [],
          steps: [
            { key: "strategy", label: "生成内容策略", gate_after: null, provider_kind: "text" },
            { key: "scripts", label: "撰写视频脚本", gate_after: "script", provider_kind: "text" },
            { key: "compliance", label: "合规检查", gate_after: null, provider_kind: "text" },
            { key: "keyframe_images", label: "生成关键帧图像", gate_after: "keyframe", provider_kind: "image" },
            { key: "seedance_clips", label: "生成视频片段", gate_after: "clip", provider_kind: "video" },
            { key: "tts_audio", label: "生成配音音频", gate_after: null, provider_kind: "voice" },
            { key: "assemble_final", label: "合成最终成片", gate_after: "final", provider_kind: null },
          ],
        },
        {
          key: "fast_mode",
          code: "FAST",
          label: "快速模式",
          description: "",
          inputs: [],
          steps: [
            { key: "fast_draft", label: "快速提示词", gate_after: null, provider_kind: "text" },
            { key: "seedance_clips", label: "生成视频片段", gate_after: null, provider_kind: "video" },
            { key: "assemble_final", label: "合成最终成片", gate_after: null, provider_kind: null },
          ],
        },
      ]),
    ),
  );
});

describe("video project workspace", () => {
  it("shows project paid-call usage and limits", async () => {
    server.use(
      http.get("/api/desktop/v1/video-projects/project-1", () =>
        HttpResponse.json(project()),
      ),
      http.get("/api/desktop/v1/video-projects/project-1/receipts", () =>
        HttpResponse.json([]),
      ),
    );

    render(<TestApp initialEntries={["/video-projects/project-1"]} />);

    expect(await screen.findByText("付费提交")).toBeVisible();
    expect(screen.getByText("2 / 6")).toBeVisible();
    expect(screen.getByText("1 / 4")).toBeVisible();
  });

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
      http.get("/api/desktop/v1/video-projects/project-1", () =>
        HttpResponse.json(project()),
      ),
      http.get("/api/desktop/v1/video-projects/project-1/receipts", () =>
        HttpResponse.json([]),
      ),
      http.post("/api/desktop/v1/video-projects/project-1/run-next", () => {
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
    expect(await screen.findByText("查看技术详情")).toBeVisible();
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
      http.get("/api/desktop/v1/video-projects/project-1", () =>
        HttpResponse.json(atGate),
      ),
      http.get("/api/desktop/v1/video-projects/project-1/receipts", () =>
        HttpResponse.json([]),
      ),
      http.post("/api/desktop/v1/video-projects/project-1/approve", () =>
        HttpResponse.json(afterApproval),
      ),
    );

    const user = userEvent.setup();
    render(<TestApp initialEntries={["/video-projects/project-1"]} />);

    expect(
      await screen.findByRole("button", { name: "审批通过" }),
    ).toBeVisible();
    expect(screen.getByRole("button", { name: "退回修改" })).toBeVisible();
    expect(screen.getByRole("button", { name: "终止归档" })).toBeVisible();

    await user.click(screen.getByRole("button", { name: "审批通过" }));

    expect(
      await screen.findByRole("button", { name: "运行下一步" }),
    ).toBeVisible();
  });

  it("does not reject the project when the user declines the confirmation", async () => {
    const decisions: Array<{ decision: unknown }> = [];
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
    server.use(
      http.get("/api/desktop/v1/video-projects/project-1", () =>
        HttpResponse.json(atGate),
      ),
      http.get("/api/desktop/v1/video-projects/project-1/receipts", () =>
        HttpResponse.json([]),
      ),
      http.post(
        "/api/desktop/v1/video-projects/project-1/approve",
        async ({ request }) => {
          decisions.push((await request.json()) as { decision: unknown });
          return HttpResponse.json(atGate);
        },
      ),
    );
    const user = userEvent.setup();
    render(<TestApp initialEntries={["/video-projects/project-1"]} />);

    await user.click(await screen.findByRole("button", { name: "终止归档" }));
    const dialog = await screen.findByRole("dialog");
    expect(dialog).toHaveTextContent(
      "终止归档后项目将变为只读终态且不可恢复，已产生的素材与费用不会退回；后续可复制为新项目。确定终止归档吗？",
    );
    await user.click(dialog.querySelector(".button-secondary") as HTMLButtonElement);

    expect(screen.queryByRole("dialog")).toBeNull();
    expect(decisions).toHaveLength(0);
    expect(
      screen.getByRole("button", { name: "审批通过" }),
    ).toBeVisible();
  });

  it("rejects the project only after the user accepts the confirmation", async () => {
    const decisions: Array<{ decision: unknown }> = [];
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
    server.use(
      http.get("/api/desktop/v1/video-projects/project-1", () =>
        HttpResponse.json(atGate),
      ),
      http.get("/api/desktop/v1/video-projects/project-1/receipts", () =>
        HttpResponse.json([]),
      ),
      http.post(
        "/api/desktop/v1/video-projects/project-1/approve",
        async ({ request }) => {
          decisions.push((await request.json()) as { decision: unknown });
          return HttpResponse.json(project({ status: "failed" }));
        },
      ),
    );
    const user = userEvent.setup();
    render(<TestApp initialEntries={["/video-projects/project-1"]} />);

    await user.click(await screen.findByRole("button", { name: "终止归档" }));
    const dialog = await screen.findByRole("dialog");
    await user.click(dialog.querySelector(".button-danger") as HTMLButtonElement);

    await waitFor(() => expect(decisions).toHaveLength(1));
    expect(decisions[0]).toEqual({ decision: "rejected" });
  });

  it("shows the review gate and records a human decision", async () => {
    const completed = project({
      status: "completed",
      current_step_index: 1,
      steps: [
        step("assemble_final", "合成最终成片", {
          status: "completed",
          gate_after: "final",
          output: {
            data: {
              storage_path: "project-1/final.mp4",
              has_subtitles: true,
              subtitle_cue_count: 2,
              quality: { available: true },
            },
          },
        }),
      ],
    });
    const review = {
      project_id: "project-1",
      scene_key: "product_direct",
      verdict: "pass",
      checks: [
        {
          key: "artifact_present",
          label: "成片存在",
          status: "pass",
          observed: true,
          threshold: true,
          detail: "The assembled artifact is stored.",
        },
      ],
      facts: {
        target_duration_seconds: 4,
        duration_seconds: 4,
        has_audio: true,
        has_subtitles: true,
        subtitle_cue_count: 2,
        audio_truncated: false,
        quality_available: true,
        mean_volume_db: -20,
        max_volume_db: -1,
        silence_seconds: 0.5,
        black_seconds: 0,
        failed_steps: 0,
        receipt_count: 2,
        receipts_redacted: true,
        artifact_present: true,
        artifact_sha256_matches: true,
      },
      human_review: null,
      artifact_present: true,
      subtitle_present: true,
      created_at: NOW,
    };
    server.use(
      http.get("/api/desktop/v1/video-projects/project-1", () =>
        HttpResponse.json(completed),
      ),
      http.get("/api/desktop/v1/video-projects/project-1/receipts", () =>
        HttpResponse.json([]),
      ),
      http.get("/api/desktop/v1/video-projects/project-1/review", () =>
        HttpResponse.json(review),
      ),
      http.post("/api/desktop/v1/video-projects/project-1/review", () =>
        HttpResponse.json({
          ...review,
          human_review: {
            reviewer: "Reviewer",
            decision: "pass",
            notes: "",
            technical_verdict: "pass",
          },
        }),
      ),
    );

    const user = userEvent.setup();
    render(<TestApp initialEntries={["/video-projects/project-1"]} />);

    expect(await screen.findByText("技术检查通过")).toBeVisible();
    expect(screen.getByRole("link", { name: "下载评审包" })).toHaveAttribute(
      "href",
      "/api/v1/video-projects/project-1/review/bundle",
    );

    await user.type(screen.getByLabelText("评审人"), "Reviewer");
    await user.selectOptions(screen.getByLabelText("人工结论"), "pass");
    await user.click(
      screen.getByRole("button", { name: "记录人工结论" }),
    );

    expect(
      await screen.findByText("通过", { selector: "strong" }),
    ).toBeVisible();
  });

  it("disables 通过 when the technical verdict is fail", async () => {
    const completed = project({
      status: "completed",
      current_step_index: 1,
      steps: [
        step("assemble_final", "合成最终成片", {
          status: "completed",
          gate_after: "final",
          output: {
            data: {
              storage_path: "project-1/final.mp4",
              has_subtitles: false,
              subtitle_cue_count: 0,
              quality: { available: true },
            },
          },
        }),
      ],
    });
    const review = {
      project_id: "project-1",
      scene_key: "product_direct",
      verdict: "fail",
      checks: [
        {
          key: "subtitle_present",
          label: "字幕存在",
          status: "fail",
          observed: false,
          threshold: true,
          detail: "The assembled artifact has no subtitles.",
        },
      ],
      facts: {
        target_duration_seconds: 4,
        duration_seconds: 4,
        has_audio: true,
        has_subtitles: false,
        subtitle_cue_count: 0,
        audio_truncated: false,
        quality_available: true,
        mean_volume_db: -20,
        max_volume_db: -1,
        silence_seconds: 0.5,
        black_seconds: 0,
        failed_steps: 0,
        receipt_count: 2,
        receipts_redacted: true,
        artifact_present: true,
        artifact_sha256_matches: true,
      },
      human_review: null,
      artifact_present: true,
      subtitle_present: false,
      created_at: NOW,
    };
    server.use(
      http.get("/api/desktop/v1/video-projects/project-1", () =>
        HttpResponse.json(completed),
      ),
      http.get("/api/desktop/v1/video-projects/project-1/receipts", () =>
        HttpResponse.json([]),
      ),
      http.get("/api/desktop/v1/video-projects/project-1/review", () =>
        HttpResponse.json(review),
      ),
    );

    render(<TestApp initialEntries={["/video-projects/project-1"]} />);

    expect(await screen.findByText("技术检查失败")).toBeVisible();
    expect(screen.getByRole("option", { name: "通过" })).toBeDisabled();
    expect(screen.getByRole("option", { name: "需要修改" })).toBeEnabled();
    expect(screen.getByRole("option", { name: "拒绝" })).toBeEnabled();
    expect(screen.getByText("技术检查未通过，不能选择通过")).toBeVisible();
  });

  it("blocks S3 analysis until the source video is uploaded", async () => {
    let hasAsset = false;
    const remixProject = () =>
      project({
        scene_key: "influencer_remix",
        status: "running",
        current_step_index: 0,
        steps: [step("video_analysis", "视频分析")],
        assets: hasAsset
          ? [
              {
                id: "asset-1",
                kind: "source_video",
                sha256: "a".repeat(64),
                mime_type: "video/mp4",
                size_bytes: 1024,
                duration_seconds: 3.2,
                width: 720,
                height: 1280,
                video_codec: "h264",
                has_audio: true,
                created_at: NOW,
              },
            ]
          : [],
      });
    server.use(
      http.get("/api/desktop/v1/video-projects/project-1", () =>
        HttpResponse.json(remixProject()),
      ),
      http.get("/api/desktop/v1/video-projects/project-1/receipts", () =>
        HttpResponse.json([]),
      ),
      http.post("/api/desktop/v1/video-projects/project-1/assets", () => {
        hasAsset = true;
        return HttpResponse.json(remixProject().assets[0], { status: 201 });
      }),
    );

    const user = userEvent.setup();
    render(<TestApp initialEntries={["/video-projects/project-1"]} />);

    expect(
      await screen.findByText(/当前步骤需要先上传源视频/),
    ).toBeVisible();
    expect(screen.getByRole("button", { name: "运行下一步" })).toBeDisabled();

    const file = new File(["video"], "source.mp4", { type: "video/mp4" });
    await user.upload(screen.getByLabelText("上传源视频"), file);
    await user.click(screen.getByRole("button", { name: "上传素材" }));

    await waitFor(() =>
      expect(screen.getByText(/720×1280/)).toBeVisible(),
    );
  });

  it("shows provider usage receipts and totals", async () => {
    const completed = project({
      status: "completed",
      current_step_index: 3,
    });
    server.use(
      http.get("/api/desktop/v1/video-projects/project-1", () =>
        HttpResponse.json(completed),
      ),
      http.get("/api/desktop/v1/video-projects/project-1/receipts", () =>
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
              resumed: true,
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
              cost_basis: "unpriced",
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
    expect(
      await screen.findByText(
        (_, element) => element?.textContent === "字符 12 · 秒 2.8",
      ),
    ).toBeVisible();
    expect(screen.getByText("配音字符")).toBeVisible();
    expect(screen.getByText("配音时长")).toBeVisible();
    expect(screen.getAllByText("成功")).toHaveLength(2);
    expect(screen.getByText("已恢复")).toBeVisible();
    expect(screen.getByText("未计价")).toBeVisible();
  });

  it("auto-advances consecutive non-gate steps until reaching a gate", async () => {
    let runCalls = 0;
    const states = [
      project({
        current_step_index: 1,
        steps: [
          step("strategy", "生成内容策略", { status: "completed" }),
          step("scripts", "撰写视频脚本", { gate_after: "script" }),
          step("compliance", "合规检查"),
        ],
      }),
      project({
        status: "awaiting_approval",
        current_step_index: 1,
        steps: [
          step("strategy", "生成内容策略", { status: "completed" }),
          step("scripts", "撰写视频脚本", {
            gate_after: "script",
            status: "completed",
          }),
          step("compliance", "合规检查"),
        ],
      }),
    ];
    server.use(
      http.get("/api/desktop/v1/video-projects/project-1", () =>
        HttpResponse.json(project()),
      ),
      http.get("/api/desktop/v1/video-projects/project-1/receipts", () =>
        HttpResponse.json([]),
      ),
      http.post("/api/desktop/v1/video-projects/project-1/run-next", () => {
        const nextState = states[Math.min(runCalls, states.length - 1)]!;
        runCalls += 1;
        return HttpResponse.json(nextState);
      }),
    );

    const user = userEvent.setup();
    render(<TestApp initialEntries={["/video-projects/project-1"]} />);

    await user.click(
      await screen.findByRole("button", { name: "连续运行至下一个 Gate" }),
    );

    await waitFor(() => expect(runCalls).toBe(2));
    expect(
      await screen.findByRole("button", { name: "审批通过" }),
    ).toBeVisible();
  });

  it("uploads required S3 source video and immediately starts analysis", async () => {
    let uploaded = false;
    let runCalls = 0;
    const baseRemix = () =>
      project({
        scene_key: "influencer_remix",
        status: "running",
        current_step_index: 0,
        steps: [
          step(
            "video_analysis",
            "视频分析",
            runCalls > 0 ? { status: "completed" } : {},
          ),
        ],
        assets: uploaded
          ? [
              {
                id: "asset-1",
                kind: "source_video",
                sha256: "b".repeat(64),
                mime_type: "video/mp4",
                size_bytes: 2048,
                duration_seconds: 4.0,
                width: 720,
                height: 1280,
                video_codec: "h264",
                has_audio: true,
                created_at: NOW,
              },
            ]
          : [],
      });
    server.use(
      http.get("/api/desktop/v1/video-projects/project-1", () =>
        HttpResponse.json(baseRemix()),
      ),
      http.get("/api/desktop/v1/video-projects/project-1/receipts", () =>
        HttpResponse.json([]),
      ),
      http.post("/api/desktop/v1/video-projects/project-1/assets", () => {
        uploaded = true;
        return HttpResponse.json(baseRemix().assets[0], { status: 201 });
      }),
      http.post("/api/desktop/v1/video-projects/project-1/run-next", () => {
        runCalls += 1;
        return HttpResponse.json(baseRemix());
      }),
    );

    const user = userEvent.setup();
    render(<TestApp initialEntries={["/video-projects/project-1"]} />);

    const file = new File(["video"], "source.mp4", { type: "video/mp4" });
    await user.upload(await screen.findByLabelText("上传源视频"), file);
    await user.click(
      screen.getByRole("button", { name: "上传并开始运行" }),
    );

    await waitFor(() => expect(uploaded).toBe(true));
    await waitFor(() => expect(runCalls).toBe(1));
  });

  it("hides the preview and review panels when only keyframe and TTS artifacts exist", async () => {
    const midPipeline = project({
      status: "running",
      current_step_index: 3,
      steps: [
        step("keyframe_images", "生成关键帧图像", {
          status: "completed",
          gate_after: "keyframe",
          output: { data: { storage_path: "project-1/keyframes/01.png" } },
        }),
        step("seedance_clips", "生成视频片段", { gate_after: "clip" }),
        step("tts_audio", "生成配音音频", {
          status: "completed",
          output: { data: { storage_path: "project-1/tts.mp3" } },
        }),
        step("assemble_final", "合成最终成片", { gate_after: "final" }),
      ],
    });
    server.use(
      http.get("/api/desktop/v1/video-projects/project-1", () =>
        HttpResponse.json(midPipeline),
      ),
      http.get("/api/desktop/v1/video-projects/project-1/receipts", () =>
        HttpResponse.json([]),
      ),
    );

    render(<TestApp initialEntries={["/video-projects/project-1"]} />);

    expect(await screen.findByText("付费提交")).toBeVisible();
    expect(screen.queryByText("成片预览")).not.toBeInTheDocument();
    expect(screen.queryByText("质量评审")).not.toBeInTheDocument();
  });

  it("shows the preview and review panels after the final assembly completes", async () => {
    const assembled = project({
      status: "completed",
      current_step_index: 1,
      steps: [
        step("assemble_final", "合成最终成片", {
          status: "completed",
          gate_after: "final",
          output: { data: { storage_path: "project-1/final.mp4" } },
        }),
      ],
    });
    server.use(
      http.get("/api/desktop/v1/video-projects/project-1", () =>
        HttpResponse.json(assembled),
      ),
      http.get("/api/desktop/v1/video-projects/project-1/receipts", () =>
        HttpResponse.json([]),
      ),
      http.get("/api/desktop/v1/video-projects/project-1/review", () =>
        HttpResponse.json({
          project_id: "project-1",
          scene_key: "product_direct",
          verdict: "pass",
          checks: [],
          facts: {},
          human_review: null,
          artifact_present: true,
          subtitle_present: true,
          created_at: NOW,
        }),
      ),
    );

    render(<TestApp initialEntries={["/video-projects/project-1"]} />);

    expect(await screen.findByText("成片预览")).toBeVisible();
    expect(await screen.findByText("质量评审")).toBeVisible();
  });

  it("renders Chinese labels for review checks and the human decision", async () => {
    const assembled = project({
      status: "completed",
      current_step_index: 1,
      steps: [
        step("assemble_final", "合成最终成片", {
          status: "completed",
          gate_after: "final",
          output: { data: { storage_path: "project-1/final.mp4" } },
        }),
      ],
    });
    server.use(
      http.get("/api/desktop/v1/video-projects/project-1", () =>
        HttpResponse.json(assembled),
      ),
      http.get("/api/desktop/v1/video-projects/project-1/receipts", () =>
        HttpResponse.json([]),
      ),
      http.get("/api/desktop/v1/video-projects/project-1/review", () =>
        HttpResponse.json({
          project_id: "project-1",
          scene_key: "product_direct",
          verdict: "warn",
          checks: [
            {
              key: "artifact_present",
              label: "成片存在",
              status: "pass",
              observed: true,
              threshold: true,
              detail: "The assembled artifact is stored.",
            },
            {
              key: "subtitle_present",
              label: "字幕存在",
              status: "warn",
              observed: true,
              threshold: true,
              detail: "The subtitle track is thin.",
            },
            {
              key: "audio_present",
              label: "音频存在",
              status: "fail",
              observed: false,
              threshold: true,
              detail: "The audio track is missing.",
            },
          ],
          facts: {},
          human_review: {
            reviewer: "QA",
            decision: "revise",
            notes: "",
            technical_verdict: "warn",
          },
          artifact_present: true,
          subtitle_present: true,
          created_at: NOW,
        }),
      ),
    );

    render(<TestApp initialEntries={["/video-projects/project-1"]} />);

    expect(await screen.findByText("有警告")).toBeVisible();
    expect(
      screen.getByText("需修改", { selector: "strong" }),
    ).toBeInTheDocument();
    expect(
      screen.getByText("通过", { selector: "li span" }),
    ).toBeInTheDocument();
    expect(
      screen.getByText("警告", { selector: "li span" }),
    ).toBeInTheDocument();
    expect(
      screen.getByText("失败", { selector: "li span" }),
    ).toBeInTheDocument();
    expect(
      screen.queryByText("pass", { selector: "span" }),
    ).not.toBeInTheDocument();
    expect(
      screen.queryByText("warn", { selector: "span" }),
    ).not.toBeInTheDocument();
    expect(
      screen.queryByText("fail", { selector: "span" }),
    ).not.toBeInTheDocument();
    expect(
      screen.queryByText("revise", { selector: "strong" }),
    ).not.toBeInTheDocument();
  });

  it("requires a skip reason and sends it with the skip request", async () => {
    const skips: Array<{ reason: unknown }> = [];
    server.use(
      http.get("/api/desktop/v1/video-projects/project-1", () =>
        HttpResponse.json(project()),
      ),
      http.get("/api/desktop/v1/video-projects/project-1/receipts", () =>
        HttpResponse.json([]),
      ),
      http.post("/api/desktop/v1/video-projects/project-1/skip", async ({ request }) => {
        skips.push((await request.json()) as { reason: unknown });
        return HttpResponse.json(
          project({
            current_step_index: 1,
            steps: [
              step("strategy", "生成内容策略", {
                status: "skipped",
                output: { skipped: true, reason: "不需要该步骤" },
              }),
              step("scripts", "撰写视频脚本", { gate_after: "script" }),
              step("compliance", "合规检查"),
            ],
          }),
        );
      }),
    );

    const user = userEvent.setup();
    render(<TestApp initialEntries={["/video-projects/project-1"]} />);

    const skipButton = await screen.findByRole("button", {
      name: "跳过当前步骤",
    });
    expect(skipButton).toBeDisabled();

    await user.type(screen.getByLabelText("跳过原因"), "不需要该步骤");
    expect(skipButton).toBeEnabled();

    await user.click(skipButton);

    await waitFor(() => expect(skips).toHaveLength(1));
    expect(skips[0]).toEqual({ reason: "不需要该步骤" });
    expect(screen.queryByRole("dialog")).toBeNull();
    expect(
      await screen.findByRole("button", { name: "跳过当前步骤" }),
    ).toBeDisabled();
  });

  it("asks for confirmation before skipping a compliance step", async () => {
    const skips: unknown[] = [];
    server.use(
      http.get("/api/desktop/v1/video-projects/project-1", () =>
        HttpResponse.json(
          project({ steps: [step("compliance", "合规检查")] }),
        ),
      ),
      http.get("/api/desktop/v1/video-projects/project-1/receipts", () =>
        HttpResponse.json([]),
      ),
      http.post("/api/desktop/v1/video-projects/project-1/skip", () => {
        skips.push({});
        return HttpResponse.json(
          project({
            steps: [
              step("compliance", "合规检查", {
                status: "skipped",
                output: { skipped: true, reason: "人工确认无需合规检查" },
              }),
            ],
          }),
        );
      }),
    );
    const user = userEvent.setup();
    render(<TestApp initialEntries={["/video-projects/project-1"]} />);

    await user.type(
      await screen.findByLabelText("跳过原因"),
      "人工确认无需合规检查",
    );
    await user.click(screen.getByRole("button", { name: "跳过当前步骤" }));

    let dialog = await screen.findByRole("dialog");
    expect(dialog).toHaveTextContent(
      "合规步骤用于权利与儿童安全检查，跳过将削弱证据链。确定跳过吗？",
    );
    await user.click(dialog.querySelector(".button-secondary") as HTMLButtonElement);
    expect(screen.queryByRole("dialog")).toBeNull();
    expect(skips).toHaveLength(0);

    await user.click(screen.getByRole("button", { name: "跳过当前步骤" }));
    dialog = await screen.findByRole("dialog");
    await user.click(dialog.querySelector(".button-danger") as HTMLButtonElement);

    await waitFor(() => expect(skips).toHaveLength(1));
  });

  it("shows the recorded skip reason on the skipped step card", async () => {
    server.use(
      http.get("/api/desktop/v1/video-projects/project-1", () =>
        HttpResponse.json(
          project({
            current_step_index: 1,
            steps: [
              step("strategy", "生成内容策略", {
                status: "skipped",
                output: { skipped: true, reason: "素材不足，先跳过" },
              }),
              step("scripts", "撰写视频脚本", { gate_after: "script" }),
              step("compliance", "合规检查"),
            ],
          }),
        ),
      ),
      http.get("/api/desktop/v1/video-projects/project-1/receipts", () =>
        HttpResponse.json([]),
      ),
    );

    render(<TestApp initialEntries={["/video-projects/project-1"]} />);

    expect(await screen.findByText("跳过原因：素材不足，先跳过")).toBeVisible();
  });

  it("marks paid steps and counts paid calls in the action bar", async () => {
    const paidPipeline = project({
      status: "running",
      current_step_index: 0,
      steps: [
        step("tts_audio", "生成配音音频"),
        step("keyframe_images", "生成关键帧图像", { gate_after: "keyframe" }),
        step("scripts", "撰写视频脚本", { gate_after: "script" }),
      ],
    });
    server.use(
      http.get("/api/desktop/v1/video-projects/project-1", () =>
        HttpResponse.json(paidPipeline),
      ),
      http.get("/api/desktop/v1/video-projects/project-1/receipts", () =>
        HttpResponse.json([]),
      ),
    );

    render(<TestApp initialEntries={["/video-projects/project-1"]} />);

    expect(await screen.findByText(/含 2 次付费调用/)).toBeVisible();
    expect(screen.getAllByText("付费")).toHaveLength(2);
  });

  it("notes on the review panel that fast mode has no human gate", async () => {
    const fastProject = project({
      scene_key: "fast_mode",
      status: "completed",
      current_step_index: 1,
      steps: [
        step("assemble_final", "合成最终成片", {
          status: "completed",
          output: { data: { storage_path: "project-1/final.mp4" } },
        }),
      ],
    });
    server.use(
      http.get("/api/desktop/v1/video-projects/project-1", () =>
        HttpResponse.json(fastProject),
      ),
      http.get("/api/desktop/v1/video-projects/project-1/receipts", () =>
        HttpResponse.json([]),
      ),
      http.get("/api/desktop/v1/video-projects/project-1/review", () =>
        HttpResponse.json({
          project_id: "project-1",
          scene_key: "fast_mode",
          verdict: "pass",
          checks: [],
          facts: {},
          human_review: null,
          artifact_present: true,
          subtitle_present: true,
          created_at: NOW,
        }),
      ),
    );

    render(<TestApp initialEntries={["/video-projects/project-1"]} />);

    expect(
      await screen.findByText("快速模式不含人工 Gate，成片未经过人工评审。"),
    ).toBeVisible();
  });

  it("shows a recovery area with the failed step label and error code", async () => {
    const failedProject = project({
      status: "failed",
      current_step_index: 1,
      steps: [
        step("strategy", "生成内容策略", { status: "completed" }),
        step("keyframe_images", "生成关键帧图像", {
          status: "failed",
          gate_after: "keyframe",
          error_code: "VIDEO_PROVIDER_TIMEOUT",
          error_message: "provider timeout",
        }),
        step("seedance_clips", "生成视频片段"),
      ],
    });
    server.use(
      http.get("/api/desktop/v1/video-projects/project-1", () =>
        HttpResponse.json(failedProject),
      ),
      http.get("/api/desktop/v1/video-projects/project-1/receipts", () =>
        HttpResponse.json([]),
      ),
    );

    render(<TestApp initialEntries={["/video-projects/project-1"]} />);

    expect(await screen.findByText("失败恢复")).toBeVisible();
    expect(
      screen.getByText((_, element) => element?.textContent === "失败步骤：生成关键帧图像"),
    ).toBeVisible();
    expect(screen.getByText(/错误码：VIDEO_PROVIDER_TIMEOUT/)).toBeVisible();
    expect(
      screen.getByRole("button", { name: "重试失败步骤" }),
    ).toBeVisible();
  });

  it("retries the failed step and returns to the running state", async () => {
    let retried = false;
    const failedProject = project({
      status: "failed",
      current_step_index: 1,
      steps: [
        step("strategy", "生成内容策略", { status: "completed" }),
        step("keyframe_images", "生成关键帧图像", {
          status: "failed",
          gate_after: "keyframe",
          error_code: "VIDEO_PROVIDER_TIMEOUT",
          error_message: "provider timeout",
        }),
        step("seedance_clips", "生成视频片段"),
      ],
    });
    const recoveredProject = project({
      status: "running",
      current_step_index: 1,
      steps: [
        step("strategy", "生成内容策略", { status: "completed" }),
        step("keyframe_images", "生成关键帧图像", { gate_after: "keyframe" }),
        step("seedance_clips", "生成视频片段"),
      ],
    });
    let retryCalls = 0;
    let resolveRetry: (() => void) | null = null;
    server.use(
      http.get("/api/desktop/v1/video-projects/project-1", () =>
        HttpResponse.json(retried ? recoveredProject : failedProject),
      ),
      http.get("/api/desktop/v1/video-projects/project-1/receipts", () =>
        HttpResponse.json([]),
      ),
      http.post("/api/desktop/v1/video-projects/project-1/retry-failed", async () => {
        retryCalls += 1;
        await new Promise<void>((resolve) => {
          resolveRetry = resolve;
        });
        retried = true;
        return HttpResponse.json(recoveredProject);
      }),
    );

    const user = userEvent.setup();
    render(<TestApp initialEntries={["/video-projects/project-1"]} />);

    await user.click(
      await screen.findByRole("button", { name: "重试失败步骤" }),
    );

    await screen.findByRole("button", { name: "正在恢复…" });
    resolveRetry!();

    await waitFor(() => expect(retryCalls).toBe(1));
    expect(
      await screen.findByRole("button", { name: "运行下一步" }),
    ).toBeVisible();
    expect(
      screen.queryByRole("button", { name: "重试失败步骤" }),
    ).not.toBeInTheDocument();
  });

  it("shows the reconciliation notice and no retry button on 409 VIDEO_SUBMIT_UNRECONCILED", async () => {
    const failedProject = project({
      status: "failed",
      current_step_index: 1,
      steps: [
        step("strategy", "生成内容策略", { status: "completed" }),
        step("keyframe_images", "生成关键帧图像", {
          status: "failed",
          gate_after: "keyframe",
          error_code: "VIDEO_PROVIDER_TIMEOUT",
          error_message: "provider timeout",
        }),
        step("seedance_clips", "生成视频片段"),
      ],
    });
    let retryCalls = 0;
    server.use(
      http.get("/api/desktop/v1/video-projects/project-1", () =>
        HttpResponse.json(failedProject),
      ),
      http.get("/api/desktop/v1/video-projects/project-1/receipts", () =>
        HttpResponse.json([]),
      ),
      http.post("/api/desktop/v1/video-projects/project-1/retry-failed", () => {
        retryCalls += 1;
        return HttpResponse.json(
          {
            type: "about:blank",
            title: "提交未对账",
            status: 409,
            detail: "上一次提交可能已到达 provider，需人工对账后才能重试。",
            code: "VIDEO_SUBMIT_UNRECONCILED",
            request_id: "req-1",
          },
          { status: 409 },
        );
      }),
    );

    const user = userEvent.setup();
    render(<TestApp initialEntries={["/video-projects/project-1"]} />);

    await user.click(
      await screen.findByRole("button", { name: "重试失败步骤" }),
    );

    expect(
      await screen.findByText("上一次提交可能已到达 provider，需人工对账后才能重试。"),
    ).toBeVisible();
    expect(
      screen.queryByRole("button", { name: "重试失败步骤" }),
    ).not.toBeInTheDocument();
    expect(retryCalls).toBe(1);
  });

  it("keeps a step-failed project with an unreconciled error code from offering retry", async () => {
    const failedProject = project({
      status: "failed",
      current_step_index: 1,
      steps: [
        step("strategy", "生成内容策略", { status: "completed" }),
        step("keyframe_images", "生成关键帧图像", {
          status: "failed",
          gate_after: "keyframe",
          error_code: "VIDEO_SUBMIT_UNRECONCILED",
          error_message: "submit attempted but not reconciled",
        }),
        step("seedance_clips", "生成视频片段"),
      ],
    });
    server.use(
      http.get("/api/desktop/v1/video-projects/project-1", () =>
        HttpResponse.json(failedProject),
      ),
      http.get("/api/desktop/v1/video-projects/project-1/receipts", () =>
        HttpResponse.json([]),
      ),
    );

    render(<TestApp initialEntries={["/video-projects/project-1"]} />);

    expect(
      await screen.findByText("上一次提交可能已到达 provider，需人工对账后才能重试。"),
    ).toBeVisible();
    expect(
      screen.queryByRole("button", { name: "重试失败步骤" }),
    ).not.toBeInTheDocument();
  });

  it("revise requires a rationale, confirms, and posts decision revise", async () => {
    const decisions: Array<Record<string, unknown>> = [];
    const gateSteps = (): VideoProjectStep[] => [
      step("strategy", "生成内容策略", { status: "completed" }),
      step("keyframe_images", "生成关键帧图像", {
        gate_after: "keyframe",
        status: "completed",
        output: { script: "draft" },
      }),
      step("seedance_clips", "生成视频片段"),
    ];
    const atGate = project({
      status: "awaiting_approval",
      current_step_index: 1,
      steps: gateSteps(),
    });
    const afterRevise = project({
      status: "running",
      current_step_index: 1,
      steps: [
        step("strategy", "生成内容策略", { status: "completed" }),
        step("keyframe_images", "生成关键帧图像", { gate_after: "keyframe" }),
        step("seedance_clips", "生成视频片段"),
      ],
    });
    server.use(
      http.get("/api/desktop/v1/video-projects/project-1", () =>
        HttpResponse.json(atGate),
      ),
      http.get("/api/desktop/v1/video-projects/project-1/receipts", () =>
        HttpResponse.json([]),
      ),
      http.post(
        "/api/desktop/v1/video-projects/project-1/approve",
        async ({ request }) => {
          decisions.push((await request.json()) as Record<string, unknown>);
          return HttpResponse.json(afterRevise);
        },
      ),
    );
    const user = userEvent.setup();
    render(<TestApp initialEntries={["/video-projects/project-1"]} />);

    const reviseButton = await screen.findByRole("button", {
      name: "退回修改",
    });
    expect(reviseButton).toBeDisabled();

    await user.type(await screen.findByLabelText("审批说明"), "关键帧构图需要调整");
    expect(reviseButton).toBeEnabled();

    await user.click(reviseButton);
    let dialog = await screen.findByRole("dialog");
    expect(dialog).toHaveTextContent(
      "退回修改将重跑当前步骤，上游已付费产物保留。确定退回吗？",
    );
    await user.click(dialog.querySelector(".button-secondary") as HTMLButtonElement);
    expect(screen.queryByRole("dialog")).toBeNull();
    expect(decisions).toHaveLength(0);

    await user.click(screen.getByRole("button", { name: "退回修改" }));
    dialog = await screen.findByRole("dialog");
    await user.click(dialog.querySelector(".button-danger") as HTMLButtonElement);

    await waitFor(() => expect(decisions).toHaveLength(1));
    expect(decisions[0]).toEqual({
      decision: "revise",
      rationale: "关键帧构图需要调整",
    });
    expect(
      await screen.findByRole("button", { name: "运行下一步" }),
    ).toBeVisible();
    expect(await screen.findByText(/含 1 次付费调用/)).toBeVisible();
  });

  it("shows archived read-only state and duplicates a gate-rejected project without contradictory copy", async () => {
    const archived = project({
      status: "failed",
      current_step_index: 1,
      steps: [
        step("strategy", "生成内容策略", { status: "completed" }),
        step("scripts", "撰写视频脚本", {
          gate_after: "script",
          status: "completed",
          output: { gate_decision: "rejected", gate_rationale: "archive" },
        }),
      ],
    });
    const duplicated = project({
      id: "project-copy",
      title: "Bottle warmer launch（副本）",
      status: "draft",
      current_step_index: 0,
      steps: [
        step("strategy", "生成内容策略"),
        step("scripts", "撰写视频脚本", { gate_after: "script" }),
      ],
    });
    let duplicateCalls = 0;
    server.use(
      http.get("/api/desktop/v1/video-projects/project-1", () => HttpResponse.json(archived)),
      http.get("/api/desktop/v1/video-projects/project-1/receipts", () => HttpResponse.json([])),
      http.post("/api/desktop/v1/video-projects/project-1/duplicate", () => {
        duplicateCalls += 1;
        return HttpResponse.json(duplicated, { status: 201 });
      }),
      http.get("/api/desktop/v1/video-projects/project-copy", () => HttpResponse.json(duplicated)),
      http.get("/api/desktop/v1/video-projects/project-copy/receipts", () => HttpResponse.json([])),
      http.get("/api/desktop/v1/video-projects/project-copy/budget", () =>
        HttpResponse.json({
          usage: { images: 0, video_seconds: 0, tts_characters: 0, paid_submits: 0 },
          limits: { images: 4, video_seconds: 30, tts_characters: 2000, paid_submits: 6 },
          remaining: { images: 4, video_seconds: 30, tts_characters: 2000, paid_submits: 6 },
          exhausted: false,
        }),
      ),
    );

    const user = userEvent.setup();
    render(<TestApp initialEntries={["/video-projects/project-1"]} />);

    expect(await screen.findByText(/项目状态：已终止归档/)).toBeVisible();
    expect(screen.getByRole("heading", { name: "项目已终止归档" })).toBeVisible();
    expect(screen.queryByRole("button", { name: "重试失败步骤" })).not.toBeInTheDocument();
    expect(screen.queryByText(/上方 Gate 决策区/)).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "审批通过" })).not.toBeInTheDocument();

    await user.click(screen.getByRole("button", { name: "复制为新项目" }));

    await waitFor(() => expect(duplicateCalls).toBe(1));
    expect(await screen.findByRole("heading", { name: "Bottle warmer launch（副本）" })).toBeVisible();
  });

  it("allows editing the brief prompt before rerunning a revised step", async () => {
    const patches: Array<Record<string, unknown>> = [];
    const revised = project({
      status: "running",
      current_step_index: 1,
      brief: { prompt: "Original prompt" },
      steps: [
        step("strategy", "生成内容策略", { status: "completed" }),
        step("scripts", "撰写视频脚本", { gate_after: "script", status: "pending" }),
      ],
    });
    server.use(
      http.get("/api/desktop/v1/video-projects/project-1", () => HttpResponse.json(revised)),
      http.get("/api/desktop/v1/video-projects/project-1/receipts", () => HttpResponse.json([])),
      http.patch("/api/desktop/v1/video-projects/project-1/brief", async ({ request }) => {
        const body = (await request.json()) as Record<string, unknown>;
        patches.push(body);
        return HttpResponse.json({ ...revised, brief: body.brief });
      }),
    );

    const user = userEvent.setup();
    render(<TestApp initialEntries={["/video-projects/project-1"]} />);

    const promptInput = await screen.findByLabelText("补充说明（可修改后重跑）");
    expect(promptInput).toHaveValue("Original prompt");
    await user.clear(promptInput);
    await user.type(promptInput, "Sharper opening hook");
    await user.click(screen.getByRole("button", { name: "保存补充说明" }));

    await waitFor(() => expect(patches).toHaveLength(1));
    expect(patches[0]).toEqual({ brief: { prompt: "Sharper opening hook" } });
    expect(await screen.findByText("已保存补充说明，可继续运行当前步骤。")).toBeVisible();
  });

  it("auto-expands checks on fail/warn, sorts failed items first, and resets stale pass selection", async () => {
    const assembled = project({
      status: "completed",
      current_step_index: 1,
      steps: [
        step("assemble_final", "合成最终成片", {
          status: "completed",
          gate_after: "final",
          output: { data: { storage_path: "project-1/final.mp4" } },
        }),
      ],
    });
    let currentReview: {
      project_id: string;
      scene_key: string;
      verdict: "pass" | "warn" | "fail";
      checks: Array<{
        key: string;
        label: string;
        status: "pass" | "warn" | "fail";
        observed: unknown;
        threshold: unknown;
        detail: string;
      }>;
      facts: Record<string, unknown>;
      human_review: null;
      artifact_present: boolean;
      subtitle_present: boolean;
      created_at: string;
    } = {
      project_id: "project-1",
      scene_key: "product_direct",
      verdict: "pass",
      checks: [
        {
          key: "artifact_present",
          label: "成片存在",
          status: "pass",
          observed: true,
          threshold: true,
          detail: "ok",
        },
      ],
      facts: {},
      human_review: null,
      artifact_present: true,
      subtitle_present: true,
      created_at: "2026-11-07T12:00:00Z",
    };
    const submittedReviews: Array<Record<string, unknown>> = [];
    server.use(
      http.get("/api/desktop/v1/video-projects/project-1", () => HttpResponse.json(assembled)),
      http.get("/api/desktop/v1/video-projects/project-1/receipts", () => HttpResponse.json([])),
      http.get("/api/desktop/v1/video-projects/project-1/review", () => HttpResponse.json(currentReview)),
      http.post("/api/desktop/v1/video-projects/project-1/review", async ({ request }) => {
        const body = (await request.json()) as Record<string, unknown>;
        submittedReviews.push(body);
        return HttpResponse.json(currentReview);
      }),
    );

    const user = userEvent.setup();
    render(<TestApp initialEntries={["/video-projects/project-1"]} />);

    await screen.findByText("技术检查通过");
    const detailsBefore = document.querySelector(".project-review details");
    expect(detailsBefore).not.toHaveAttribute("open");
    await user.selectOptions(screen.getByLabelText("人工结论"), "pass");
    expect(screen.getByLabelText("人工结论")).toHaveValue("pass");

    currentReview = {
      ...currentReview,
      verdict: "fail",
      created_at: "2026-11-07T12:05:00Z",
      checks: [
        {
          key: "artifact_present",
          label: "成片存在",
          status: "pass",
          observed: true,
          threshold: true,
          detail: "ok",
        },
        {
          key: "silence_ratio",
          label: "静音比例",
          status: "warn",
          observed: 0.5,
          threshold: 0.4,
          detail: "warn",
        },
        {
          key: "black_frames",
          label: "黑帧",
          status: "fail",
          observed: 1.2,
          threshold: 0,
          detail: "too much black",
        },
      ],
    };
    await user.type(screen.getByLabelText("评审人"), "QA");
    await user.click(screen.getByRole("button", { name: "记录人工结论" }));

    expect(await screen.findByText("技术检查失败")).toBeVisible();
    const detailsAfter = document.querySelector(".project-review details");
    expect(detailsAfter).toHaveAttribute("open");
    const items = Array.from(document.querySelectorAll(".review-checks li strong")).map(
      (node) => node.textContent,
    );
    expect(items).toEqual(["黑帧", "静音比例", "成片存在"]);
    expect(screen.getByLabelText("人工结论")).toHaveValue("revise");
    expect(screen.getByRole("option", { name: "通过" })).toBeDisabled();
    expect(submittedReviews).toHaveLength(1);
    expect(submittedReviews[0].decision).toBe("pass");
  });

  it("auto-expands checks on warn and blocks pass when any check has status fail", async () => {
    const assembled = project({
      status: "completed",
      current_step_index: 1,
      steps: [
        step("assemble_final", "合成最终成片", {
          status: "completed",
          gate_after: "final",
          output: { data: { storage_path: "project-1/final.mp4" } },
        }),
      ],
    });
    server.use(
      http.get("/api/desktop/v1/video-projects/project-1", () => HttpResponse.json(assembled)),
      http.get("/api/desktop/v1/video-projects/project-1/receipts", () => HttpResponse.json([])),
      http.get("/api/desktop/v1/video-projects/project-1/review", () =>
        HttpResponse.json({
          project_id: "project-1",
          scene_key: "product_direct",
          verdict: "warn",
          checks: [
            {
              key: "artifact_present",
              label: "成片存在",
              status: "pass",
              observed: true,
              threshold: true,
              detail: "ok",
            },
            {
              key: "audio_present",
              label: "音轨存在",
              status: "fail",
              observed: false,
              threshold: true,
              detail: "missing audio",
            },
          ],
          facts: {},
          human_review: null,
          artifact_present: true,
          subtitle_present: true,
          created_at: NOW,
        }),
      ),
    );

    render(<TestApp initialEntries={["/video-projects/project-1"]} />);

    expect(await screen.findByText("有警告")).toBeVisible();
    expect(document.querySelector(".project-review details")).toHaveAttribute("open");
    expect(screen.getByRole("option", { name: "通过" })).toBeDisabled();
    const items = Array.from(document.querySelectorAll(".review-checks li strong")).map(
      (node) => node.textContent,
    );
    expect(items).toEqual(["音轨存在", "成片存在"]);
  });

  it.each([
    ["VIDEO_SUBMIT_UNRECONCILED", "seedance_clips", "video"],
    ["IMAGE_SUBMIT_UNRECONCILED", "keyframe_images", "image"],
    ["TTS_SUBMIT_UNRECONCILED", "tts_audio", "tts"],
  ] as const)(
    "mounts the reconciliation panel when step failed with %s",
    async (errorCode, stepKey, operation) => {
      server.use(
        http.get("/api/desktop/v1/video-projects/project-1", () =>
          HttpResponse.json(
            project({
              status: "failed",
              current_step_index: 0,
              steps: [
                step(stepKey, stepKey, {
                  status: "failed",
                  error_code: errorCode,
                  error_message: "Unknown outcome",
                }),
              ],
            }),
          ),
        ),
        http.get("/api/desktop/v1/video-projects/project-1/receipts", () =>
          HttpResponse.json([]),
        ),
        http.get("/api/desktop/v1/video-projects/project-1/reconciliations", () =>
          HttpResponse.json({
            project_id: "project-1",
            pending: [
              {
                operation,
                step_key: stepKey,
                attempt_id: `att-${operation}`,
                legacy_attempt_sequence: null,
                provider: "provider",
                model: "model",
                status: "unreconciled",
                error_code: errorCode,
                error_detail: "Unknown outcome",
              },
            ],
            records: [],
          }),
        ),
      );

      render(<TestApp initialEntries={["/video-projects/project-1"]} />);

      expect(
        await screen.findByRole("region", { name: "人工对账面板" }),
      ).toBeVisible();
      expect(await screen.findByText("提交人工对账")).toBeVisible();
    },
  );

  it("keeps the reconciliation panel available on an archived project with pending submits without contradictory copy", async () => {
    const archived = project({
      status: "failed",
      current_step_index: 1,
      steps: [
        step("seedance_clips", "生成视频片段", { status: "completed" }),
        step("scripts", "撰写视频脚本", {
          gate_after: "script",
          status: "completed",
          output: { gate_decision: "rejected", gate_rationale: "archive" },
        }),
      ],
    });
    server.use(
      http.get("/api/desktop/v1/video-projects/project-1", () =>
        HttpResponse.json(archived),
      ),
      http.get("/api/desktop/v1/video-projects/project-1/receipts", () =>
        HttpResponse.json([]),
      ),
      http.get("/api/desktop/v1/video-projects/project-1/reconciliations", () =>
        HttpResponse.json({
          project_id: "project-1",
          pending: [
            {
              operation: "video",
              step_key: "seedance_clips",
              attempt_id: "att-archived",
              legacy_attempt_sequence: null,
              provider: "tokenhub",
              model: "seedance-2.0",
              status: "unreconciled",
              error_code: "VIDEO_SUBMIT_UNRECONCILED",
              error_detail: "Timeout during submit",
            },
          ],
          records: [],
        }),
      ),
    );

    render(<TestApp initialEntries={["/video-projects/project-1"]} />);

    expect(await screen.findByText("项目已终止归档")).toBeVisible();
    expect(
      screen.getByRole("button", { name: "复制为新项目" }),
    ).toBeVisible();
    expect(
      await screen.findByRole("region", { name: "人工对账面板" }),
    ).toBeVisible();
    expect(
      screen.getByText(
        "归档项目不可恢复运行，但仍需完成以下待对账记录的账务核销。",
      ),
    ).toBeVisible();
    expect(screen.queryByRole("button", { name: "重试失败步骤" })).toBeNull();
    expect(screen.queryByText(/退回修改/)).toBeNull();
  });

  it("combines protected video preview, review auto-expand, and stale decision reset on a completed project", async () => {
    const completedProject = project({
      status: "completed",
      current_step_index: 0,
      steps: [
        step("assemble_final", "合成成片", {
          status: "completed",
          output: { data: { storage_path: "outputs/final.mp4" } },
        }),
      ],
    });
    let reviewVersion = 0;
    server.use(
      http.get("/api/desktop/v1/video-projects/project-1", () =>
        HttpResponse.json(completedProject),
      ),
      http.get("/api/desktop/v1/video-projects/project-1/receipts", () =>
        HttpResponse.json([]),
      ),
      http.get("/api/desktop/v1/video-projects/project-1/review", () => {
        reviewVersion += 1;
        return HttpResponse.json({
          project_id: "project-1",
          verdict: "fail",
          checks: [
            {
              key: "artifact_exists",
              label: "成片存在",
              status: "pass",
              observed: true,
              threshold: true,
              detail: "ok",
            },
            {
              key: "audio_present",
              label: "音轨存在",
              status: "fail",
              observed: false,
              threshold: true,
              detail: "missing audio",
            },
          ],
          human_review: null,
          created_at: `2026-12-25T00:00:0${reviewVersion}Z`,
        });
      }),
    );

    render(<TestApp initialEntries={["/video-projects/project-1"]} />);

    expect(await screen.findByText("成片预览")).toBeVisible();
    expect(await screen.findByText("技术检查失败")).toBeVisible();
    expect(document.querySelector(".project-review details")).toHaveAttribute(
      "open",
    );
    expect(screen.getByRole("option", { name: "通过" })).toBeDisabled();
    const labels = Array.from(
      document.querySelectorAll(".review-checks li strong"),
    ).map((node) => node.textContent);
    expect(labels).toEqual(["音轨存在", "成片存在"]);
  });

  it("highlights offending text, missing fact, and confirmation link when fact gate blocks a step", async () => {
    const blocked = project({
      status: "failed",
      current_step_index: 1,
      product_id: "prod-9",
      fact_snapshot_id: "snap-98765432",
      fact_binding_mode: "bound",
      selected_fact_ids: ["fact-1"],
      steps: [
        step("strategy", "生成内容策略", { status: "completed" }),
        step("scripts", "撰写视频脚本", {
          gate_after: "script",
          status: "failed",
          error_code: "FACT_GATE_BLOCKED",
          error_message: "Fact gate blocked scripts",
          output: {
            fact_gate: {
              passed: false,
              stage: "script",
              binding_mode: "bound",
              product_id: "prod-9",
              fact_snapshot_id: "snap-98765432",
              confirm_path: "/products/prod-9",
              claims: [],
              findings: [
                {
                  stage: "script",
                  path: "shots[0].voiceover",
                  rule_id: "FACT_UNCONFIRMED",
                  message: "fact must be confirmed or locked",
                  offending_text: "Battery lasts 14 days",
                  missing_fact_id: "fact-pending-1",
                  missing_fact_claim: "Battery lasts 14 days",
                  missing_fact_status: "proposed",
                  confirm_path: "/products/prod-9",
                },
              ],
            },
          },
        }),
        step("compliance", "合规检查"),
      ],
    });
    server.use(
      http.get("/api/desktop/v1/video-projects/project-1", () => HttpResponse.json(blocked)),
      http.get("/api/desktop/v1/video-projects/project-1/receipts", () => HttpResponse.json([])),
      http.get("/api/desktop/v1/video-projects/project-1/review", () =>
        HttpResponse.json({
          project_id: "project-1",
          scene_key: "product_direct",
          verdict: "pass",
          artifact_present: false,
          subtitle_present: false,
          fact_snapshot_id: "snap-98765432",
          fact_binding_mode: "bound",
          fact_traceability: {
            binding_mode: "bound",
            product_id: "prod-9",
            fact_snapshot_id: "snap-98765432",
            snapshot_digest: "deadbeef",
            selected_fact_ids: ["fact-1"],
            excluded_fact_ids: [],
            all_bound_facts_valid: true,
            claims: [
              {
                stage: "script",
                step_key: "scripts",
                location: "shots[0].voiceover",
                claim_text: "Heats water in 90 seconds",
                fact_id: "fact-11112222",
                fact_snapshot_id: "snap-98765432",
                fact_claim_type: "feature",
                fact_status: "confirmed",
                evidence: {
                  kind: "user_assertion",
                  locator: "manual-form",
                  excerpt: "Spec sheet",
                },
              },
            ],
          },
          facts: {
            target_duration_seconds: 4,
            duration_seconds: 4,
            has_audio: true,
            has_subtitles: true,
            subtitle_cue_count: 1,
            audio_truncated: false,
            quality_available: true,
            mean_volume_db: -18,
            max_volume_db: -1,
            silence_seconds: 0.1,
            black_seconds: 0,
            failed_steps: 1,
            receipt_count: 1,
            receipts_redacted: true,
            artifact_present: false,
            artifact_sha256_matches: false,
          },
          checks: [],
          human_review: null,
          created_at: NOW,
        }),
      ),
    );

    render(<TestApp initialEntries={["/video-projects/project-1"]} />);

    const alert = await screen.findByRole("alert");
    expect(alert).toHaveTextContent("事实门禁已拦截（脚本）");
    expect(alert.querySelector("mark")).toHaveTextContent("Battery lasts 14 days");
    expect(alert).toHaveTextContent("状态：proposed");
    const confirmLink = screen.getByRole("link", { name: "前往商品事实页确认" });
    expect(confirmLink).toHaveAttribute("href", "/products/prod-9");
  });

  it("renders fact_snapshot_id and claim traceability list in the review panel", async () => {
    const completed = project({
      status: "completed",
      current_step_index: 3,
      product_id: "prod-9",
      fact_snapshot_id: "snap-98765432",
      fact_binding_mode: "bound",
      selected_fact_ids: ["fact-11112222"],
      steps: [
        step("strategy", "生成内容策略", { status: "completed" }),
        step("scripts", "撰写视频脚本", { status: "completed" }),
        step("assemble_final", "合成最终成片", {
          gate_after: "final",
          status: "completed",
          output: {
            step: "assemble_final",
            data: { storage_path: "project-1/final.mp4", duration_seconds: 4 },
          },
        }),
      ],
    });
    server.use(
      http.get("/api/desktop/v1/video-projects/project-1", () => HttpResponse.json(completed)),
      http.get("/api/desktop/v1/video-projects/project-1/receipts", () => HttpResponse.json([])),
      http.get("/api/desktop/v1/video-projects/project-1/review", () =>
        HttpResponse.json({
          project_id: "project-1",
          scene_key: "product_direct",
          verdict: "pass",
          artifact_present: true,
          subtitle_present: true,
          fact_snapshot_id: "snap-98765432",
          fact_binding_mode: "bound",
          fact_traceability: {
            binding_mode: "bound",
            product_id: "prod-9",
            fact_snapshot_id: "snap-98765432",
            snapshot_digest: "deadbeef",
            selected_fact_ids: ["fact-11112222"],
            excluded_fact_ids: [],
            all_bound_facts_valid: true,
            claims: [
              {
                stage: "script",
                step_key: "scripts",
                location: "shots[0].voiceover",
                claim_text: "Heats water in 90 seconds",
                fact_id: "fact-11112222",
                fact_snapshot_id: "snap-98765432",
                fact_claim_type: "feature",
                fact_status: "confirmed",
                evidence: {
                  kind: "user_assertion",
                  locator: "manual-form",
                  excerpt: "Spec sheet",
                },
              },
            ],
          },
          facts: {
            target_duration_seconds: 4,
            duration_seconds: 4,
            has_audio: true,
            has_subtitles: true,
            subtitle_cue_count: 1,
            audio_truncated: false,
            quality_available: true,
            mean_volume_db: -18,
            max_volume_db: -1,
            silence_seconds: 0.1,
            black_seconds: 0,
            failed_steps: 0,
            receipt_count: 1,
            receipts_redacted: true,
            artifact_present: true,
            artifact_sha256_matches: true,
          },
          checks: [],
          human_review: null,
          created_at: NOW,
        }),
      ),
    );

    render(<TestApp initialEntries={["/video-projects/project-1"]} />);

    expect(await screen.findByText("商品事实追溯链")).toBeVisible();
    expect(screen.getByText("snap-98765432")).toBeVisible();
    expect(screen.getByText(/Heats water in 90 seconds/)).toBeVisible();
    expect(screen.getByText(/fact-111/)).toBeVisible();
  });

  it("parses and displays reason_code and message from a Soul ErrorEnvelope on run-next", async () => {
    const running = project({
      status: "running",
      current_step_index: 0,
      product_id: "prod-9",
      fact_snapshot_id: "snap-98765432",
      fact_binding_mode: "bound",
      selected_fact_ids: ["fact-11112222"],
      steps: [step("strategy", "生成内容策略", { status: "pending" })],
    });
    server.use(
      http.get("/api/desktop/v1/video-projects/project-1", () => HttpResponse.json(running)),
      http.get("/api/desktop/v1/video-projects/project-1/receipts", () => HttpResponse.json([])),
      http.post("/api/desktop/v1/video-projects/project-1/run-next", () =>
        HttpResponse.json(
          {
            error: {
              code: "RUN_NOT_RETRYABLE",
              reason_code: "FACT_STATE_DEGRADED",
              message: "绑定事实已被降级或驳回，请重新确认后继续执行。",
            },
            request_id: "req-soul-409",
          },
          { status: 409 },
        ),
      ),
    );
    const user = userEvent.setup();
    render(<TestApp initialEntries={["/video-projects/project-1"]} />);

    await user.click(await screen.findByRole("button", { name: "运行下一步" }));
    expect(
      await screen.findByText(
        "FACT_STATE_DEGRADED：绑定事实已被降级或驳回，请重新确认后继续执行。",
      ),
    ).toBeVisible();
  });
});
