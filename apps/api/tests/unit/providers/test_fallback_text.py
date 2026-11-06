
import pytest

from app.adapters.providers.fallback_text import FallbackTextProvider
from app.ports.text_provider import (
    TextGenerationRequest,
    TextGenerationResult,
    TextProviderUnavailable,
)


class RecordingProvider:
    def __init__(self, *, fail: bool = False) -> None:
        self.fail = fail
        self.models: list[str] = []

    async def generate(self, request: TextGenerationRequest) -> TextGenerationResult:
        self.models.append(request.model)
        if self.fail:
            raise TextProviderUnavailable("failed")
        return TextGenerationResult(
            model=request.model,
            content='{"summary":"ok"}',
        )


def _request() -> TextGenerationRequest:
    return TextGenerationRequest(
        system_prompt="Return JSON.",
        user_prompt="Write a strategy.",
    )


async def test_fallback_uses_the_next_model() -> None:
    primary = RecordingProvider(fail=True)
    backup = RecordingProvider()
    provider = FallbackTextProvider([(primary, "gpt-5.5"), (backup, "deepseek-v4-flash")])

    result = await provider.generate(_request())

    assert primary.models == ["gpt-5.5"]
    assert backup.models == ["deepseek-v4-flash"]
    assert result.model == "deepseek-v4-flash"
    assert provider.used_model == "deepseek-v4-flash"
    assert provider.last_attempt_count == 2


async def test_fallback_raises_the_last_error() -> None:
    provider = FallbackTextProvider(
        [(RecordingProvider(fail=True), "a"), (RecordingProvider(fail=True), "b")]
    )

    with pytest.raises(TextProviderUnavailable):
        await provider.generate(_request())
