from typing import Any, Literal, Protocol

from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.domain.video.contracts import VideoTaskState

SubmitOutcome = Literal["not_accepted", "unknown"]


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
    required_product_name: str | None = Field(default=None, exclude=True)

    @model_validator(mode="after")
    def _validate_required_product_name(self) -> "VideoGenerationRequest":
        required = (self.required_product_name or "").strip()
        if required and required not in self.prompt:
            raise ValueError(
                f"Bound video request prompt must contain product name {required!r}."
            )
        return self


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
    default_submit_outcome: SubmitOutcome = "unknown"
    default_allow_fallback: bool = False

    def __init__(
        self,
        message: str,
        *,
        attempt_count: int = 1,
        submit_outcome: SubmitOutcome | None = None,
        allow_fallback: bool | None = None,
    ) -> None:
        super().__init__(message)
        self.attempt_count = attempt_count
        self.submit_outcome: SubmitOutcome = (
            self.default_submit_outcome if submit_outcome is None else submit_outcome
        )
        self.allow_fallback: bool = (
            self.default_allow_fallback if allow_fallback is None else allow_fallback
        )


class VideoProviderRateLimited(VideoProviderError):
    code = "VIDEO_PROVIDER_RATE_LIMITED"
    default_submit_outcome: SubmitOutcome = "not_accepted"
    default_allow_fallback: bool = True


class VideoProviderUnavailable(VideoProviderError):
    code = "VIDEO_PROVIDER_UNAVAILABLE"
    default_submit_outcome: SubmitOutcome = "unknown"
    default_allow_fallback: bool = False


class VideoProviderAuthError(VideoProviderUnavailable):
    code = "VIDEO_PROVIDER_AUTH_FAILED"
    default_submit_outcome: SubmitOutcome = "not_accepted"
    default_allow_fallback: bool = False


class VideoInputUnsupported(VideoProviderError):
    code = "VIDEO_INPUT_UNSUPPORTED"
    default_submit_outcome: SubmitOutcome = "not_accepted"
    default_allow_fallback: bool = False


class VideoContentRejected(VideoProviderError):
    code = "VIDEO_CONTENT_REJECTED"
    default_submit_outcome: SubmitOutcome = "not_accepted"
    default_allow_fallback: bool = False


class VideoBudgetExceeded(VideoProviderError):
    code = "VIDEO_BUDGET_EXCEEDED"
    default_submit_outcome: SubmitOutcome = "not_accepted"
    default_allow_fallback: bool = False


class VideoProviderAccountNotReady(VideoProviderError):
    code = "PROVIDER_ACCOUNT_NOT_READY"
    default_submit_outcome: SubmitOutcome = "not_accepted"
    default_allow_fallback: bool = False


class VideoOutputInvalid(VideoProviderError):
    code = "VIDEO_OUTPUT_INVALID"
    default_submit_outcome: SubmitOutcome = "unknown"
    default_allow_fallback: bool = False


class VideoProvider(Protocol):
    async def submit(self, request: VideoGenerationRequest) -> VideoSubmission: ...

    async def get_status(self, submission: VideoSubmission) -> VideoTaskStatus: ...
