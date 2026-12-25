import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { http, HttpResponse } from "msw";
import { beforeAll, beforeEach, describe, expect, it, vi } from "vitest";

import {
  apiUrl,
  type VideoProject,
  type VideoProjectStep,
  type VideoScene,
} from "../../api/client";
import { TestApp } from "../../test/TestApp";
import { server } from "../../test/server";

const NOW = "2026-11-07T12:00:00Z";

function scenes(): VideoScene[] {
  return [
    {
      key: "product_direct",
      code: "S1",
      label: "商品直拍",
      description: "商品直拍描述",
      fact_binding_required: true,
      inputs: [
        { key: "product_name", label: "商品名称", kind: "text", asset_kind: null, required: true },
        { key: "selling_points", label: "核心卖点", kind: "list", asset_kind: null, required: true },
        { key: "usage_scene", label: "使用场景", kind: "text", asset_kind: null, required: true },
        { key: "tone", label: "语气", kind: "text", asset_kind: null, required: true },
      ],
      steps: [],
    },
    {
      key: "brand_campaign",
      code: "S2",
      label: "品牌宣传片",
      description: "品牌宣传片描述",
      inputs: [
        { key: "brand_package", label: "品牌资料", kind: "text", asset_kind: null, required: true },
        { key: "campaign_theme", label: "活动主题", kind: "text", asset_kind: null, required: true },
        { key: "key_message", label: "核心信息", kind: "text", asset_kind: null, required: true },
        { key: "target_audience", label: "目标受众", kind: "text", asset_kind: null, required: true },
      ],
      steps: [],
    },
    {
      key: "influencer_remix",
      code: "S3",
      label: "网红二创",
      description: "网红二创描述",
      inputs: [
        {
          key: "source_video",
          label: "源视频",
          kind: "asset",
          asset_kind: "source_video",
          required: true,
        },
        {
          key: "product_to_feature",
          label: "要植入的商品",
          kind: "text",
          asset_kind: null,
          required: true,
        },
        {
          key: "influencer_name",
          label: "网红名称",
          kind: "text",
          asset_kind: null,
          required: true,
        },
        {
          key: "product_url",
          label: "商品链接",
          kind: "text",
          asset_kind: null,
          required: true,
        },
        {
          key: "cta_text",
          label: "行动引导文案",
          kind: "text",
          asset_kind: null,
          required: true,
        },
        {
          key: "motion_video_url",
          label: "动作参考视频 URL",
          kind: "text",
          asset_kind: null,
          required: true,
        },
      ],
      steps: [],
    },
    {
      key: "live_shoot_to_video",
      code: "S4",
      label: "实拍素材生成",
      description: "实拍素材描述",
      inputs: [
        {
          key: "live_footage",
          label: "实拍素材",
          kind: "asset",
          asset_kind: "live_footage",
          required: true,
        },
        { key: "brand_package", label: "品牌资料", kind: "text", asset_kind: null, required: true },
        { key: "brand_name", label: "品牌名称", kind: "text", asset_kind: null, required: true },
        { key: "cta_text", label: "行动引导文案", kind: "text", asset_kind: null, required: false },
      ],
      steps: [],
    },
    {
      key: "brand_vlog",
      code: "S5",
      label: "品牌VLOG",
      description: "品牌VLOG描述",
      inputs: [
        { key: "product_sku", label: "商品 SKU", kind: "text", asset_kind: null, required: true },
        { key: "model_identity", label: "模特角色", kind: "text", asset_kind: null, required: true },
        { key: "scene", label: "空间场景", kind: "text", asset_kind: null, required: true },
        { key: "story_direction", label: "故事方向", kind: "text", asset_kind: null, required: true },
      ],
      steps: [],
    },
    {
      key: "fast_mode",
      code: "FAST",
      label: "快速模式",
      description: "快速模式描述",
      fact_binding_required: false,
      inputs: [
        { key: "prompt", label: "一句话提示词", kind: "text", asset_kind: null, required: true },
      ],
      steps: [],
    },
  ];
}

