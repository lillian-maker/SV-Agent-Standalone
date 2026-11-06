from typing import Any, Literal, Protocol

from pydantic import BaseModel, ConfigDict, Field

from app.domain.video.contracts import VideoTaskState


class VideoGenerationRequest(BaseModel):
    model_config = ConfigDict(frozen=True)

    model: str
    prompt: str = Field(min_length=1, max_length=5000)
    duration_seconds: int = Field(gt=0)
    resolution: str
    aspect_ratio: str
    audio: bool = False
    multi_shot: bool = False
    seed: int | None = None
    first_frame_url: str | None = None
    last_frame_url: str | None = None
    reference_image_urls: list[str] = Field(default_factory=list)
    reference_video_url: str | None = None
    base_video_url: str | None = None
    motion_video_url: str | None = None
    character_orientation: Literal["image", "video"] = "video"
    idempotency_key: str = Field(min_length=1, max_length=255)


class VideoSubmission(BaseModel):
    model_config = ConfigDict(frozen=True)

    provider: str
    model: str
    task_id: str
    state: VideoTaskState


class VideoTaskStatus(BaseModel):
    model_config = ConfigDict(frozen=True)

    task_id: str
    state: VideoTaskState
    output_url: str | None = None
    provider_status: str | None = None
    error_code: str | None = None
    error_message: str | None = None
    usage: dict[str, Any] | None = None
    credits: int | None = None


class VideoProviderError(Exception):
    code = "VIDEO_PROVIDER_ERROR"

    def __init__(self, message: str, *, attempt_count: int = 1) -> None:
        super().__init__(message)
        self.attempt_count = attempt_count


class VideoProviderRateLimited(VideoProviderError):
    code = "VIDEO_PROVIDER_RATE_LIMITED"


class VideoProviderUnavailable(VideoProviderError):
    code = "VIDEO_PROVIDER_UNAVAILABLE"


class VideoInputUnsupported(VideoProviderError):
    code = "VIDEO_INPUT_UNSUPPORTED"


class VideoContentRejected(VideoProviderError):
    code = "VIDEO_CONTENT_REJECTED"


class VideoBudgetExceeded(VideoProviderError):
    code = "VIDEO_BUDGET_EXCEEDED"


class VideoTaskUnknown(VideoProviderError):
    code = "VIDEO_TASK_UNKNOWN"


class VideoOutputInvalid(VideoProviderError):
    code = "VIDEO_OUTPUT_INVALID"


class VideoProvider(Protocol):
    async def submit(self, request: VideoGenerationRequest) -> VideoSubmission: ...

    async def get_status(self, submission: VideoSubmission) -> VideoTaskStatus: ...
