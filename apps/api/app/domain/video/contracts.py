from dataclasses import dataclass
from enum import StrEnum

from app.domain.video.scenes import SceneKey


class VideoModelFamily(StrEnum):
    KLING = "kling"
    MINIMAX = "minimax"
    PIXVERSE = "pixverse"


class VideoTaskState(StrEnum):
    QUEUED = "queued"
    RUNNING = "running"
    SUCCEEDED = "succeeded"
    FAILED = "failed"
    CANCELLED = "cancelled"
    UNKNOWN = "unknown"


@dataclass(frozen=True, slots=True)
class VideoModelSpec:
    model_id: str
    family: VideoModelFamily
    label: str
    durations: tuple[int, ...]
    resolutions: tuple[str, ...]
    aspect_ratios: tuple[str, ...]
    native_audio: bool
    multi_shot: bool
    reference_images: bool
    motion_control: bool = False


VIDEO_MODELS: tuple[VideoModelSpec, ...] = (
    VideoModelSpec(
        model_id="minimax-video-h3",
        family=VideoModelFamily.MINIMAX,
        label="MiniMax H3",
        durations=tuple(range(4, 16)),
        resolutions=("768P", "2K"),
        aspect_ratios=("21:9", "16:9", "4:3", "1:1", "3:4", "9:16"),
        native_audio=True,
        multi_shot=False,
        reference_images=True,
    ),
    VideoModelSpec(
        model_id="kling-video-v3",
        family=VideoModelFamily.KLING,
        label="Kling V3",
        durations=tuple(range(3, 16)),
        resolutions=("720p", "1080p", "4k"),
        aspect_ratios=("16:9", "9:16", "1:1"),
        native_audio=True,
        multi_shot=True,
        reference_images=True,
    ),
    VideoModelSpec(
        model_id="kling-video-v4",
        family=VideoModelFamily.KLING,
        label="Kling V4",
        durations=tuple(range(3, 31)),
        resolutions=("720p", "1080p"),
        aspect_ratios=("21:9", "16:9", "9:16", "1:1"),
        native_audio=False,
        multi_shot=False,
        reference_images=True,
    ),
    VideoModelSpec(
        model_id="kling-video-motion-control-v3.0",
        family=VideoModelFamily.KLING,
        label="Kling Motion Control V3",
        durations=tuple(range(3, 31)),
        resolutions=("720p", "1080p"),
        aspect_ratios=(),
        native_audio=False,
        multi_shot=False,
        reference_images=True,
        motion_control=True,
    ),
    VideoModelSpec(
        model_id="pixverse-video-c1",
        family=VideoModelFamily.PIXVERSE,
        label="PixVerse C1",
        durations=tuple(range(1, 16)),
        resolutions=("360p", "540p", "720p", "1080p"),
        aspect_ratios=("16:9", "4:3", "1:1", "3:4", "9:16", "2:3", "3:2", "21:9"),
        native_audio=True,
        multi_shot=False,
        reference_images=True,
    ),
)

_BY_ID = {spec.model_id: spec for spec in VIDEO_MODELS}


class VideoRequestInvalid(Exception):
    code = "VIDEO_INPUT_UNSUPPORTED"


def video_model(model_id: str) -> VideoModelSpec:
    try:
        return _BY_ID[model_id]
    except KeyError as exc:
        raise KeyError(f"unknown video model: {model_id}") from exc


def validate_video_request(
    *,
    model: str,
    duration_seconds: int,
    resolution: str,
    aspect_ratio: str,
    audio: bool,
    multi_shot: bool = False,
) -> VideoModelSpec:
    spec = video_model(model)
    if duration_seconds not in spec.durations:
        raise VideoRequestInvalid(f"{model} does not support {duration_seconds}s.")
    if resolution not in spec.resolutions:
        raise VideoRequestInvalid(f"{model} does not support {resolution}.")
    if spec.aspect_ratios and aspect_ratio not in spec.aspect_ratios:
        raise VideoRequestInvalid(f"{model} does not support aspect ratio {aspect_ratio}.")
    if audio and not spec.native_audio:
        raise VideoRequestInvalid(f"{model} does not support native audio.")
    if multi_shot and not spec.multi_shot:
        raise VideoRequestInvalid(f"{model} does not support multi-shot.")
    return spec


@dataclass(frozen=True, slots=True)
class VideoRoute:
    scene: SceneKey
    primary: str
    fallback: str


VIDEO_ROUTES: tuple[VideoRoute, ...] = (
    VideoRoute(
        scene=SceneKey.S1_PRODUCT_DIRECT,
        primary="minimax-video-h3",
        fallback="kling-video-v4",
    ),
    VideoRoute(
        scene=SceneKey.S2_BRAND_CAMPAIGN,
        primary="kling-video-v3",
        fallback="kling-video-v4",
    ),
    VideoRoute(
        scene=SceneKey.S3_INFLUENCER_REMIX,
        primary="kling-video-motion-control-v3.0",
        fallback="pixverse-video-c1",
    ),
    VideoRoute(
        scene=SceneKey.S4_LIVE_SHOOT,
        primary="kling-video-v4",
        fallback="kling-video-v3",
    ),
    VideoRoute(
        scene=SceneKey.S5_BRAND_VLOG,
        primary="kling-video-v3",
        fallback="kling-video-v4",
    ),
    VideoRoute(
        scene=SceneKey.FAST_MODE,
        primary="pixverse-video-c1",
        fallback="minimax-video-h3",
    ),
)

_ROUTE_BY_SCENE = {route.scene: route for route in VIDEO_ROUTES}


def video_route(scene: SceneKey) -> VideoRoute:
    return _ROUTE_BY_SCENE[scene]


def scene_requires_motion_video(scene: SceneKey) -> bool:
    return video_model(video_route(scene).primary).motion_control
