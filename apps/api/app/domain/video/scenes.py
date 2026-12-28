from dataclasses import dataclass
from enum import StrEnum

from app.domain.providers.credentials import ProviderKind
from app.domain.video.assets import AssetKind

DEFAULT_TTS_MODEL = "tts-l1-v3"
DEFAULT_TTS_PROVIDER = "tencent_mps"


class SceneKey(StrEnum):
    S1_PRODUCT_DIRECT = "product_direct"
    S2_BRAND_CAMPAIGN = "brand_campaign"
    S3_INFLUENCER_REMIX = "influencer_remix"
    S4_LIVE_SHOOT = "live_shoot_to_video"
    S5_BRAND_VLOG = "brand_vlog"
    FAST_MODE = "fast_mode"


class StepKey(StrEnum):
    STRATEGY = "strategy"
    SCRIPTS = "scripts"
    COMPLIANCE = "compliance"
    STORYBOARDS = "storyboards"
    KEYFRAME_IMAGES = "keyframe_images"
    VIDEO_PROMPTS = "video_prompts"
    THUMBNAIL_PROMPTS = "thumbnail_prompts"
    VIDEO_ANALYSIS = "video_analysis"
    CHARACTER_IDENTITY = "character_identity"
    REMIX_SCRIPT = "remix_script"
    VLOG_STRATEGY = "vlog_strategy"
    SEEDANCE_CLIPS = "seedance_clips"
    TTS_AUDIO = "tts_audio"
    THUMBNAIL_IMAGES = "thumbnail_images"
    ASSEMBLE_FINAL = "assemble_final"
    AUDIT = "audit"
    FAST_DRAFT = "fast_draft"


class GateKey(StrEnum):
    SCRIPT = "script"
    KEYFRAME = "keyframe"
    CLIP = "clip"
    FINAL = "final"


class SceneInputKind(StrEnum):
    TEXT = "text"
    LIST = "list"
    ASSET = "asset"


@dataclass(frozen=True, slots=True)
class SceneInputSpec:
    key: str
    label: str
    kind: SceneInputKind = SceneInputKind.TEXT
    asset_kind: str | None = None
    required: bool = True


@dataclass(frozen=True, slots=True)
class SceneStep:
    key: StepKey
    label: str
    provider_kind: ProviderKind | None
    gate_after: GateKey | None = None
    asset_kind: AssetKind | None = None


@dataclass(frozen=True, slots=True)
class SceneDefinition:
    key: SceneKey
    code: str
    label: str
    description: str
    inputs: tuple[SceneInputSpec, ...]
    steps: tuple[SceneStep, ...]
    fact_binding_required: bool = True

    @property
    def required_inputs(self) -> tuple[str, ...]:
        return tuple(item.key for item in self.inputs)

    @property
    def gates(self) -> tuple[GateKey, ...]:
        return tuple(step.gate_after for step in self.steps if step.gate_after is not None)


def _input(
    key: str,
    label: str,
    kind: SceneInputKind = SceneInputKind.TEXT,
    asset_kind: str | None = None,
    required: bool = True,
) -> SceneInputSpec:
    return SceneInputSpec(
        key=key,
        label=label,
        kind=kind,
        asset_kind=asset_kind,
        required=required,
    )


def missing_brief_inputs(
    scene: SceneKey,
    brief: dict[str, object],
    *,
    motion_video_required: bool = False,
) -> tuple[str, ...]:
    missing: list[str] = []
    for item in scene_definition(scene).inputs:
        required = item.required or (
            item.key == "motion_video_url" and motion_video_required
        )
        if item.kind is SceneInputKind.ASSET or not required:
            continue
        value = brief.get(item.key)
        if item.key == "motion_video_url":
            object_key = brief.get("motion_reference_object_key")
            if isinstance(object_key, str) and object_key.strip():
                continue
            reused_assets = brief.get("reused_assets")
            if isinstance(reused_assets, list) and any(
                isinstance(entry, dict) and entry.get("role") == "motion_reference"
                for entry in reused_assets
            ):
                continue
        if item.key == "selling_points":
            pending_pid = brief.get("pending_product_id")
            if isinstance(pending_pid, str) and pending_pid.strip():
                continue
        if isinstance(value, str) and value.strip():
            continue
        if isinstance(value, (list, tuple)) and any(
            isinstance(entry, str) and entry.strip() for entry in value
        ):
            continue
        missing.append(item.key)
    return tuple(missing)


