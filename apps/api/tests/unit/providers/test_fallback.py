from typing import Any

import pytest

from app.adapters.providers.fallback import FallbackScriptProvider
from app.ports.script_provider import ProviderRateLimited, ProviderUnavailable

SENTINEL = object()


class FailingProvider:
    def __init__(self, error: Exception) -> None:
        self.error = error
        self.last_attempt_count = 1

    async def generate(self, _request: Any) -> Any:
        raise self.error


class SucceedingProvider:
    def __init__(self) -> None:
        self.last_attempt_count = 1

    async def generate(self, _request: Any) -> Any:
        return SENTINEL


async def test_fallback_uses_the_next_provider_after_an_error() -> None:
    provider = FallbackScriptProvider(
        [
            FailingProvider(ProviderUnavailable("primary down", attempt_count=2)),
            SucceedingProvider(),
        ],
        labels=["vod/gpt-5.5", "tokenhub/deepseek-v4-flash"],
    )

    result = await provider.generate(None)  # type: ignore[arg-type]

    assert result is SENTINEL
    assert provider.used_index == 1
    assert provider.last_attempt_count == 3


async def test_fallback_raises_the_last_error_when_every_provider_fails() -> None:
    provider = FallbackScriptProvider(
        [
            FailingProvider(ProviderRateLimited("rate limited")),
            FailingProvider(ProviderUnavailable("unavailable", attempt_count=2)),
        ]
    )

    with pytest.raises(ProviderUnavailable) as failure:
        await provider.generate(None)  # type: ignore[arg-type]

    assert failure.value.attempt_count == 3


def test_fallback_requires_at_least_one_provider() -> None:
    with pytest.raises(ValueError):
        FallbackScriptProvider([])
