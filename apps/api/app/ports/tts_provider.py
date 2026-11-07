from typing import Literal, Protocol

from pydantic import BaseModel, ConfigDict, Field


class TtsRequest(BaseModel):
    model_config = ConfigDict(frozen=True)

    model: str
    text: str = Field(min_length=1, max_length=5000)
    voice: str = "female-shaonv"
    response_format: Literal["mp3", "wav", "opus"] = "mp3"
    speed: float = Field(default=1.0, ge=0.5, le=2.0)


class TtsResult(BaseModel):
    model_config = ConfigDict(frozen=True)

    model: str
    audio: bytes
    mime_type: str
    duration_seconds: float | None = None


class TtsProviderError(Exception):
    code = "TTS_PROVIDER_ERROR"

    def __init__(self, message: str, *, attempt_count: int = 1) -> None:
        super().__init__(message)
        self.attempt_count = attempt_count


class TtsProviderRateLimited(TtsProviderError):
    code = "TTS_PROVIDER_RATE_LIMITED"


class TtsProviderUnavailable(TtsProviderError):
    code = "TTS_PROVIDER_UNAVAILABLE"


class TtsInputUnsupported(TtsProviderError):
    code = "TTS_INPUT_UNSUPPORTED"


class TtsBudgetExceeded(TtsProviderError):
    code = "TTS_BUDGET_EXCEEDED"


class TtsOutputInvalid(TtsProviderError):
    code = "TTS_OUTPUT_INVALID"


class TtsProvider(Protocol):
    async def synthesize(self, request: TtsRequest) -> TtsResult: ...
