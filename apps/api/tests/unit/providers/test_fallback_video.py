import pytest

from app.adapters.providers.fallback_video import FallbackVideoProvider
from app.domain.video.contracts import VideoTaskState
from app.ports.video_provider import (
    VideoBudgetExceeded,
    VideoGenerationRequest,
    VideoInputUnsupported,
    VideoProviderAuthError,
    VideoProviderError,
    VideoProviderRateLimited,
    VideoProviderUnavailable,
    VideoSubmission,
    VideoTaskStatus,
)


class RecordingProvider:
    def __init__(
        self,
        *,
        label: str = "recording",
        error: VideoProviderError | None = None,
        output_url: str = "https://cdn.test/video.mp4",
    ) -> None:
        self.provider_label = label
        self.error = error
        self.output_url = output_url
        self.models: list[str] = []

    async def submit(self, request: VideoGenerationRequest) -> VideoSubmission:
        self.models.append(request.model)
        if self.error is not None:
            raise self.error
        return VideoSubmission(
            provider=self.provider_label,
            model=request.model,
            task_id=f"task-{request.model}",
            state=VideoTaskState.QUEUED,
        )

    async def get_status(self, submission: VideoSubmission) -> VideoTaskStatus:
        return VideoTaskStatus(
            task_id=submission.task_id,
            state=VideoTaskState.SUCCEEDED,
            output_url=self.output_url,
        )


def _request(model: str = "primary-model", **overrides: object) -> VideoGenerationRequest:
    values: dict[str, object] = {
        "model": model,
        "prompt": "A product on a kitchen counter.",
        "duration_seconds": 5,
        "resolution": "720p",
        "aspect_ratio": "9:16",
        "idempotency_key": "fallback-001",
    }
    values.update(overrides)
    return VideoGenerationRequest(**values)


async def test_fallback_submits_backup_model_on_rate_limit() -> None:
    failing = RecordingProvider(error=VideoProviderRateLimited("429 rate limited"))
    succeeding = RecordingProvider()
    provider = FallbackVideoProvider([(failing, "primary-model"), (succeeding, "backup-model")])

    submission = await provider.submit(_request())

    assert failing.models == ["primary-model"]
    assert succeeding.models == ["backup-model"]
    assert submission.model == "backup-model"
    assert provider.last_attempt_count == 2


async def test_fallback_raises_the_last_error_when_all_rate_limited() -> None:
    provider = FallbackVideoProvider(
        [
            (RecordingProvider(error=VideoProviderRateLimited("limit 1")), "primary-model"),
            (RecordingProvider(error=VideoProviderRateLimited("limit 2")), "backup-model"),
        ]
    )

    with pytest.raises(VideoProviderRateLimited) as failure:
        await provider.submit(_request())

    assert failure.value.attempt_count == 2


async def test_status_uses_the_submitting_provider() -> None:
    primary = RecordingProvider(
        label="primary",
        error=VideoProviderRateLimited("429 rate limited"),
        output_url="https://cdn.test/primary.mp4",
    )
    backup = RecordingProvider(label="backup", output_url="https://cdn.test/backup.mp4")
    provider = FallbackVideoProvider([(primary, "a"), (backup, "b")])

    submission = await provider.submit(_request())
    status = await provider.get_status(submission)

    assert status.state is VideoTaskState.SUCCEEDED
    assert status.output_url == "https://cdn.test/backup.mp4"


@pytest.mark.parametrize(
    "error",
    [
        VideoProviderUnavailable("timeout"),
        VideoInputUnsupported("bad input"),
        VideoProviderAuthError("invalid api key"),
        VideoBudgetExceeded("insufficient balance"),
    ],
)
async def test_fallback_does_not_call_backup_on_non_fallback_errors(
    error: VideoProviderError,
) -> None:
    primary = RecordingProvider(error=error)
    backup = RecordingProvider()
    provider = FallbackVideoProvider([(primary, "primary-model"), (backup, "backup-model")])

    with pytest.raises(type(error)) as failure:
        await provider.submit(_request())

    assert primary.models == ["primary-model"]
    assert backup.models == []
    assert failure.value.attempt_count == 1


@pytest.mark.parametrize(
    ("primary_model", "backup_model", "request_overrides"),
    [
        (
            "minimax-video-h3",
            "kling-video-v4",
            {"duration_seconds": 6, "resolution": "768P"},
        ),
        (
            "kling-video-motion-control-v3.0",
            "pixverse-video-c1",
            {
                "duration_seconds": 5,
                "resolution": "720p",
                "first_frame_url": "https://cdn.test/char.jpg",
                "motion_video_url": "https://cdn.test/motion.mp4",
            },
        ),
        (
            "pixverse-video-c1",
            "minimax-video-h3",
            {"duration_seconds": 5, "resolution": "540p"},
        ),
    ],
)
async def test_fallback_skips_incompatible_backup_models(
    primary_model: str,
    backup_model: str,
    request_overrides: dict[str, object],
) -> None:
    primary = RecordingProvider(error=VideoProviderRateLimited("429 rate limited"))
    backup = RecordingProvider()
    provider = FallbackVideoProvider([(primary, primary_model), (backup, backup_model)])

    with pytest.raises(VideoProviderRateLimited) as failure:
        await provider.submit(_request(primary_model, **request_overrides))

    assert primary.models == [primary_model]
    assert backup.models == []
    assert failure.value.attempt_count == 1
