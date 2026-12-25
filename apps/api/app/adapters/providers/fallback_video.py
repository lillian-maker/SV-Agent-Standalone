import logging
from collections.abc import Sequence

from app.domain.video.contracts import (
    is_known_video_model,
    video_request_incompatibility_reason,
)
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
        attempts = 0
        for index, (provider, model) in enumerate(self._providers):
            if index > 0 and is_known_video_model(model):
                reason = video_request_incompatibility_reason(
                    model=model,
                    duration_seconds=request.duration_seconds,
                    resolution=request.resolution,
                    aspect_ratio=request.aspect_ratio,
                    audio=request.audio,
                    multi_shot=request.multi_shot,
                    first_frame_url=request.first_frame_url,
                    last_frame_url=request.last_frame_url,
                    reference_image_urls=request.reference_image_urls,
                    reference_video_url=request.reference_video_url,
                    base_video_url=request.base_video_url,
                    motion_video_url=request.motion_video_url,
                )
                if reason is not None:
                    LOGGER.warning(
                        "skipping incompatible video fallback model=%s reason=%s",
                        model,
                        reason,
                    )
                    continue
            attempts += 1
            try:
                submission = await provider.submit(request.model_copy(update={"model": model}))
            except VideoProviderError as exc:
                last_error = exc
                failures.append(f"{model}:{exc.code}")
                LOGGER.warning(
                    "video provider attempt failed model=%s code=%s outcome=%s allow_fallback=%s",
                    model,
                    exc.code,
                    exc.submit_outcome,
                    exc.allow_fallback,
                )
                if exc.submit_outcome != "not_accepted" or not exc.allow_fallback:
                    self.last_attempt_count = attempts
                    exc.attempt_count = attempts
                    raise
                continue
            self.last_attempt_count = attempts
            if index > 0:
                LOGGER.warning(
                    "video generation recovered with fallback model=%s failures=%s",
                    model,
                    "; ".join(failures),
                )
            return submission
        self.last_attempt_count = attempts
        if last_error is None:
            raise VideoProviderError("All video providers failed", attempt_count=attempts)
        last_error.attempt_count = attempts
        raise last_error

    async def get_status(self, submission: VideoSubmission) -> VideoTaskStatus:
        for provider, _model in self._providers:
            label = getattr(provider, "provider_label", None)
            if label == submission.provider:
                return await provider.get_status(submission)
        return await self._providers[0][0].get_status(submission)
