import { useMutation, useQuery } from "@tanstack/react-query";
import { useState } from "react";
import { Link, useNavigate, useSearchParams } from "react-router-dom";

import { ApiProblem, api, type SceneInput } from "../api/client";

const SCENE_ALIASES: Record<string, string> = {
  s1: "product_direct",
  product_direct: "product_direct",
  s2: "brand_campaign",
  brand_campaign: "brand_campaign",
  s3: "influencer_remix",
  influencer_remix: "influencer_remix",
  s4: "live_shoot_to_video",
  live_shoot_to_video: "live_shoot_to_video",
  s5: "brand_vlog",
  brand_vlog: "brand_vlog",
  s6: "fast_mode",
  fast: "fast_mode",
  fast_mode: "fast_mode",
};

const REFERENCE_IMAGE_SCENES = new Set([
  "product_direct",
  "brand_campaign",
  "brand_vlog",
  "fast_mode",
]);

function readFileAsDataUri(file: File): Promise<string> {
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => {
      if (typeof reader.result === "string") {
        resolve(reader.result);
      } else {
        reject(new Error("无法读取参考图"));
      }
    };
    reader.onerror = () => reject(new Error("无法读取参考图"));
    reader.readAsDataURL(file);
  });
}

function resolveSceneKey(raw: string | null | undefined): string {
  if (!raw) return "product_direct";
  return SCENE_ALIASES[raw.trim().toLowerCase()] ?? "product_direct";
}

const STATUS_LABELS: Record<string, string> = {
  draft: "草稿",
  running: "进行中",
  awaiting_approval: "等待审批",
  completed: "已完成",
  failed: "已失败",
};

function projectStatusLabel(sceneKey: string, status: string): string {
  const label = STATUS_LABELS[status] ?? status;
  if (sceneKey === "fast_mode" && status === "completed") {
    return `${label} · 未经人工评审`;
  }
  return label;
}

function problemMessage(error: unknown): string | null {
  if (error instanceof ApiProblem) return error.problem.detail;
  if (error instanceof Error) return error.message;
  return null;
}

function inputValue(value: string | undefined, input: SceneInput): unknown {
  const trimmed = (value ?? "").trim();
  if (!trimmed) return undefined;
  if (input.kind !== "list") return trimmed;
  return trimmed
    .split(/[\n,，]/)
    .map((item) => item.trim())
    .filter(Boolean);
}

