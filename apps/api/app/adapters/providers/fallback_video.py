import logging
from collections.abc import Sequence

from app.ports.video_provider import (
    VideoGenerationRequest,
    VideoProvider,
    VideoProviderError,
    VideoSubmission,
    VideoTaskStatus,
)

LOGGER = logging.getLogger(__name__)


class FallbackVideoProvider:
    def __init__(
        self,
        providers: Sequence[tuple[VideoProvider, str]],
    ) -> None:
        if not providers:
            raise ValueError("FallbackVideoProvider requires at least one provider")
        self._providers = list(providers)
        self.last_attempt_count = 0

    async def submit(self, request: VideoGenerationRequest) -> VideoSubmission:
        last_error: VideoProviderError | None = None
        failures: list[str] = []
        for index, (provider, model) in enumerate(self._providers):
            try:
                submission = await provider.submit(request.model_copy(update={"model": model}))
            except VideoProviderError as exc:
                last_error = exc
                failures.append(f"{model}:{exc.code}")
                LOGGER.warning("video provider attempt failed model=%s code=%s", model, exc.code)
                continue
            self.last_attempt_count = index + 1
            if index > 0:
                LOGGER.warning(
                    "video generation recovered with fallback model=%s failures=%s",
                    model,
                    "; ".join(failures),
                )
            return submission
        self.last_attempt_count = len(self._providers)
        if last_error is None:
            raise VideoProviderError("All video providers failed")
        last_error.attempt_count = len(self._providers)
        raise last_error

    async def get_status(self, submission: VideoSubmission) -> VideoTaskStatus:
        for provider, _model in self._providers:
            label = getattr(provider, "provider_label", None)
            if label == submission.provider:
                return await provider.get_status(submission)
        return await self._providers[0][0].get_status(submission)
