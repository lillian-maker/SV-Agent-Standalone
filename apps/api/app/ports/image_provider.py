from typing import Literal, Protocol

from pydantic import BaseModel, ConfigDict, Field

SubmitOutcome = Literal["not_accepted", "unknown"]


class ImageGenerationRequest(BaseModel):
    model_config = ConfigDict(frozen=True)

    model: str
    prompt: str = Field(min_length=1, max_length=4000)
    size: str = "1024x1024"
    n: int = Field(default=1, ge=1, le=4)
    response_format: Literal["b64_json", "url"] = "b64_json"
    seed: int | None = None
    reference_images: tuple[str, ...] = ()
    idempotency_key: str | None = None


class ImageGenerationItem(BaseModel):
    model_config = ConfigDict(frozen=True)

    b64_json: str | None = None
    url: str | None = None
    revised_prompt: str | None = None


class ImageGenerationResult(BaseModel):
    model_config = ConfigDict(frozen=True)

    model: str
    images: list[ImageGenerationItem]
    usage: dict[str, int] | None = None
    provider_task_id: str | None = None


class ImageSubmission(BaseModel):
    model_config = ConfigDict(frozen=True)

    provider: str
    model: str
    task_id: str


class ImageProviderError(Exception):
    code = "IMAGE_PROVIDER_ERROR"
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


class ImageProviderRateLimited(ImageProviderError):
    code = "IMAGE_PROVIDER_RATE_LIMITED"
    default_submit_outcome: SubmitOutcome = "not_accepted"


class ImageProviderUnavailable(ImageProviderError):
    code = "IMAGE_PROVIDER_UNAVAILABLE"
    default_submit_outcome: SubmitOutcome = "unknown"


class ImageProviderAuthError(ImageProviderUnavailable):
    code = "IMAGE_PROVIDER_AUTH_FAILED"
    default_submit_outcome: SubmitOutcome = "not_accepted"


class ImageProviderNetworkError(ImageProviderUnavailable):
    code = "IMAGE_PROVIDER_NETWORK_ERROR"
    default_submit_outcome: SubmitOutcome = "unknown"


class ImageInputUnsupported(ImageProviderError):
    code = "IMAGE_INPUT_UNSUPPORTED"
    default_submit_outcome: SubmitOutcome = "not_accepted"


class ImageBudgetExceeded(ImageProviderError):
    code = "IMAGE_BUDGET_EXCEEDED"
    default_submit_outcome: SubmitOutcome = "not_accepted"


class ImageProviderAccountNotReady(ImageProviderError):
    code = "PROVIDER_ACCOUNT_NOT_READY"
    default_submit_outcome: SubmitOutcome = "not_accepted"
    default_allow_fallback: bool = False


class ImageOutputInvalid(ImageProviderError):
    code = "IMAGE_OUTPUT_INVALID"
    default_submit_outcome: SubmitOutcome = "unknown"


class ImageProvider(Protocol):
    async def generate(self, request: ImageGenerationRequest) -> ImageGenerationResult: ...


class ImageTaskProvider(Protocol):
    async def submit(self, request: ImageGenerationRequest) -> ImageSubmission: ...

    async def complete(
        self,
        submission: ImageSubmission,
        request: ImageGenerationRequest,
    ) -> ImageGenerationResult: ...
