import { useMutation, useQuery } from "@tanstack/react-query";
import { useEffect, useRef, useState } from "react";
import { Link, useNavigate, useSearchParams } from "react-router-dom";

import {
  ApiProblem,
  api,
  type MediaAssetReuseRole,
  type SceneInput,
  type VideoScene,
} from "../api/client";

const SCENE_ALIASES: Record<string, VideoScene["key"]> = {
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

const SCENE_ROUTES: Record<string, string> = {
  product_direct: "/s1",
  brand_campaign: "/s2",
  influencer_remix: "/s3",
  live_shoot_to_video: "/s4",
  brand_vlog: "/s5",
  fast_mode: "/s6",
};

const REFERENCE_IMAGE_SCENES = new Set([
  "product_direct",
  "brand_campaign",
  "brand_vlog",
  "fast_mode",
]);

const MAX_REFERENCE_IMAGE_COUNT = 4;
const MAX_REFERENCE_IMAGE_BYTES = 2 * 1024 * 1024;

interface ReferenceImage {
  name: string;
  dataUri: string;
  previewUrl: string;
}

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

function resolveSceneKey(raw: string | null | undefined): VideoScene["key"] {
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
  if (error instanceof ApiProblem) {
    if (error.problem.code.startsWith("FACT_")) {
      return `${error.problem.code}：${error.problem.detail}`;
    }
    return error.problem.detail;
  }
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
  const rawSceneParam = initialSceneKey ?? searchParams.get("scene");
  const sceneKey = resolveSceneKey(rawSceneParam);
  const showUnknownSceneNotice =
    rawSceneParam != null &&
    rawSceneParam.trim() !== "" &&
    SCENE_ALIASES[rawSceneParam.trim().toLowerCase()] === undefined;
  const appliedSceneKeyRef = useRef(sceneKey);
  const [title, setTitle] = useState("");
  const [prompt, setPrompt] = useState("");
  const [voiceId, setVoiceId] = useState("");
  const [values, setValues] = useState<Record<string, string>>({});
  const [referenceImages, setReferenceImages] = useState<ReferenceImage[]>([]);
  const [referenceImageError, setReferenceImageError] = useState<string | null>(
    null,
  );
  const [formValidationError, setFormValidationError] = useState<string | null>(
    null,
  );
  const [motionFile, setMotionFile] = useState<File | null>(null);
  const [motionReferenceObjectKey, setMotionReferenceObjectKey] = useState("");
  const [selectedProductId, setSelectedProductId] = useState<string | null>(null);
  const [selectedSnapshotId, setSelectedSnapshotId] = useState<string | null>(null);
  const [selectedFactIds, setSelectedFactIds] = useState<string[] | null>(null);
  const rawReusedAssetId = searchParams.get("reused_asset_id")?.trim() ?? "";
  const rawReusedRole = searchParams.get("role")?.trim() ?? "";
  const validReusedRole: MediaAssetReuseRole | null =
    rawReusedRole === "keyframe_reference" ||
    rawReusedRole === "motion_reference" ||
    rawReusedRole === "source_video"
      ? rawReusedRole
      : null;
  const [dismissedReuseId, setDismissedReuseId] = useState("");
  const activeReusedAssetId =
    rawReusedAssetId && rawReusedAssetId !== dismissedReuseId
      ? rawReusedAssetId
      : "";
  const reusedAssetQuery = useQuery({
    queryKey: ["media-asset-reuse", activeReusedAssetId],
    queryFn: ({ signal }) => api.getMediaAsset(activeReusedAssetId, { signal }),
    enabled: Boolean(activeReusedAssetId),
  });
  const effectiveReusedRole: MediaAssetReuseRole | null =
    validReusedRole ?? reusedAssetQuery.data?.default_reuse_role ?? null;
  const effectiveProductId =
    selectedProductId ?? reusedAssetQuery.data?.product_id ?? "";
  const effectiveSnapshotId =
    selectedSnapshotId ??
    (selectedProductId === null
      ? (reusedAssetQuery.data?.fact_snapshot_id ?? "")
      : "");
  useEffect(() => {
    if (appliedSceneKeyRef.current === sceneKey) return;
    appliedSceneKeyRef.current = sceneKey;
    setValues({});
    setMotionReferenceObjectKey("");
    setFormValidationError(null);
    setReferenceImages((current) => {
      current.forEach((item) => URL.revokeObjectURL(item.previewUrl));
      return [];
    });
    setReferenceImageError(null);
  }, [sceneKey]);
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
  const products = useQuery({
    queryKey: ["products"],
    queryFn: api.listProducts,
  });
  const snapshots = useQuery({
    queryKey: ["product-snapshots", effectiveProductId],
    queryFn: ({ signal }) => api.listProductSnapshots(effectiveProductId, { signal }),
    enabled: Boolean(effectiveProductId),
  });
  const uploadMotion = useMutation({
    mutationFn: (file: File) => api.uploadMotionReference(file),
    onSuccess: (result) => {
      setMotionReferenceObjectKey(result.object_key);
      setValues((current) => ({
        ...current,
        motion_video_url: "",
      }));
      setMotionFile(null);
    },
  });
  const activeSnapshot = snapshots.data?.find(
    (item) => item.snapshot.id === effectiveSnapshotId,
  );
  const eligibleSnapshotFacts =
    activeSnapshot?.facts.filter(
      (fact) =>
        fact.claim_type !== "promotion" &&
        (fact.status === "confirmed" || fact.status === "locked"),
    ) ?? [];
  const effectiveSelectedFactIds =
    selectedFactIds ?? eligibleSnapshotFacts.map((fact) => fact.id);
  const create = useMutation({
    mutationFn: () =>
      api.createVideoProject({
        scene_key: sceneKey,
        title: title.trim(),
        ...(effectiveProductId && effectiveSnapshotId
          ? {
              product_id: effectiveProductId,
              fact_snapshot_id: effectiveSnapshotId,
              selected_fact_ids: effectiveSelectedFactIds,
            }
          : {}),
        ...(activeReusedAssetId &&
        effectiveReusedRole &&
        reusedAssetQuery.data?.reusable
          ? {
              reused_assets: [
                {
                  asset_id: activeReusedAssetId,
                  role: effectiveReusedRole,
                },
              ],
            }
          : {}),
        brief: {
          ...Object.fromEntries(
            (selectedScene?.inputs ?? [])
              .filter((input) => input.kind !== "asset")
              .map((input) => [input.key, inputValue(values[input.key], input)])
              .filter(([, value]) => value !== undefined),
          ),
          ...(motionReferenceObjectKey.trim()
            ? { motion_reference_object_key: motionReferenceObjectKey.trim() }
            : {}),
          ...(prompt.trim() ? { prompt: prompt.trim() } : {}),
          ...(voiceId.trim() ? { voice_id: voiceId.trim() } : {}),
          ...(REFERENCE_IMAGE_SCENES.has(sceneKey) && referenceImages.length > 0
            ? { reference_images: referenceImages.map((item) => item.dataUri) }
            : {}),
        },
      }),
    onSuccess: (project) => navigate(`/video-projects/${project.id}`),
  });

  const referenceImagesRef = useRef(referenceImages);
  useEffect(() => {
    referenceImagesRef.current = referenceImages;
  }, [referenceImages]);
  useEffect(
    () => () => {
      referenceImagesRef.current.forEach((item) =>
        URL.revokeObjectURL(item.previewUrl),
      );
    },
    [],
  );

  function replaceReferenceImages(next: ReferenceImage[]) {
    setReferenceImages((current) => {
      current.forEach((item) => URL.revokeObjectURL(item.previewUrl));
      return next;
    });
  }

  function removeReferenceImage(previewUrl: string) {
    URL.revokeObjectURL(previewUrl);
    setReferenceImages((current) =>
      current.filter((item) => item.previewUrl !== previewUrl),
    );
  }

  function selectReferenceImages(selectedFiles: File[]) {
    if (selectedFiles.length === 0) return;
    if (selectedFiles.length > MAX_REFERENCE_IMAGE_COUNT) {
      setReferenceImageError(
        `一次最多 ${MAX_REFERENCE_IMAGE_COUNT} 张参考图（前端舒适度限制，非服务端要求），本次未添加。`,
      );
      return;
    }
    const oversized = selectedFiles.find(
      (file) => file.size > MAX_REFERENCE_IMAGE_BYTES,
    );
    if (oversized) {
      setReferenceImageError(
        `「${oversized.name}」超过 2 MiB（前端舒适度限制，非服务端要求），本次未添加。`,
      );
      return;
    }
    setReferenceImageError(null);
    const createdUrls: string[] = [];
    void Promise.all(
      selectedFiles.map(async (file) => {
        const dataUri = await readFileAsDataUri(file);
        const previewUrl = URL.createObjectURL(file);
        createdUrls.push(previewUrl);
        return {
          name: file.name,
          dataUri,
          previewUrl,
        };
      }),
    )
      .then(replaceReferenceImages)
      .catch(() => {
        createdUrls.forEach((url) => URL.revokeObjectURL(url));
        setReferenceImageError("参考图读取失败，请重新选择有效的图片文件。");
      });
  }

  const selectedScene = scenes.data?.find((scene) => scene.key === sceneKey);
  const textInputs =
    selectedScene?.inputs.filter((input) => input.kind !== "asset") ?? [];
  const assetInputs =
    selectedScene?.inputs.filter((input) => input.kind === "asset") ?? [];
  const missingInputs = textInputs.filter((input) => {
    if (!input.required) return false;
    if (
      input.key === "motion_video_url" &&
      (motionReferenceObjectKey.trim() ||
        (activeReusedAssetId &&
          effectiveReusedRole === "motion_reference" &&
          reusedAssetQuery.data?.reusable))
    ) {
      return false;
    }
    return !(values[input.key] ?? "").trim();
  });
  const factBindingRequired = selectedScene?.fact_binding_required !== false;
  const hasPartialBinding =
    Boolean(effectiveProductId) !== Boolean(effectiveSnapshotId);
  const hasValidBinding =
    Boolean(effectiveProductId) &&
    Boolean(effectiveSnapshotId) &&
    Boolean(activeSnapshot && activeSnapshot.eligible_fact_count > 0) &&
    effectiveSelectedFactIds.length > 0;
  const factBindingMissing =
    (factBindingRequired && !hasValidBinding) || hasPartialBinding;
  const sceneByKey = new Map(
    (scenes.data ?? []).map((scene) => [scene.key, scene]),
  );

  return (
    <section className="page page-wide video-projects-page">
      <div className="page-heading">
        <div>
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

      {showUnknownSceneNotice && (
        <p className="provider-notice" role="status">
          未知场景，已显示默认场景
        </p>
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
                navigate(SCENE_ROUTES[scene.key] ?? "/video-projects");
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
          if (missingInputs.length > 0) {
            const labels = missingInputs.map((item) => item.label).join("、");
            setFormValidationError(`请先填写必填项：${labels}`);
            return;
          }
          if (factBindingMissing) {
            setFormValidationError(
              "请先选择商品和至少含 1 条已确认/已锁定事实的快照后再创建项目。",
            );
            return;
          }
          setFormValidationError(null);
          create.mutate();
        }}
      >
        <div>
          <h2>建立创作项目</h2>
        </div>
        {activeReusedAssetId && (
          <div className="reused-asset-banner" role="region" aria-label="复用资产来源">
            {reusedAssetQuery.isPending && <span>正在加载要复用的资产…</span>}
            {reusedAssetQuery.isError && (
              <span className="inline-error">
                无法读取待复用资产：{problemMessage(reusedAssetQuery.error)}
              </span>
            )}
            {reusedAssetQuery.data && (
              <>
                <div>
                  <strong>已关联复用资产：</strong>
                  <span>{reusedAssetQuery.data.title}</span>
                  <span>（角色：{effectiveReusedRole ?? "未指定"}）</span>
                </div>
                <div className="muted">
                  来源项目：<code>{reusedAssetQuery.data.source_project_id}</code>
                  {reusedAssetQuery.data.fact_snapshot_id && (
                    <>
                      {" "}
                      · 原事实快照：<code>{reusedAssetQuery.data.fact_snapshot_id}</code>
                    </>
                  )}
                </div>
                {!reusedAssetQuery.data.reusable && (
                  <span className="inline-error">
                    当前资产不满足复用条件（{reusedAssetQuery.data.reuse_block_reason ?? "不可复用"}），创建时不会携带。
                  </span>
                )}
                <div>
                  <button
                    type="button"
                    className="button button-secondary"
                    onClick={() => setDismissedReuseId(activeReusedAssetId)}
                  >
                    取消复用
                  </button>
                </div>
              </>
            )}
          </div>
        )}
        <fieldset className="fact-binding-fieldset">
          <legend>
            关联商品与已确认事实快照
            {factBindingRequired ? "（必选）" : "（快速模式可选）"}
          </legend>
          <label>
            关联商品
            <select
              aria-label="关联商品"
              value={effectiveProductId}
              onChange={(event) => {
                setSelectedProductId(event.target.value);
                setSelectedSnapshotId("");
                setSelectedFactIds(null);
              }}
            >
              <option value="">
                {factBindingRequired ? "请选择商品" : "不绑定商品（纯视觉快速试验）"}
              </option>
              {(products.data ?? []).map((product) => {
                const confirmedCount = product.facts.filter(
                  (fact) =>
                    fact.claim_type !== "promotion" &&
                    (fact.status === "confirmed" || fact.status === "locked"),
                ).length;
                return (
                  <option key={product.product_id} value={product.product_id}>
                    {product.snapshot.title}（{confirmedCount} 条可用事实）
                  </option>
                );
              })}
            </select>
          </label>
          {products.isError && (
            <p className="provider-error">
              商品列表读取失败：{problemMessage(products.error)}
            </p>
          )}
          {products.data?.length === 0 && (
            <p className="provider-notice" role="status">
              还没有可用商品。
              <Link to="/products/new">前往录入商品与事实</Link>
            </p>
          )}
          {effectiveProductId && (
            <label>
              已确认事实快照
              <select
                aria-label="已确认事实快照"
                value={effectiveSnapshotId}
                onChange={(event) => {
                  setSelectedSnapshotId(event.target.value);
                  setSelectedFactIds(null);
                }}
              >
                <option value="">请选择快照</option>
                {(snapshots.data ?? []).map((item) => {
                  const disabled = item.eligible_fact_count === 0;
                  const shortDigest = item.snapshot.canonical_digest.slice(0, 8);
                  return (
                    <option
                      key={item.snapshot.id}
                      value={item.snapshot.id}
                      disabled={disabled}
                    >
                      {shortDigest} · 已确认 {item.confirmed_fact_count} / 已锁定{" "}
                      {item.locked_fact_count}
                      {disabled ? "（无可用事实）" : ""}
                    </option>
                  );
                })}
              </select>
            </label>
          )}
          {snapshots.isError && (
            <p className="provider-error">
              快照列表读取失败：{problemMessage(snapshots.error)}
            </p>
          )}
          {effectiveProductId &&
            snapshots.data &&
            snapshots.data.every((item) => item.eligible_fact_count === 0) && (
              <p className="provider-notice" role="status">
                该商品当前没有含已确认或已锁定事实的快照。
                <Link to={`/products/${effectiveProductId}`}>
                  前往商品事实页确认事实
                </Link>
              </p>
            )}
          {activeSnapshot && eligibleSnapshotFacts.length > 0 && (
            <div className="fact-binding-preview">
              <small>将冻结并校验以下已确认/已锁定事实：</small>
              <ul>
                {eligibleSnapshotFacts.map((fact) => {
                  const checked = effectiveSelectedFactIds.includes(fact.id);
                  return (
                    <li key={fact.id}>
                      <label>
                        <input
                          type="checkbox"
                          checked={checked}
                          onChange={(event) => {
                            const next = event.target.checked
                              ? [...effectiveSelectedFactIds, fact.id]
                              : effectiveSelectedFactIds.filter(
                                  (id) => id !== fact.id,
                                );
                            setSelectedFactIds(next);
                          }}
                        />
                        <span>{fact.claim}</span>
                        <small>（{fact.status === "locked" ? "已锁定" : "已确认"}）</small>
                      </label>
                    </li>
                  );
                })}
              </ul>
            </div>
          )}
          {factBindingRequired && !hasValidBinding && (
            <p className="provider-notice" role="status">
              S1–S5 场景必须绑定含已确认或已锁定事实的商品快照，未确认事实不能进入出片声明。
            </p>
          )}
        </fieldset>
        <label>
          项目标题
          <input
            value={title}
            onChange={(event) => setTitle(event.target.value)}
            placeholder="例如：便携保温杯 9:16 商品直拍"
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
                  required={
                    input.required &&
                    !(
                      input.key === "motion_video_url" &&
                      motionReferenceObjectKey.trim()
                    )
                  }
                />
              )}
            </label>
            {input.key === "motion_video_url" && (
              <div className="motion-reference-controls">
                {input.required &&
                  !(values[input.key] ?? "").trim() &&
                  !motionReferenceObjectKey.trim() && (
                    <p className="provider-notice" role="status">
                      当前 S3 主模型需要动作参考视频，请上传动作参考视频、选用本工作区预设或填写公开 HTTPS 链接后再创建项目。
                    </p>
                  )}
                {motionReferenceObjectKey.trim() && (
                  <p className="provider-hint" role="status">
                    已绑定工作区动作参考对象：<code>{motionReferenceObjectKey}</code>（执行期实时签发短效地址）{" "}
                    <button
                      className="button button-secondary"
                      type="button"
                      onClick={() => setMotionReferenceObjectKey("")}
                    >
                      清除
                    </button>
                  </p>
                )}
                {(motionPresets.data ?? []).length === 0 ? (
                  <p className="provider-hint">
                    当前工作区暂无动作参考预设。请直接上传 MP4/MOV/WEBM/M4V 视频文件，或填写公开 HTTPS 动作参考链接。
                  </p>
                ) : (
                  <div className="motion-reference-actions">
                    {(motionPresets.data ?? []).map((preset) => (
                      <button
                        key={preset.key}
                        className="button button-secondary"
                        type="button"
                        onClick={() => {
                          setMotionReferenceObjectKey(preset.object_key);
                          setValues((current) => ({
                            ...current,
                            motion_video_url: "",
                          }));
                        }}
                      >
                        选用：{preset.label}
                      </button>
                    ))}
                  </div>
                )}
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
            商品参考图（可选，最多 {MAX_REFERENCE_IMAGE_COUNT} 张，每张不超过 2 MiB）
            <input
              type="file"
              aria-label="上传商品参考图"
              accept="image/png,image/jpeg,image/webp"
              multiple
              onChange={(event) => {
                selectReferenceImages(Array.from(event.target.files ?? []));
                event.target.value = "";
              }}
            />
            {referenceImageError && (
              <small className="provider-error">{referenceImageError}</small>
            )}
            {referenceImages.length > 0 && (
              <div className="reference-image-chips">
                {referenceImages.map((item) => (
                  <span key={item.previewUrl} className="reference-image-chip">
                    <img
                      className="reference-image-thumb"
                      src={item.previewUrl}
                      alt={item.name}
                    />
                    <span>{item.name}</span>
                    <button
                      type="button"
                      aria-label={`移除参考图 ${item.name}`}
                      onClick={() => removeReferenceImage(item.previewUrl)}
                    >
                      ×
                    </button>
                  </span>
                ))}
                <button
                  type="button"
                  className="button button-secondary"
                  onClick={() => replaceReferenceImages([])}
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
              factBindingMissing ||
              !selectedScene ||
              create.isPending
            }
          >
            {create.isPending ? "创建中…" : "创建项目"}
          </button>
        </div>
        {formValidationError && (
          <p className="provider-error" role="alert">
            {formValidationError}
          </p>
        )}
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
