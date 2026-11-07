from typing import Any, Protocol

from pydantic import BaseModel, ConfigDict, Field


class TextGenerationRequest(BaseModel):
    model_config = ConfigDict(frozen=True)

    model: str = ""
    system_prompt: str
    user_prompt: str
    json_schema: dict[str, Any] | None = None
    max_tokens: int = Field(default=2000, ge=1, le=8000)
    temperature: float | None = 0.2
    image_data_uris: tuple[str, ...] = Field(default_factory=tuple, max_length=4)


class TextGenerationResult(BaseModel):
    model_config = ConfigDict(frozen=True)

    model: str
    content: str
    usage: dict[str, Any] | None = None


class TextProviderError(Exception):
    code = "TEXT_PROVIDER_ERROR"

    def __init__(self, message: str, *, attempt_count: int = 1) -> None:
        super().__init__(message)
        self.attempt_count = attempt_count


class TextProviderRateLimited(TextProviderError):
    code = "TEXT_PROVIDER_RATE_LIMITED"


class TextProviderUnavailable(TextProviderError):
    code = "TEXT_PROVIDER_UNAVAILABLE"


class TextOutputInvalid(TextProviderError):
    code = "TEXT_OUTPUT_INVALID"


class TextBudgetExceeded(TextProviderError):
    code = "TEXT_BUDGET_EXCEEDED"


class TextProvider(Protocol):
    async def generate(self, request: TextGenerationRequest) -> TextGenerationResult: ...
