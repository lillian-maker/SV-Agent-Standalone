from typing import Literal, Protocol

from pydantic import BaseModel, ConfigDict, Field

SubmitOutcome = Literal["not_accepted", "unknown"]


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
    default_submit_outcome: SubmitOutcome = "unknown"

    def __init__(
        self,
        message: str,
        *,
        attempt_count: int = 1,
        submit_outcome: SubmitOutcome | None = None,
    ) -> None:
        super().__init__(message)
        self.attempt_count = attempt_count
        self.submit_outcome: SubmitOutcome = (
            self.default_submit_outcome if submit_outcome is None else submit_outcome
        )


class TtsProviderRateLimited(TtsProviderError):
    code = "TTS_PROVIDER_RATE_LIMITED"
    default_submit_outcome: SubmitOutcome = "not_accepted"


class TtsProviderUnavailable(TtsProviderError):
    code = "TTS_PROVIDER_UNAVAILABLE"
    default_submit_outcome: SubmitOutcome = "unknown"


class TtsProviderAuthError(TtsProviderUnavailable):
    code = "TTS_PROVIDER_AUTH_FAILED"
    default_submit_outcome: SubmitOutcome = "not_accepted"


class TtsInputUnsupported(TtsProviderError):
    code = "TTS_INPUT_UNSUPPORTED"
    default_submit_outcome: SubmitOutcome = "not_accepted"


class TtsBudgetExceeded(TtsProviderError):
    code = "TTS_BUDGET_EXCEEDED"
    default_submit_outcome: SubmitOutcome = "not_accepted"


class TtsOutputInvalid(TtsProviderError):
    code = "TTS_OUTPUT_INVALID"
    default_submit_outcome: SubmitOutcome = "unknown"


class TtsProvider(Protocol):
    async def synthesize(self, request: TtsRequest) -> TtsResult: ...
