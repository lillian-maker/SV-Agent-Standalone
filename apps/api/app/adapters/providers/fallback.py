import logging
from collections.abc import Sequence

from app.domain.scripts.models import ScriptDraft
from app.ports.script_provider import (
    ProviderError,
    ScriptGenerationRequest,
    ScriptProvider,
)

LOGGER = logging.getLogger(__name__)


class FallbackScriptProvider:
    def __init__(
        self,
        providers: Sequence[ScriptProvider],
        *,
        labels: Sequence[str] | None = None,
    ) -> None:
        if not providers:
            raise ValueError("FallbackScriptProvider requires at least one provider")
        if labels is not None and len(labels) != len(providers):
            raise ValueError("labels must match the provider count")
        self._providers = list(providers)
        self._labels = (
            list(labels)
            if labels is not None
            else [
                f"{provider.__class__.__name__}[{index}]"
                for index, provider in enumerate(providers)
            ]
        )
        self.last_attempt_count = 0
        self.used_index: int | None = None

    async def generate(self, request: ScriptGenerationRequest) -> ScriptDraft:
        total_attempts = 0
        last_error: ProviderError | None = None
        failures: list[str] = []
        for index, provider in enumerate(self._providers):
            try:
                draft = await provider.generate(request)
            except ProviderError as exc:
                attempts = max(1, exc.attempt_count)
                total_attempts += attempts
                last_error = exc
                failures.append(f"{self._labels[index]}:{exc.code}:{exc}")
                LOGGER.warning(
                    "script provider attempt failed provider=%s code=%s attempts=%d",
                    self._labels[index],
                    exc.code,
                    attempts,
                )
                continue
            total_attempts += max(1, getattr(provider, "last_attempt_count", 1))
            self.last_attempt_count = total_attempts
            self.used_index = index
            if index > 0:
                LOGGER.warning(
                    "script generation recovered with fallback provider=%s failures=%s",
                    self._labels[index],
                    "; ".join(failures),
                )
            return draft

        self.last_attempt_count = total_attempts
        if last_error is None:
            raise ProviderError("All configured script providers failed")
        last_error.attempt_count = total_attempts
        raise last_error
