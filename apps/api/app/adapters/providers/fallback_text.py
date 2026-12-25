import logging
from collections.abc import Sequence

from app.ports.text_provider import (
    TextGenerationRequest,
    TextGenerationResult,
    TextProvider,
    TextProviderError,
)

LOGGER = logging.getLogger(__name__)


class FallbackTextProvider:
    def __init__(
        self,
        providers: Sequence[tuple[TextProvider, str]],
    ) -> None:
        if not providers:
            raise ValueError("FallbackTextProvider requires at least one provider")
        self._providers = list(providers)
        self.last_attempt_count = 0
        self.used_model: str | None = None

    async def generate(self, request: TextGenerationRequest) -> TextGenerationResult:
        last_error: TextProviderError | None = None
        failures: list[str] = []
        for index, (provider, model) in enumerate(self._providers):
            try:
                result = await provider.generate(request.model_copy(update={"model": model}))
            except TextProviderError as exc:
                last_error = exc
                failures.append(f"{model}:{exc.code}")
                LOGGER.warning(
                    "text provider attempt failed model=%s code=%s allow_fallback=%s",
                    model,
                    exc.code,
                    exc.allow_fallback,
                )
                if not exc.allow_fallback:
                    self.last_attempt_count = index + 1
                    exc.attempt_count = index + 1
                    raise
                continue
            self.last_attempt_count = index + 1
            self.used_model = result.model
            if index > 0:
                LOGGER.warning(
                    "text generation recovered with fallback model=%s failures=%s",
                    model,
                    "; ".join(failures),
                )
            return result
        self.last_attempt_count = len(self._providers)
        if last_error is None:
            raise TextProviderError("All text providers failed")
        last_error.attempt_count = len(self._providers)
        raise last_error
