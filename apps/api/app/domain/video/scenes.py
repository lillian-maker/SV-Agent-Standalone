from dataclasses import dataclass
from enum import StrEnum

from app.domain.providers.credentials import ProviderKind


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


@dataclass(frozen=True, slots=True)
class SceneStep:
    key: StepKey
    label: str
    provider_kind: ProviderKind | None
    gate_after: GateKey | None = None


@dataclass(frozen=True, slots=True)
class SceneDefinition:
    key: SceneKey
    code: str
    label: str
    description: str
    required_inputs: tuple[str, ...]
    steps: tuple[SceneStep, ...]

    @property
    def gates(self) -> tuple[GateKey, ...]:
        return tuple(step.gate_after for step in self.steps if step.gate_after is not None)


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
_AUDIT = SceneStep(StepKey.AUDIT, "质量审计报告", _TEXT)

SCENE_CATALOG: tuple[SceneDefinition, ...] = (
    SceneDefinition(
        key=SceneKey.S1_PRODUCT_DIRECT,
        code="S1",
        label="商品直拍",
        description="输入商品信息，生成策略、脚本、分镜、片段、配音与最终成片。",
        required_inputs=("product_name", "selling_points", "usage_scene", "tone"),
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
        required_inputs=("brand_package", "campaign_theme", "key_message", "target_audience"),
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
        required_inputs=("source_video", "product_to_feature", "influencer_name"),
        steps=(
            SceneStep(StepKey.VIDEO_ANALYSIS, "视频分析", _TEXT),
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
        required_inputs=("live_footage", "brand_package"),
        steps=(
            SceneStep(StepKey.VIDEO_ANALYSIS, "视频分析", _TEXT),
            _SCRIPTS,
            _COMPLIANCE,
            _STORYBOARDS,
            _TTS,
            _ASSEMBLE,
            _AUDIT,
        ),
    ),
    SceneDefinition(
        key=SceneKey.S5_BRAND_VLOG,
        code="S5",
        label="品牌VLOG",
        description="六视图、模特角色、空间场景与故事描述生成逐镜 VLOG。",
        required_inputs=("product_sku", "model_identity", "scene", "story_direction"),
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
        required_inputs=("prompt",),
        steps=(
            SceneStep(StepKey.FAST_DRAFT, "快速提示词", _TEXT),
            _CLIPS,
            _ASSEMBLE,
            _AUDIT,
        ),
    ),
)

_BY_KEY = {scene.key: scene for scene in SCENE_CATALOG}


def scene_definition(key: SceneKey) -> SceneDefinition:
    return _BY_KEY[key]
