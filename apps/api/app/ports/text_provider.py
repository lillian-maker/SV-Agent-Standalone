from typing import Any, Literal, Protocol

from pydantic import BaseModel, ConfigDict, Field


class TextGenerationRequest(BaseModel):
    model_config = ConfigDict(frozen=True)

    model: str = ""
    system_prompt: str
    user_prompt: str
    json_schema: dict[str, Any] | None = None
    json_mode: Literal["strict", "plain"] | None = None
    max_tokens: int = Field(default=2000, ge=1, le=8000)
    temperature: float | None = 0.2
    image_data_uris: tuple[str, ...] = Field(default_factory=tuple, max_length=4)


class TextGenerationResult(BaseModel):
    model_config = ConfigDict(frozen=True)

    model: str
    content: str
    usage: dict[str, Any] | None = None


SubmitOutcome = Literal["not_accepted", "unknown"]


class TextProviderError(Exception):
    code = "TEXT_PROVIDER_ERROR"
    default_allow_fallback: bool = True
    default_submit_outcome: SubmitOutcome = "unknown"

    def __init__(
        self,
        message: str,
        *,
        attempt_count: int = 1,
        allow_fallback: bool | None = None,
        submit_outcome: SubmitOutcome | None = None,
    ) -> None:
        super().__init__(message)
        self.attempt_count = attempt_count
        self.allow_fallback: bool = (
            self.default_allow_fallback if allow_fallback is None else allow_fallback
        )
        self.submit_outcome: SubmitOutcome = (
            self.default_submit_outcome if submit_outcome is None else submit_outcome
        )


class TextProviderRateLimited(TextProviderError):
    code = "TEXT_PROVIDER_RATE_LIMITED"
    default_allow_fallback: bool = True
    default_submit_outcome: SubmitOutcome = "not_accepted"


class TextProviderUnavailable(TextProviderError):
    code = "TEXT_PROVIDER_UNAVAILABLE"
    default_allow_fallback: bool = True
    default_submit_outcome: SubmitOutcome = "unknown"


class TextProviderAuthError(TextProviderUnavailable):
    code = "TEXT_PROVIDER_AUTH_FAILED"
    default_allow_fallback: bool = False
    default_submit_outcome: SubmitOutcome = "not_accepted"


class TextInputUnsupported(TextProviderError):
    code = "TEXT_INPUT_UNSUPPORTED"
    default_allow_fallback: bool = False
    default_submit_outcome: SubmitOutcome = "not_accepted"


class TextOutputInvalid(TextProviderError):
    code = "TEXT_OUTPUT_INVALID"
    default_allow_fallback: bool = True
    default_submit_outcome: SubmitOutcome = "unknown"


class TextBudgetExceeded(TextProviderError):
    code = "TEXT_BUDGET_EXCEEDED"
    default_allow_fallback: bool = False
    default_submit_outcome: SubmitOutcome = "not_accepted"


class TextProviderAccountNotReady(TextProviderError):
    code = "PROVIDER_ACCOUNT_NOT_READY"
    default_allow_fallback: bool = False
    default_submit_outcome: SubmitOutcome = "not_accepted"


class TextProvider(Protocol):
    async def generate(self, request: TextGenerationRequest) -> TextGenerationResult: ...