export function VideoProjectsPage({
  initialSceneKey,
}: {
  initialSceneKey?: string;
} = {}) {
  const navigate = useNavigate();
  const [searchParams] = useSearchParams();
  const requestedScene = resolveSceneKey(
    initialSceneKey ?? searchParams.get("scene"),
  );
  const [selectedOverride, setSelectedOverride] = useState<{
    fromRoute: string;
    sceneKey: string;
  } | null>(null);
  const sceneKey =
    selectedOverride?.fromRoute === requestedScene
      ? selectedOverride.sceneKey
      : requestedScene;
  const [title, setTitle] = useState("");
  const [prompt, setPrompt] = useState("");
  const [voiceId, setVoiceId] = useState("");
  const [values, setValues] = useState<Record<string, string>>({});
  const [referenceImages, setReferenceImages] = useState<
    Array<{ name: string; dataUri: string }>
  >([]);
  const [motionFile, setMotionFile] = useState<File | null>(null);
  const scenes = useQuery({
    queryKey: ["video-scenes"],
    queryFn: api.listVideoScenes,
  });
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
  const motionPresets = useQuery({
    queryKey: ["motion-reference-presets"],
    queryFn: api.listMotionReferencePresets,
    enabled: sceneKey === "influencer_remix",
  });
  const uploadMotion = useMutation({
    mutationFn: (file: File) => api.uploadMotionReference(file),
    onSuccess: (result) => {
      setValues((current) => ({
        ...current,
        motion_video_url: result.motion_video_url,
      }));
      setMotionFile(null);
    },
  });
  const create = useMutation({
    mutationFn: () =>
      api.createVideoProject({
        scene_key: sceneKey,
        title: title.trim(),
        brief: {
          ...Object.fromEntries(
            (selectedScene?.inputs ?? [])
              .filter((input) => input.kind !== "asset")
              .map((input) => [input.key, inputValue(values[input.key], input)])
              .filter(([, value]) => value !== undefined),
          ),
          ...(prompt.trim() ? { prompt: prompt.trim() } : {}),
          ...(voiceId.trim() ? { voice_id: voiceId.trim() } : {}),
          ...(referenceImages.length > 0
            ? { reference_images: referenceImages.map((item) => item.dataUri) }
            : {}),
        },
      }),
    onSuccess: (project) => navigate(`/video-projects/${project.id}`),
  });

  const selectedScene = scenes.data?.find((scene) => scene.key === sceneKey);
  const textInputs =
    selectedScene?.inputs.filter((input) => input.kind !== "asset") ?? [];
  const assetInputs =
    selectedScene?.inputs.filter((input) => input.kind === "asset") ?? [];
  const missingInputs = textInputs.filter(
    (input) => input.required && !(values[input.key] ?? "").trim(),
  );
  const sceneByKey = new Map(
    (scenes.data ?? []).map((scene) => [scene.key, scene]),
  );

  return (
    <section className="page page-wide video-projects-page">
      <div className="page-heading">
        <div>
          <p className="eyebrow">SHORT VIDEO FACTORY</p>
          <h1>视频创作场景</h1>
          <p>
            选择 S1-S6 场景，建立可审计的步骤链。文本、图像、视频、TTS 与合成均使用真实
            provider；S3/S4 需要先创建项目，再上传源视频或实拍素材。
          </p>
        </div>
      </div>

      {scenes.isPending && <div className="state-card">正在读取场景目录…</div>}
      {scenes.isError && (
        <div className="state-card state-error">
          场景目录读取失败：{problemMessage(scenes.error)}
        </div>
      )}

      <div className="scene-grid">
        {(scenes.data ?? []).map((scene) => (
          <article
            key={scene.key}
            className={`scene-card ${
              sceneKey === scene.key ? "scene-card-active" : ""
            }`}
          >
            <span>{scene.code}</span>
            <h2>{scene.label}</h2>
            <p>{scene.description}</p>
            <button
              type="button"
              onClick={() => {
                if (scene.key === sceneKey) return;
                setSelectedOverride({
                  fromRoute: requestedScene,
                  sceneKey: scene.key,
                });
                setValues({});
              }}
            >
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
        {textInputs.map((input) => (
          <div key={input.key} className="scene-input-group">
            <label>
              {input.label}
              {!input.required ? "（可选）" : ""}
              {input.kind === "list" ? (
                <textarea
                  value={values[input.key] ?? ""}
                  onChange={(event) =>
                    setValues((current) => ({
                      ...current,
                      [input.key]: event.target.value,
                    }))
                  }
                  rows={2}
                  placeholder="每行一个，或用逗号分隔"
                  required={input.required}
                />
              ) : (
                <input
                  value={values[input.key] ?? ""}
                  onChange={(event) =>
                    setValues((current) => ({
                      ...current,
                      [input.key]: event.target.value,
                    }))
                  }
                  placeholder={`填写${input.label}`}
                  required={input.required}
                />
              )}
            </label>
            {input.key === "motion_video_url" && (
              <div className="motion-reference-controls">
                <div className="motion-reference-actions">
                  {(motionPresets.data ?? []).map((preset) => (
                    <button
                      key={preset.key}
                      className="button button-secondary"
                      type="button"
                      onClick={() =>
                        setValues((current) => ({
                          ...current,
                          motion_video_url: preset.motion_video_url,
                        }))
                      }
                    >
                      选用：{preset.label}
                    </button>
                  ))}
                </div>
                <div className="voice-input-row">
                  <input
                    type="file"
                    aria-label="上传动作参考视频"
                    accept="video/mp4,video/quicktime,video/webm,video/x-m4v"
                    onChange={(event) =>
                      setMotionFile(event.target.files?.[0] ?? null)
                    }
                  />
                  <button
                    className="button button-secondary"
                    type="button"
                    disabled={!motionFile || uploadMotion.isPending}
                    onClick={() => {
                      if (motionFile) uploadMotion.mutate(motionFile);
                    }}
                  >
                    {uploadMotion.isPending ? "上传中…" : "上传动作参考视频"}
                  </button>
                </div>
                {problemMessage(uploadMotion.error) && (
                  <small className="provider-error">
                    动作参考上传失败：{problemMessage(uploadMotion.error)}
                  </small>
                )}
              </div>
            )}
          </div>
        ))}
        {REFERENCE_IMAGE_SCENES.has(sceneKey) && (
          <label>
            商品参考图（可选，最多 4 张）
            <input
              type="file"
              aria-label="上传商品参考图"
              accept="image/png,image/jpeg,image/webp"
              multiple
              onChange={(event) => {
                const selectedFiles = Array.from(
                  event.target.files ?? [],
                ).slice(0, 4);
                void Promise.all(
                  selectedFiles.map(async (file) => ({
                    name: file.name,
                    dataUri: await readFileAsDataUri(file),
                  })),
                ).then((loaded) => setReferenceImages(loaded));
              }}
            />
            {referenceImages.length > 0 && (
              <div className="reference-image-chips">
                {referenceImages.map((item, idx) => (
                  <span key={`${item.name}-${idx}`}>{item.name}</span>
                ))}
                <button
                  type="button"
                  className="button button-secondary"
                  onClick={() => setReferenceImages([])}
                >
                  清空参考图
                </button>
              </div>
            )}
          </label>
        )}
        {assetInputs.map((input) => (
          <p className="provider-notice" key={input.key}>
            该场景需要{input.label}。先创建项目，再到项目页上传素材后运行。
          </p>
        ))}
        <label>
          补充说明（可选）
          <textarea
            value={prompt}
            onChange={(event) => setPrompt(event.target.value)}
            rows={3}
            placeholder="补充视觉方向、参考描述或额外限制"
          />
        </label>
        <label>
          配音音色 ID（可选）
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
        {voices.data && <p className="provider-hint">{voices.data.warning}</p>}
        {voices.isError && (
          <p className="provider-error">
            音色读取失败：{problemMessage(voices.error)}
          </p>
        )}
        <div className="form-actions">
          <button
            className="button button-primary"
            type="submit"
            disabled={
              !title.trim() ||
              missingInputs.length > 0 ||
              !selectedScene ||
              create.isPending
            }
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
          <p>先选择场景并填写必填输入，建立第一个 S1-S6 项目。</p>
        </div>
      )}
      <div className="video-project-list">
        {projects.data?.map((project) => {
          const scene = sceneByKey.get(project.scene_key);
          return (
            <Link
              key={project.id}
              className="video-project-card"
              to={`/video-projects/${project.id}`}
            >
              <div>
                <span>{scene?.code ?? "S?"}</span>
                <strong>{project.title}</strong>
              </div>
              <p>{scene?.label ?? project.scene_key}</p>
              <footer>
                <span>
                  {projectStatusLabel(project.scene_key, project.status)}
                </span>
                <span>
                  {Math.min(project.current_step_index, project.steps.length)} /{" "}
                  {project.steps.length}
                </span>
              </footer>
            </Link>
          );
        })}
      </div>
    </section>
  );
}
