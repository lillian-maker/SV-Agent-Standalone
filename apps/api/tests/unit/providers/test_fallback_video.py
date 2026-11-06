import pytest

from app.adapters.providers.fallback_video import FallbackVideoProvider
from app.domain.video.contracts import VideoTaskState
from app.ports.video_provider import (
    VideoGenerationRequest,
    VideoProviderUnavailable,
    VideoSubmission,
    VideoTaskStatus,
)


class RecordingProvider:
    def __init__(
        self,
        *,
        label: str = "recording",
        fail: bool = False,
        output_url: str = "https://cdn.test/video.mp4",
    ) -> None:
        self.provider_label = label
        self.fail = fail
        self.output_url = output_url
        self.models: list[str] = []

    async def submit(self, request: VideoGenerationRequest) -> VideoSubmission:
        self.models.append(request.model)
        if self.fail:
            raise VideoProviderUnavailable("submit failed")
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


def _request() -> VideoGenerationRequest:
    return VideoGenerationRequest(
        model="primary-model",
        prompt="A product on a kitchen counter.",
        duration_seconds=5,
        resolution="720p",
        aspect_ratio="9:16",
        idempotency_key="fallback-001",
    )


async def test_fallback_submits_the_backup_model() -> None:
    failing = RecordingProvider(fail=True)
    succeeding = RecordingProvider()
    provider = FallbackVideoProvider([(failing, "primary-model"), (succeeding, "backup-model")])

    submission = await provider.submit(_request())

    assert failing.models == ["primary-model"]
    assert succeeding.models == ["backup-model"]
    assert submission.model == "backup-model"
    assert provider.last_attempt_count == 2


async def test_fallback_raises_the_last_error() -> None:
    provider = FallbackVideoProvider(
        [
            (RecordingProvider(fail=True), "primary-model"),
            (RecordingProvider(fail=True), "backup-model"),
        ]
    )

    with pytest.raises(VideoProviderUnavailable) as failure:
        await provider.submit(_request())

    assert failure.value.attempt_count == 2


async def test_status_uses_the_submitting_provider() -> None:
    primary = RecordingProvider(
        label="primary", fail=True, output_url="https://cdn.test/primary.mp4"
    )
    backup = RecordingProvider(label="backup", output_url="https://cdn.test/backup.mp4")
    provider = FallbackVideoProvider([(primary, "a"), (backup, "b")])

    submission = await provider.submit(_request())
    status = await provider.get_status(submission)

    assert status.state is VideoTaskState.SUCCEEDED
    assert status.output_url == "https://cdn.test/backup.mp4"