_TEXT = ProviderKind.TEXT
_IMAGE = ProviderKind.IMAGE
_VIDEO = ProviderKind.VIDEO
_VOICE = ProviderKind.VOICE

_STRATEGY = SceneStep(StepKey.STRATEGY, "生成内容策略", _TEXT)
_SCRIPTS = SceneStep(StepKey.SCRIPTS, "撰写视频脚本", _TEXT, GateKey.SCRIPT)
_COMPLIANCE = SceneStep(StepKey.COMPLIANCE, "合规检查", _TEXT)
_STORYBOARDS = SceneStep(StepKey.STORYBOARDS, "设计分镜脚本", _TEXT)
_KEYFRAMES = SceneStep(StepKey.KEYFRAME_IMAGES, "生成关键帧图像", _IMAGE, GateKey.KEYFRAME)
_VIDEO_PROMPTS = SceneStep(StepKey.VIDEO_PROMPTS, "生成视频提示词", _TEXT)
_THUMBNAIL_PROMPTS = SceneStep(StepKey.THUMBNAIL_PROMPTS, "生成缩略图提示词", _TEXT)
_CLIPS = SceneStep(StepKey.SEEDANCE_CLIPS, "生成视频片段", _VIDEO, GateKey.CLIP)
_TTS = SceneStep(StepKey.TTS_AUDIO, "生成配音音频", _VOICE)
_THUMBNAILS = SceneStep(StepKey.THUMBNAIL_IMAGES, "生成封面缩略图", _IMAGE)
_ASSEMBLE = SceneStep(StepKey.ASSEMBLE_FINAL, "合成最终成片", None, GateKey.FINAL)
_ASSEMBLE_LIVE = SceneStep(
    StepKey.ASSEMBLE_FINAL,
    "合成最终成片",
    None,
    GateKey.FINAL,
    AssetKind.LIVE_FOOTAGE,
)
_AUDIT = SceneStep(StepKey.AUDIT, "质量审计报告", _TEXT)

