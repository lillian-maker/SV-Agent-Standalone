
import pytest

from app.adapters.providers.fallback_text import FallbackTextProvider
from app.ports.text_provider import (
    TextBudgetExceeded,
    TextGenerationRequest,
    TextGenerationResult,
    TextInputUnsupported,
    TextProviderAuthError,
    TextProviderError,
    TextProviderUnavailable,
)


class RecordingProvider:
    def __init__(self, *, error: TextProviderError | None = None) -> None:
        self.error = error
        self.models: list[str] = []

    async def generate(self, request: TextGenerationRequest) -> TextGenerationResult:
        self.models.append(request.model)
        if self.error is not None:
            raise self.error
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
    primary = RecordingProvider(error=TextProviderUnavailable("failed"))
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
        [
            (RecordingProvider(error=TextProviderUnavailable("failed 1")), "a"),
            (RecordingProvider(error=TextProviderUnavailable("failed 2")), "b"),
        ]
    )

    with pytest.raises(TextProviderUnavailable):
        await provider.generate(_request())


@pytest.mark.parametrize(
    "error",
    [
        TextInputUnsupported("bad input"),
        TextProviderAuthError("invalid key"),
        TextBudgetExceeded("no credits"),
    ],
)
async def test_fallback_stops_on_non_fallback_errors(error: TextProviderError) -> None:
    primary = RecordingProvider(error=error)
    backup = RecordingProvider()
    provider = FallbackTextProvider([(primary, "gpt-5.5"), (backup, "deepseek-v4-flash")])

    with pytest.raises(type(error)):
        await provider.generate(_request())

    assert primary.models == ["gpt-5.5"]
    assert backup.models == []


def test_worker_passes_text_route_candidate_params_to_tokenhub_text() -> None:
    import ast
    from pathlib import Path

    tasks_path = Path(__file__).resolve().parents[3] / "app" / "worker" / "tasks.py"
    tree = ast.parse(tasks_path.read_text(encoding="utf-8"))
    found = False
    for node in ast.walk(tree):
        if (
            isinstance(node, ast.Call)
            and isinstance(node.func, ast.Name)
            and node.func.id == "TokenHubTextProvider"
        ):
            kw_names = {kw.arg for kw in node.keywords}
            assert {"json_mode", "max_tokens", "temperature"}.issubset(kw_names)
            found = True
    assert found is True
