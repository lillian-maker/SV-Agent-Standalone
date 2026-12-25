import re
from collections.abc import Sequence
from dataclasses import dataclass
from enum import StrEnum

from app.domain.video.scenes import SceneKey

_TASK_ID_PATTERN = re.compile(r"^[A-Za-z0-9._-]{1,128}$")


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


def validate_task_id(task_id: str) -> str:
    if (
        not isinstance(task_id, str)
        or not _TASK_ID_PATTERN.fullmatch(task_id)
        or task_id in {".", ".."}
        or ".." in task_id
    ):
        raise ValueError(
            "Invalid provider task_id: must match ^[A-Za-z0-9._-]{1,128}$ without '..'."
        )
    return task_id


def is_known_video_model(model_id: str) -> bool:
    return model_id in _BY_ID


def video_request_incompatibility_reason(
    *,
    model: str,
    duration_seconds: int,
    resolution: str,
    aspect_ratio: str,
    audio: bool = False,
    multi_shot: bool = False,
    first_frame_url: str | None = None,
    last_frame_url: str | None = None,
    reference_image_urls: Sequence[str] = (),
    reference_video_url: str | None = None,
    base_video_url: str | None = None,
    motion_video_url: str | None = None,
) -> str | None:
    spec = _BY_ID.get(model)
    if spec is None:
        return f"unknown video model: {model}"
    if spec.motion_control:
        if not first_frame_url or not motion_video_url:
            return "motion control requires first_frame_url and motion_video_url"
        if last_frame_url or reference_image_urls or reference_video_url or base_video_url:
            return "motion control accepts only one image and one motion video"
        if audio:
            return "motion control audio is disabled"
        if duration_seconds not in spec.durations:
            return f"{spec.model_id} does not support {duration_seconds}s"
        if resolution not in spec.resolutions:
            return f"{spec.model_id} does not support resolution {resolution}"
        return None
    if motion_video_url:
        return "motion_video_url is only supported by motion-control models"
    if last_frame_url and not first_frame_url:
        return "last_frame_url requires first_frame_url"
    if duration_seconds not in spec.durations:
        return f"{spec.model_id} does not support {duration_seconds}s"
    if resolution not in spec.resolutions:
        return f"{spec.model_id} does not support resolution {resolution}"
    if spec.aspect_ratios and aspect_ratio not in spec.aspect_ratios:
        return f"{spec.model_id} does not support aspect ratio {aspect_ratio}"
    if audio and not spec.native_audio:
        return f"{spec.model_id} does not support native audio"
    if multi_shot and not spec.multi_shot:
        return f"{spec.model_id} does not support multi-shot"
    if len(reference_image_urls) > 10:
        return "at most 10 reference images are supported"
    has_frames = bool(first_frame_url or last_frame_url)
    has_references = bool(reference_image_urls or reference_video_url)
    if spec.model_id == "kling-video-v3" and has_references:
        return "kling-video-v3 supports only first/last frame image-to-video"
    if spec.model_id == "kling-video-v4" and base_video_url:
        return "kling-video-v4 does not support base_video"
    if spec.family is VideoModelFamily.MINIMAX:
        if has_frames and has_references:
            return "MiniMax cannot mix first/last frame with reference assets"
        if base_video_url:
            return "MiniMax does not support base_video"
    if spec.family is VideoModelFamily.PIXVERSE:
        if has_frames and reference_image_urls:
            return "PixVerse cannot mix first/last frame with reference images"
        if reference_video_url or base_video_url:
            return "PixVerse does not support reference or base video"
    return None


def video_route(scene: SceneKey) -> VideoRoute:
    return _ROUTE_BY_SCENE[scene]


def scene_requires_motion_video(scene: SceneKey) -> bool:
    return video_model(video_route(scene).primary).motion_control