const DEMO_PRODUCT_ID = "prod-1";
const DEMO_SNAPSHOT_ID = "snap-1";
const DEMO_FACT_ID = "fact-1";

function mockConfirmedProductHandlers() {
  const fact = {
    id: DEMO_FACT_ID,
    snapshot_id: DEMO_SNAPSHOT_ID,
    claim_type: "feature",
    claim: "fast heating",
    value: { seconds: 90 },
    evidence_kind: "user_assertion",
    evidence_locator: "manual-form",
    evidence_excerpt: "Spec sheet",
    confidence: "1.0",
    status: "confirmed",
    updated_at: NOW,
  };
  const snapshot = {
    id: DEMO_SNAPSHOT_ID,
    source_id: DEMO_PRODUCT_ID,
    title: "Bottle warmer",
    description: "Fast warmer",
    category_path: [],
    images: [],
    price_amount: null,
    price_currency: null,
    canonical_digest: "abcdef1234567890",
    created_at: NOW,
  };
  return [
    http.get("/api/desktop/v1/products", () =>
      HttpResponse.json([
        { product_id: DEMO_PRODUCT_ID, snapshot, facts: [fact] },
      ]),
    ),
    http.get(`/api/desktop/v1/products/${DEMO_PRODUCT_ID}/snapshots`, () =>
      HttpResponse.json([
        {
          snapshot,
          facts: [fact],
          confirmed_fact_count: 1,
          locked_fact_count: 0,
          eligible_fact_count: 1,
        },
      ]),
    ),
  ];
}

async function selectDemoFactBinding(user: ReturnType<typeof userEvent.setup>) {
  await user.selectOptions(
    await screen.findByLabelText("关联商品"),
    DEMO_PRODUCT_ID,
  );
  await user.selectOptions(
    await screen.findByLabelText("已确认事实快照"),
    DEMO_SNAPSHOT_ID,
  );
}

beforeEach(() => {
  server.use(
    http.get("/api/desktop/v1/video-scenes", () => HttpResponse.json(scenes())),
    ...mockConfirmedProductHandlers(),
  );
});

let objectUrlSequence = 0;

beforeAll(() => {
  URL.createObjectURL = vi.fn(() => `blob:mock-${(objectUrlSequence += 1)}`);
  URL.revokeObjectURL = vi.fn();
});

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