SCENE_CATALOG: tuple[SceneDefinition, ...] = (
    SceneDefinition(
        key=SceneKey.S1_PRODUCT_DIRECT,
        code="S1",
        label="商品直拍",
        description="输入商品信息，生成策略、脚本、分镜、片段、配音与最终成片。",
        inputs=(
            _input("product_name", "商品名称"),
            _input("selling_points", "核心卖点", SceneInputKind.LIST),
            _input("usage_scene", "使用场景"),
            _input("tone", "语气"),
        ),
        steps=(
            _STRATEGY,
            _SCRIPTS,
            _COMPLIANCE,
            _STORYBOARDS,
            _KEYFRAMES,
            _VIDEO_PROMPTS,
            _THUMBNAIL_PROMPTS,
            _CLIPS,
            _TTS,
            _THUMBNAILS,
            _ASSEMBLE,
            _AUDIT,
        ),
    ),
    SceneDefinition(
        key=SceneKey.S2_BRAND_CAMPAIGN,
        code="S2",
        label="品牌宣传片",
        description="品牌形象片，统一视觉调性与多平台信息。",
        inputs=(
            _input("brand_package", "品牌资料"),
            _input("campaign_theme", "活动主题"),
            _input("key_message", "核心信息"),
            _input("target_audience", "目标受众"),
        ),
        steps=(
            _STRATEGY,
            _SCRIPTS,
            _COMPLIANCE,
            _STORYBOARDS,
            _KEYFRAMES,
            _VIDEO_PROMPTS,
            _CLIPS,
            _TTS,
            _ASSEMBLE,
            _AUDIT,
        ),
    ),
    SceneDefinition(
        key=SceneKey.S3_INFLUENCER_REMIX,
        code="S3",
        label="网红二创",
        description="分析已有视频，重写二创脚本，生成片段并嵌入商品链接。",
        inputs=(
            _input("source_video", "源视频", SceneInputKind.ASSET, "source_video"),
            _input("product_to_feature", "要植入的商品"),
            _input("influencer_name", "网红名称"),
            _input("product_url", "商品链接"),
            _input("cta_text", "行动引导文案"),
            _input("motion_video_url", "动作参考视频 URL", required=False),
        ),
        steps=(
            SceneStep(
                StepKey.VIDEO_ANALYSIS,
                "视频分析",
                _TEXT,
                asset_kind=AssetKind.SOURCE_VIDEO,
            ),
            SceneStep(StepKey.CHARACTER_IDENTITY, "角色设定", _TEXT),
            SceneStep(StepKey.REMIX_SCRIPT, "二创脚本", _TEXT, GateKey.SCRIPT),
            _STORYBOARDS,
            _VIDEO_PROMPTS,
            _CLIPS,
            _TTS,
            _ASSEMBLE,
            _AUDIT,
        ),
    ),
    SceneDefinition(
        key=SceneKey.S4_LIVE_SHOOT,
        code="S4",
        label="实拍素材生成",
        description="上传实拍素材，自动补旁白、字幕与品牌包装。",
        inputs=(
            _input("live_footage", "实拍素材", SceneInputKind.ASSET, "live_footage"),
            _input("brand_package", "品牌资料"),
            _input("brand_name", "品牌名称"),
            _input("cta_text", "行动引导文案", required=False),
        ),
        steps=(
            SceneStep(
                StepKey.VIDEO_ANALYSIS,
                "视频分析",
                _TEXT,
                asset_kind=AssetKind.LIVE_FOOTAGE,
            ),
            _SCRIPTS,
            _COMPLIANCE,
            _STORYBOARDS,
            _TTS,
            _ASSEMBLE_LIVE,
            _AUDIT,
        ),
    ),
    SceneDefinition(
        key=SceneKey.S5_BRAND_VLOG,
        code="S5",
        label="品牌VLOG",
        description="六视图、模特角色、空间场景与故事描述生成逐镜 VLOG。",
        inputs=(
            _input("product_sku", "商品 SKU"),
            _input("model_identity", "模特角色"),
            _input("scene", "空间场景"),
            _input("story_direction", "故事方向"),
        ),
        steps=(
            SceneStep(StepKey.VLOG_STRATEGY, "VLOG 策略", _TEXT),
            _SCRIPTS,
            SceneStep(StepKey.CHARACTER_IDENTITY, "角色设定", _TEXT),
            _STORYBOARDS,
            _KEYFRAMES,
            _VIDEO_PROMPTS,
            _CLIPS,
            _TTS,
            _ASSEMBLE,
            _AUDIT,
        ),
    ),
    SceneDefinition(
        key=SceneKey.FAST_MODE,
        code="FAST",
        label="快速模式",
        description="一句话描述，直接调用视频模型矩阵快速出片。",
        inputs=(_input("prompt", "一句话提示词"),),
        steps=(
            SceneStep(StepKey.FAST_DRAFT, "快速提示词", _TEXT),
            _CLIPS,
            _ASSEMBLE,
            _AUDIT,
        ),
        fact_binding_required=False,
    ),
)

_BY_KEY = {scene.key: scene for scene in SCENE_CATALOG}


def scene_definition(key: SceneKey) -> SceneDefinition:
    return _BY_KEY[key]


def scene_step_definition(scene: SceneKey, step_key: StepKey) -> SceneStep:
    for step in scene_definition(scene).steps:
        if step.key is step_key:
            return step
    raise KeyError(f"{step_key.value} is not part of {scene.value}")
