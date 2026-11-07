import { useMutation, useQuery } from "@tanstack/react-query";
import { useState } from "react";
import { Link, useNavigate } from "react-router-dom";

import { ApiProblem, api } from "../api/client";

const SCENES = [
  { key: "product_direct", code: "S1", label: "商品直拍" },
  { key: "brand_campaign", code: "S2", label: "品牌宣传片" },
  { key: "influencer_remix", code: "S3", label: "网红二创" },
  { key: "live_shoot_to_video", code: "S4", label: "实拍素材生成" },
  { key: "brand_vlog", code: "S5", label: "品牌VLOG" },
  { key: "fast_mode", code: "FAST", label: "快速模式" },
];

const STATUS_LABELS: Record<string, string> = {
  draft: "草稿",
  running: "进行中",
  awaiting_approval: "等待审批",
  completed: "已完成",
  failed: "已失败",
};

function problemMessage(error: unknown): string | null {
  if (error instanceof ApiProblem) return error.problem.detail;
  if (error instanceof Error) return error.message;
  return null;
}

export function VideoProjectsPage() {
  const navigate = useNavigate();
  const [sceneKey, setSceneKey] = useState("product_direct");
  const [title, setTitle] = useState("");
  const [prompt, setPrompt] = useState("");
  const [voiceId, setVoiceId] = useState("");
  const projects = useQuery({
    queryKey: ["video-projects"],
    queryFn: api.listVideoProjects,
  });
  const voices = useQuery({
    queryKey: ["tencent-mps-voices"],
    queryFn: api.listTencentMpsVoices,
    enabled: false,
    retry: false,
  });
  const create = useMutation({
    mutationFn: () =>
      api.createVideoProject({
        scene_key: sceneKey,
        title: title.trim(),
        brief: {
          ...(prompt.trim() ? { prompt: prompt.trim() } : {}),
          ...(voiceId.trim() ? { voice_id: voiceId.trim() } : {}),
        },
      }),
    onSuccess: (project) => navigate(`/video-projects/${project.id}`),
  });

  return (
    <section className="page page-wide video-projects-page">
      <div className="page-heading">
        <div>
          <p className="eyebrow">SHORT VIDEO FACTORY</p>
          <h1>视频创作场景</h1>
          <p>
            选择 S1-S6 场景，建立可审计的步骤链。文本、视频与合成已接入真实
            provider；图像步骤待服务开通，TTS 使用腾讯云 MPS。
          </p>
        </div>
      </div>

      <div className="scene-grid">
        {SCENES.map((scene) => (
          <article
            key={scene.key}
            className={`scene-card ${sceneKey === scene.key ? "scene-card-active" : ""}`}
          >
            <span>{scene.code}</span>
            <h2>{scene.label}</h2>
            <button type="button" onClick={() => setSceneKey(scene.key)}>
              {sceneKey === scene.key ? "已选择" : "选择此场景"}
            </button>
          </article>
        ))}
      </div>

      <form
        className="editor-form video-project-form"
        onSubmit={(event) => {
          event.preventDefault();
          create.mutate();
        }}
      >
        <div>
          <p className="eyebrow">NEW PROJECT</p>
          <h2>建立创作项目</h2>
        </div>
        <label>
          项目标题
          <input
            value={title}
            onChange={(event) => setTitle(event.target.value)}
            placeholder="例如：Momcozy 温奶器 9:16 商品直拍"
            required
          />
        </label>
        <label>
          创作 brief
          <textarea
            value={prompt}
            onChange={(event) => setPrompt(event.target.value)}
            rows={4}
            placeholder="商品、卖点、使用场景、语气；S3/S4 可写素材要求"
          />
        </label>
        <label>
          配音音色 ID（S1-S5 可选）
          <div className="voice-input-row">
            <input
              value={voiceId}
              onChange={(event) => setVoiceId(event.target.value)}
              placeholder="例如：5mZxJZhSmJTjL7GoYfYI"
              list="mps-voices"
              spellCheck={false}
            />
            <button
              className="button button-secondary"
              type="button"
              onClick={() => void voices.refetch()}
              disabled={voices.isFetching}
            >
              {voices.isFetching ? "查询中…" : "查询音色"}
            </button>
          </div>
          <datalist id="mps-voices">
            {voices.data?.voices.map((voice) => (
              <option key={voice.voice_id} value={voice.voice_id}>
                {voice.name}
                {voice.compatible ? " · 已验证" : ""}
              </option>
            ))}
          </datalist>
        </label>
        {voices.data && (
          <p className="provider-hint">{voices.data.warning}</p>
        )}
        {voices.isError && (
          <p className="provider-error">
            音色读取失败：{problemMessage(voices.error)}
          </p>
        )}
        <div className="form-actions">
          <button
            className="button button-primary"
            type="submit"
            disabled={!title.trim() || create.isPending}
          >
            {create.isPending ? "创建中…" : "创建项目"}
          </button>
        </div>
        {problemMessage(create.error) && (
          <p className="provider-error">{problemMessage(create.error)}</p>
        )}
      </form>

      {projects.isPending && <div className="state-card">正在读取视频项目…</div>}
      {projects.isError && (
        <div className="state-card state-error">
          视频项目读取失败：{problemMessage(projects.error)}
        </div>
      )}
      {projects.data?.length === 0 && (
        <div className="empty-state">
          <span>00</span>
          <h2>还没有视频项目</h2>
          <p>先选择场景并填写 brief，建立第一个 S1-S6 项目。</p>
        </div>
      )}
      <div className="video-project-list">
        {projects.data?.map((project) => (
          <Link
            key={project.id}
            className="video-project-card"
            to={`/video-projects/${project.id}`}
          >
            <div>
              <span>{SCENES.find((scene) => scene.key === project.scene_key)?.code ?? "S?"}</span>
              <strong>{project.title}</strong>
            </div>
            <p>{SCENES.find((scene) => scene.key === project.scene_key)?.label}</p>
            <footer>
              <span>{STATUS_LABELS[project.status] ?? project.status}</span>
              <span>
                {Math.min(project.current_step_index, project.steps.length)} / {project.steps.length}
              </span>
            </footer>
          </Link>
        ))}
      </div>
    </section>
  );
}