describe("video projects workspace", () => {
  it("lists the six scenes and existing projects", async () => {
    server.use(
      http.get("/api/desktop/v1/video-projects", () =>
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
      expect(
        await screen.findByRole("heading", { name: label }),
      ).toBeVisible();
    }
    expect(await screen.findByText("Bottle warmer launch")).toBeVisible();
    expect(screen.getByText("进行中")).toBeVisible();
  });

  it("loads verified and system TTS voices", async () => {
    server.use(
      http.get("/api/desktop/v1/video-projects", () => HttpResponse.json([])),
      http.get("/api/desktop/v1/settings/providers/tencent_mps/voices", () =>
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

  it("shows scene-specific inputs and defers asset upload to the workspace", async () => {
    server.use(
      http.get("/api/desktop/v1/video-projects", () => HttpResponse.json([])),
    );

    const user = userEvent.setup();
    render(<TestApp initialEntries={["/video-projects"]} />);

    const remixButtons = await screen.findAllByRole("button", {
      name: "选择此场景",
    });
    await user.click(remixButtons[1]);

    expect(await screen.findByLabelText("要植入的商品")).toBeVisible();
    expect(screen.getByText(/该场景需要源视频/)).toBeVisible();
  });

  it("creates a project and opens its workspace", async () => {
    const created = project({
      id: "project-2",
      title: "New project",
      current_step_index: 0,
    });
    server.use(
      http.get("/api/desktop/v1/video-projects", () => HttpResponse.json([])),
      http.post("/api/desktop/v1/video-projects", () => HttpResponse.json(created)),
      http.get("/api/desktop/v1/video-projects/project-2", () =>
        HttpResponse.json(created),
      ),
    );

    const user = userEvent.setup();
    render(<TestApp initialEntries={["/video-projects"]} />);

    await user.type(screen.getByLabelText("项目标题"), "New project");
    await user.type(screen.getByLabelText("商品名称"), "Bottle warmer");
    await user.type(screen.getByLabelText("核心卖点"), "fast heating");
    await user.type(screen.getByLabelText("使用场景"), "night feed");
    await user.type(screen.getByLabelText("语气"), "warm");
    await selectDemoFactBinding(user);
    await user.click(screen.getByRole("button", { name: "创建项目" }));

    expect(
      await screen.findByRole("heading", { name: "New project" }),
    ).toBeVisible();
    expect(
      screen.getByRole("heading", { name: "生成内容策略" }),
    ).toBeVisible();
  });

  it("normalizes /console/api base URLs without duplicating /api", () => {
    expect(apiUrl("/api/v1/video-scenes", "/console/api")).toBe(
      "/console/api/v1/video-scenes",
    );
    expect(apiUrl("/api/v1/video-scenes", "/console/api/")).toBe(
      "/console/api/v1/video-scenes",
    );
    expect(apiUrl("/api/v1/video-scenes", "")).toBe("/api/v1/video-scenes");
  });

  it("opens S1-S6 shortcut routes such as /s1?mode=expert without an API key gate", async () => {
    server.use(
      http.get("/api/desktop/v1/video-projects", () => HttpResponse.json([])),
    );

    const first = render(<TestApp initialEntries={["/s1?mode=expert"]} />);
    expect(
      await screen.findByRole("heading", { name: "视频创作场景" }),
    ).toBeVisible();
    expect(await screen.findByLabelText("商品名称")).toBeVisible();
    expect(screen.queryByText(/API Key required/i)).toBeNull();
    first.unmount();

    render(<TestApp initialEntries={["/s5?mode=expert"]} />);
    expect(await screen.findByLabelText("商品 SKU")).toBeVisible();
  });

  it("uploads product reference images and applies S3 motion reference presets", async () => {
    const capturedBriefs: Array<{ reference_images?: string[] }> = [];
    const created = project({
      id: "project-3",
      title: "M5 reference launch",
      current_step_index: 0,
    });
    server.use(
      http.get("/api/desktop/v1/video-projects", () => HttpResponse.json([])),
      http.get("/api/desktop/v1/video-projects/motion-references/presets", () =>
        HttpResponse.json([
          {
            key: "m5_day_in_life_10s",
            label: "Momcozy M5 官方日常动作参考（10s 竖屏）",
            description: "官方日常片段",
            duration_seconds: 10.0,
            motion_video_url: "https://cos.example.com/m5-motion.mp4", // taste-skill-ignore: RFC 2606 reserved domain for fixtures, not user-visible data
          },
        ]),
      ),
      http.post("/api/desktop/v1/video-projects", async ({ request }) => {
        const body = (await request.json()) as {
          brief: { reference_images?: string[] };
        };
        capturedBriefs.push(body.brief);
        return HttpResponse.json(created);
      }),
      http.get("/api/desktop/v1/video-projects/project-3", () =>
        HttpResponse.json(created),
      ),
    );

    const user = userEvent.setup();
    const first = render(<TestApp initialEntries={["/s3"]} />);
    const presetButton = await screen.findByRole("button", {
      name: /选用：Momcozy M5 官方日常动作参考/,
    });
    await user.click(presetButton);
    expect(screen.getByLabelText(/动作参考视频 URL/)).toHaveValue(
      "https://cos.example.com/m5-motion.mp4", // taste-skill-ignore: RFC 2606 reserved domain for fixtures, not user-visible data
    );
    first.unmount();

    render(<TestApp initialEntries={["/s1"]} />);
    await user.type(await screen.findByLabelText("项目标题"), "M5 reference launch");
    await user.type(screen.getByLabelText("商品名称"), "Momcozy M5");
    await user.type(screen.getByLabelText("核心卖点"), "quiet, hands-free");
    await user.type(screen.getByLabelText("使用场景"), "morning kitchen");
    await user.type(screen.getByLabelText("语气"), "warm");
    const imageFile = new File(["fake-png"], "m5.png", { type: "image/png" });
    await user.upload(screen.getByLabelText("上传商品参考图"), imageFile);
    expect(await screen.findByText("m5.png")).toBeVisible();
    await selectDemoFactBinding(user);
    await user.click(screen.getByRole("button", { name: "创建项目" }));

    expect(
      await screen.findByRole("heading", { name: "M5 reference launch" }),
    ).toBeVisible();
    expect(capturedBriefs).toHaveLength(1);
    const images = capturedBriefs[0]?.reference_images ?? [];
    expect(images).toHaveLength(1);
    expect(images[0]?.startsWith("data:image/png;base64,")).toBe(true);
  });

  it("keeps typed form values when the selected scene card is clicked again", async () => {
    server.use(
      http.get("/api/desktop/v1/video-projects", () => HttpResponse.json([])),
    );

    const user = userEvent.setup();
    render(<TestApp initialEntries={["/video-projects"]} />);

    await user.type(await screen.findByLabelText("商品名称"), "Bottle warmer");
    await user.type(screen.getByLabelText("核心卖点"), "fast heating");
    await user.type(screen.getByLabelText("使用场景"), "night feed");
    await user.type(screen.getByLabelText("语气"), "warm");

    await user.click(screen.getByRole("button", { name: "已选择" }));

    expect(screen.getByLabelText("商品名称")).toHaveValue("Bottle warmer");
    expect(screen.getByLabelText("核心卖点")).toHaveValue("fast heating");
    expect(screen.getByLabelText("使用场景")).toHaveValue("night feed");
    expect(screen.getByLabelText("语气")).toHaveValue("warm");

    const otherSceneButtons = screen.getAllByRole("button", {
      name: "选择此场景",
    });
    await user.click(otherSceneButtons[0]);

    expect(await screen.findByLabelText("品牌资料")).toBeVisible();
  });

  it("navigates to the scene route when a different scene card is clicked", async () => {
    server.use(
      http.get("/api/desktop/v1/video-projects", () => HttpResponse.json([])),
    );

    const user = userEvent.setup();
    render(<TestApp initialEntries={["/video-projects"]} />);

    expect(document.querySelector("a.brand")?.className).toContain("active");

    const selectButtons = await screen.findAllByRole("button", {
      name: "选择此场景",
    });
    await user.click(selectButtons[1]);

    expect(await screen.findByLabelText("要植入的商品")).toBeVisible();
    expect(document.querySelector("a.brand")?.className).not.toContain(
      "active",
    );
  });

  it("shows a notice and the default scene when the scene param is unknown", async () => {
    server.use(
      http.get("/api/desktop/v1/video-projects", () => HttpResponse.json([])),
    );

    render(<TestApp initialEntries={["/video-projects?scene=bogus"]} />);

    expect(await screen.findByText("未知场景，已显示默认场景")).toBeVisible();
    expect(await screen.findByLabelText("商品名称")).toBeVisible();
  });

  it("rejects reference images over 2 MiB with an inline error", async () => {
    server.use(
      http.get("/api/desktop/v1/video-projects", () => HttpResponse.json([])),
    );

    const user = userEvent.setup();
    render(<TestApp initialEntries={["/s1"]} />);

    const oversized = new File(
      [new Uint8Array(2 * 1024 * 1024 + 1)],
      "huge.png",
      { type: "image/png" },
    );
    await user.upload(await screen.findByLabelText("上传商品参考图"), oversized);

    const inlineError = await screen.findByText(/本次未添加/);
    expect(inlineError).toHaveTextContent("超过 2 MiB");
    expect(screen.queryByText("huge.png")).toBeNull();
  });

  it("removes a single reference image without dropping the others", async () => {
    server.use(
      http.get("/api/desktop/v1/video-projects", () => HttpResponse.json([])),
    );

    const user = userEvent.setup();
    render(<TestApp initialEntries={["/s1"]} />);

    const first = new File(["first"], "first.png", { type: "image/png" });
    const second = new File(["second"], "second.png", { type: "image/png" });
    await user.upload(await screen.findByLabelText("上传商品参考图"), [
      first,
      second,
    ]);

    expect(await screen.findByText("first.png")).toBeVisible();
    expect(screen.getByText("second.png")).toBeVisible();

    await user.click(
      screen.getByRole("button", { name: "移除参考图 first.png" }),
    );

    expect(screen.queryByText("first.png")).toBeNull();
    expect(screen.getByText("second.png")).toBeVisible();
  });

  it("clears reference images when the scene changes so they cannot leak into another scene's payload", async () => {
    const capturedBriefs: Array<{ reference_images?: string[] }> = [];
    const created = project({
      id: "project-4",
      title: "S2 campaign",
      scene_key: "brand_campaign",
      current_step_index: 0,
    });
    server.use(
      http.get("/api/desktop/v1/video-projects", () => HttpResponse.json([])),
      http.post("/api/desktop/v1/video-projects", async ({ request }) => {
        const body = (await request.json()) as {
          brief: { reference_images?: string[] };
        };
        capturedBriefs.push(body.brief);
        return HttpResponse.json(created);
      }),
      http.get("/api/desktop/v1/video-projects/project-4", () =>
        HttpResponse.json(created),
      ),
    );

    const user = userEvent.setup();
    render(<TestApp initialEntries={["/s1"]} />);

    const imageFile = new File(["fake-png"], "stale.png", {
      type: "image/png",
    });
    await user.upload(
      await screen.findByLabelText("上传商品参考图"),
      imageFile,
    );
    const chip = await screen.findByText("stale.png");
    expect(chip).toBeVisible();
    const previewUrl = (
      chip.closest(".reference-image-chip")?.querySelector("img") as
        | HTMLImageElement
        | undefined
    )?.src;
    expect(previewUrl).toBeDefined();

    const selectButtons = screen.getAllByRole("button", {
      name: "选择此场景",
    });
    await user.click(selectButtons[0]);

    expect(await screen.findByLabelText("品牌资料")).toBeVisible();
    expect(screen.queryByText("stale.png")).toBeNull();
    expect(URL.revokeObjectURL).toHaveBeenCalledWith(previewUrl);

    await user.type(screen.getByLabelText("项目标题"), "S2 campaign");
    await user.type(screen.getByLabelText("品牌资料"), "Momcozy");
    await user.type(screen.getByLabelText("活动主题"), "Winter launch");
    await user.type(screen.getByLabelText("核心信息"), "Warm feeding");
    await user.type(screen.getByLabelText("目标受众"), "New parents");
    await selectDemoFactBinding(user);
    await user.click(screen.getByRole("button", { name: "创建项目" }));

    expect(
      await screen.findByRole("heading", { name: "S2 campaign" }),
    ).toBeVisible();
    expect(capturedBriefs).toHaveLength(1);
    expect(capturedBriefs[0]).not.toHaveProperty("reference_images");
  });

  it("marks fast_mode completed projects as lacking human review", async () => {
    server.use(
      http.get("/api/desktop/v1/video-projects", () =>
        HttpResponse.json([
          project({
            id: "project-fast",
            scene_key: "fast_mode",
            title: "Fast clip",
            status: "completed",
            current_step_index: 1,
          }),
          project({
            id: "project-normal",
            title: "Reviewed clip",
            status: "completed",
            current_step_index: 3,
          }),
        ]),
      ),
    );

    render(<TestApp initialEntries={["/video-projects"]} />);

    const fastCard = (await screen.findByText("Fast clip")).closest("a");
    const normalCard = (await screen.findByText("Reviewed clip")).closest("a");

    expect(fastCard).not.toBeNull();
    expect(normalCard).not.toBeNull();
    expect(fastCard).toHaveTextContent("已完成 · 未经人工评审");
    expect(normalCard).toHaveTextContent("已完成");
    expect(normalCard).not.toHaveTextContent("未经人工评审");
  });

  it("blocks S3 creation before submit when motion_video_url is required and missing", async () => {
    let posts = 0;
    const created = project({
      id: "project-s3",
      scene_key: "influencer_remix",
      title: "S3 launch",
    });
    server.use(
      http.get("/api/desktop/v1/video-projects", () => HttpResponse.json([])),
      http.get("/api/desktop/v1/video-projects/motion-references/presets", () => HttpResponse.json([])),
      http.post("/api/desktop/v1/video-projects", () => {
        posts += 1;
        return HttpResponse.json(created, { status: 201 });
      }),
      http.get("/api/desktop/v1/video-projects/project-s3", () => HttpResponse.json(created)),
    );

    const user = userEvent.setup();
    render(<TestApp initialEntries={["/s3"]} />);

    await user.type(await screen.findByLabelText("项目标题"), "S3 launch");
    await user.type(screen.getByLabelText("要植入的商品"), "Bottle warmer");
    await user.type(screen.getByLabelText("网红名称"), "Creator");
    await user.type(screen.getByLabelText("商品链接"), "https://example.com/product");
    await user.type(screen.getByLabelText("行动引导文案"), "Shop now");

    expect(
      screen.getByText(/当前 S3 主模型需要动作参考视频 URL（必填）/),
    ).toBeVisible();
    expect(screen.getByRole("button", { name: "创建项目" })).toBeDisabled();
    expect(posts).toBe(0);

    await user.type(
      screen.getByLabelText(/动作参考视频 URL/),
      "https://example.com/motion.mp4",
    );
    await selectDemoFactBinding(user);
    expect(screen.getByRole("button", { name: "创建项目" })).toBeEnabled();
    await user.click(screen.getByRole("button", { name: "创建项目" }));
    expect(await screen.findByRole("heading", { name: "S3 launch" })).toBeVisible();
    expect(posts).toBe(1);
  });

  it("allows S3 creation without motion_video_url when marked optional by the scene API", async () => {
    const optionalScenes = scenes().map((scene) =>
      scene.key === "influencer_remix"
        ? {
            ...scene,
            inputs: scene.inputs.map((input) =>
              input.key === "motion_video_url" ? { ...input, required: false } : input,
            ),
          }
        : scene,
    );
    let posts = 0;
    const created = project({
      id: "project-s3-opt",
      scene_key: "influencer_remix",
      title: "S3 optional launch",
    });
    server.use(
      http.get("/api/desktop/v1/video-scenes", () => HttpResponse.json(optionalScenes)),
      http.get("/api/desktop/v1/video-projects", () => HttpResponse.json([])),
      http.get("/api/desktop/v1/video-projects/motion-references/presets", () => HttpResponse.json([])),
      http.post("/api/desktop/v1/video-projects", () => {
        posts += 1;
        return HttpResponse.json(created, { status: 201 });
      }),
      http.get("/api/desktop/v1/video-projects/project-s3-opt", () => HttpResponse.json(created)),
    );

    const user = userEvent.setup();
    render(<TestApp initialEntries={["/s3"]} />);

    await user.type(await screen.findByLabelText("项目标题"), "S3 optional launch");
    await user.type(screen.getByLabelText("要植入的商品"), "Bottle warmer");
    await user.type(screen.getByLabelText("网红名称"), "Creator");
    await user.type(screen.getByLabelText("商品链接"), "https://example.com/product");
    await user.type(screen.getByLabelText("行动引导文案"), "Shop now");

    expect(
      screen.queryByText(/当前 S3 主模型需要动作参考视频 URL（必填）/),
    ).not.toBeInTheDocument();
    await selectDemoFactBinding(user);
    expect(screen.getByRole("button", { name: "创建项目" })).toBeEnabled();
    await user.click(screen.getByRole("button", { name: "创建项目" }));
    expect(await screen.findByRole("heading", { name: "S3 optional launch" })).toBeVisible();
    expect(posts).toBe(1);
  });

  it("blocks S1 creation without confirmed fact snapshot and links to product facts when ineligible", async () => {
    server.use(
      http.get("/api/desktop/v1/video-projects", () => HttpResponse.json([])),
      http.get(`/api/desktop/v1/products/${DEMO_PRODUCT_ID}/snapshots`, () =>
        HttpResponse.json([
          {
            snapshot: {
              id: "snap-empty",
              source_id: DEMO_PRODUCT_ID,
              title: "Bottle warmer",
              description: "Draft only",
              category_path: [],
              images: [],
              price_amount: null,
              price_currency: null,
              canonical_digest: "0000111122223333",
              created_at: NOW,
            },
            facts: [],
            confirmed_fact_count: 0,
            locked_fact_count: 0,
            eligible_fact_count: 0,
          },
        ]),
      ),
    );
    const user = userEvent.setup();
    render(<TestApp initialEntries={["/s1"]} />);

    await user.type(await screen.findByLabelText("项目标题"), "Unbound S1");
    await user.type(screen.getByLabelText("商品名称"), "Bottle warmer");
    await user.type(screen.getByLabelText("核心卖点"), "fast heating");
    await user.type(screen.getByLabelText("使用场景"), "night feed");
    await user.type(screen.getByLabelText("语气"), "warm");

    expect(screen.getByRole("button", { name: "创建项目" })).toBeDisabled();
    expect(screen.getByText(/S1–S5 场景必须绑定含已确认或已锁定事实的商品快照/)).toBeVisible();

    await user.selectOptions(screen.getByLabelText("关联商品"), DEMO_PRODUCT_ID);
    const confirmLink = await screen.findByRole("link", { name: "前往商品事实页确认事实" });
    expect(confirmLink).toHaveAttribute("href", `/products/${DEMO_PRODUCT_ID}`);
    expect(screen.getByRole("button", { name: "创建项目" })).toBeDisabled();
  });

  it("allows FAST scene creation without binding product facts", async () => {
    let payload: Record<string, unknown> | null = null;
    const created = project({
      id: "project-fast-exempt",
      scene_key: "fast_mode",
      title: "Fast visual test",
      fact_binding_mode: "exempt",
    });
    server.use(
      http.get("/api/desktop/v1/video-projects", () => HttpResponse.json([])),
      http.post("/api/desktop/v1/video-projects", async ({ request }) => {
        payload = (await request.json()) as Record<string, unknown>;
        return HttpResponse.json(created, { status: 201 });
      }),
      http.get("/api/desktop/v1/video-projects/project-fast-exempt", () =>
        HttpResponse.json(created),
      ),
    );
    const user = userEvent.setup();
    render(<TestApp initialEntries={["/s6"]} />);

    await user.type(await screen.findByLabelText("项目标题"), "Fast visual test");
    await user.type(screen.getByLabelText("一句话提示词"), "Warm sunlit room");
    expect(screen.getByRole("button", { name: "创建项目" })).toBeEnabled();
    await user.click(screen.getByRole("button", { name: "创建项目" }));
    expect(await screen.findByRole("heading", { name: "Fast visual test" })).toBeVisible();
    expect(payload).not.toBeNull();
    expect(payload).not.toHaveProperty("product_id");
    expect(payload).not.toHaveProperty("fact_snapshot_id");
  });

  it("parses and displays reason_code and message from a Soul ErrorEnvelope on create", async () => {
    server.use(
      http.get("/api/desktop/v1/video-projects", () => HttpResponse.json([])),
      http.post("/api/desktop/v1/video-projects", () =>
        HttpResponse.json(
          {
            error: {
              code: "INVALID_REQUEST",
              reason_code: "FACT_BINDING_REQUIRED",
              message: "请先绑定包含已确认或已锁定事实的商品快照。",
            },
            request_id: "req-soul-422",
          },
          { status: 422 },
        ),
      ),
    );
    const user = userEvent.setup();
    render(<TestApp initialEntries={["/s1"]} />);

    await user.type(await screen.findByLabelText("项目标题"), "Soul Envelope S1");
    await user.type(screen.getByLabelText("商品名称"), "Bottle warmer");
    await user.type(screen.getByLabelText("核心卖点"), "fast heating");
    await user.type(screen.getByLabelText("使用场景"), "night feed");
    await user.type(screen.getByLabelText("语气"), "warm");
    await selectDemoFactBinding(user);

    await user.click(screen.getByRole("button", { name: "创建项目" }));
    expect(
      await screen.findByText(
        "FACT_BINDING_REQUIRED：请先绑定包含已确认或已锁定事实的商品快照。",
      ),
    ).toBeVisible();
  });
});
