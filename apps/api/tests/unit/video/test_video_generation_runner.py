from pathlib import Path
from typing import Any

from app.application.video_generation_runner import run_video_generation
from app.domain.video.contracts import VideoTaskState
from app.domain.video.generation import (
    VideoGeneration,
    VideoGenerationStatus,
)
from app.domain.video.scenes import SceneKey
from app.ports.media_intake import DownloadedMedia, MediaProbeResult
from app.ports.video_provider import (
    VideoGenerationRequest,
    VideoProviderUnavailable,
    VideoSubmission,
    VideoTaskStatus,
)


class RecordingProvider:
    provider_label = "tokenhub"

    def __init__(
        self,
        states: list[VideoTaskState],
        *,
        submit_error: Exception | None = None,
    ) -> None:
        self.states = states
        self.submit_error = submit_error
        self.submits: list[VideoGenerationRequest] = []

    async def submit(self, request: VideoGenerationRequest) -> VideoSubmission:
        self.submits.append(request)
        if self.submit_error is not None:
            raise self.submit_error
        return VideoSubmission(
            provider=self.provider_label,
            model=request.model,
            task_id="task-1",
            state=VideoTaskState.QUEUED,
        )

    async def get_status(self, submission: VideoSubmission) -> VideoTaskStatus:
        state = self.states.pop(0) if self.states else VideoTaskState.SUCCEEDED
        return VideoTaskStatus(
            task_id=submission.task_id,
            state=state,
            output_url="https://cdn.test/video.mp4" if state is VideoTaskState.SUCCEEDED else None,
            provider_status=state.value,
        )


class AlwaysRunningProvider(RecordingProvider):
    async def get_status(self, submission: VideoSubmission) -> VideoTaskStatus:
        return VideoTaskStatus(
            task_id=submission.task_id,
            state=VideoTaskState.RUNNING,
            provider_status=VideoTaskState.RUNNING.value,
        )


class InMemoryPersister:
    def __init__(self) -> None:
        self.events: list[tuple[str, dict[str, Any], bool]] = []
        self.generation: VideoGeneration | None = None

    async def persist(
        self,
        generation: VideoGeneration,
        event_type: str,
        payload: dict[str, Any],
        *,
        save: bool = True,
    ) -> None:
        self.events.append((event_type, payload, save))
        self.generation = generation


class FakeIntake:
    async def download(self, _url: str, destination_dir: Path) -> DownloadedMedia:
        destination_dir.mkdir(parents=True, exist_ok=True)
        path = destination_dir / "clip.mp4"
        path.write_bytes(b"fake-video")
        return DownloadedMedia(
            path=path,
            sha256="a" * 64,
            size_bytes=10,
            mime_type="video/mp4",
        )


class FakeProbe:
    async def probe(self, _media: DownloadedMedia) -> MediaProbeResult:
        return MediaProbeResult(
            duration_seconds=3.0,
            width=720,
            height=1280,
            video_codec="h264",
            has_audio=False,
        )


def _generation() -> VideoGeneration:
    return VideoGeneration.create(
        scene=SceneKey.S1_PRODUCT_DIRECT,
        prompt="A product on a kitchen counter.",
        duration_seconds=5,
        resolution="720p",
        aspect_ratio="9:16",
        audio=False,
        idempotency_key="runner-001",
    )


async def test_fresh_generation_submits_polls_downloads_and_succeeds(
    tmp_path: Path,
) -> None:
    generation = _generation()
    provider = RecordingProvider([VideoTaskState.RUNNING, VideoTaskState.SUCCEEDED])
    persister = InMemoryPersister()
    sleeps: list[float] = []

    async def sleep(seconds: float) -> None:
        sleeps.append(seconds)

    result = await run_video_generation(
        generation,
        provider=provider,
        intake=FakeIntake(),
        probe=FakeProbe(),
        output_root=tmp_path,
        persister=persister,
        submit_attempted=False,
        poll_interval_seconds=1.0,
        max_polls=3,
        sleep=sleep,
    )

    assert result.status is VideoGenerationStatus.SUCCEEDED
    assert result.artifact is not None
    assert result.artifact.storage_path == f"{generation.id}/clip.mp4"
    assert result.artifact.has_audio is False
    assert provider.submits[0].model == generation.model
    assert [event[0] for event in persister.events] == [
        "video.generation.submit_attempted",
        "video.generation.submitted",
        "video.generation.running",
        "video.generation.succeeded",
    ]
    assert persister.events[0][2] is False
    assert sleeps == [1.0]


async def test_resume_submitted_skips_submit(tmp_path: Path) -> None:
    generation = _generation().mark_submitted(
        provider="tokenhub", provider_task_id="task-1", model="minimax-video-h3"
    )
    provider = RecordingProvider([VideoTaskState.SUCCEEDED])
    persister = InMemoryPersister()

    result = await run_video_generation(
        generation,
        provider=provider,
        intake=FakeIntake(),
        probe=FakeProbe(),
        output_root=tmp_path,
        persister=persister,
        submit_attempted=True,
        poll_interval_seconds=1.0,
        max_polls=3,
    )

    assert result.status is VideoGenerationStatus.SUCCEEDED
    assert provider.submits == []


async def test_unreconciled_submit_attempt_fails_closed(tmp_path: Path) -> None:
    provider = RecordingProvider([VideoTaskState.SUCCEEDED])
    persister = InMemoryPersister()

    result = await run_video_generation(
        _generation(),
        provider=provider,
        intake=FakeIntake(),
        probe=FakeProbe(),
        output_root=tmp_path,
        persister=persister,
        submit_attempted=True,
        poll_interval_seconds=1.0,
        max_polls=3,
    )

    assert result.status is VideoGenerationStatus.FAILED
    assert result.error_code == "VIDEO_SUBMIT_UNRECONCILED"
    assert provider.submits == []


async def test_submit_failure_marks_failed(tmp_path: Path) -> None:
    provider = RecordingProvider([], submit_error=VideoProviderUnavailable("provider down"))
    persister = InMemoryPersister()

    result = await run_video_generation(
        _generation(),
        provider=provider,
        intake=FakeIntake(),
        probe=FakeProbe(),
        output_root=tmp_path,
        persister=persister,
        submit_attempted=False,
        poll_interval_seconds=1.0,
        max_polls=3,
    )

    assert result.status is VideoGenerationStatus.FAILED
    assert result.error_code == "VIDEO_PROVIDER_UNAVAILABLE"
    assert persister.events[-1][0] == "video.generation.failed"


async def test_provider_failure_marks_failed(tmp_path: Path) -> None:
    generation = _generation().mark_submitted(
        provider="tokenhub", provider_task_id="task-1", model="minimax-video-h3"
    )
    provider = RecordingProvider([VideoTaskState.FAILED])
    persister = InMemoryPersister()

    result = await run_video_generation(
        generation,
        provider=provider,
        intake=FakeIntake(),
        probe=FakeProbe(),
        output_root=tmp_path,
        persister=persister,
        submit_attempted=True,
        poll_interval_seconds=1.0,
        max_polls=3,
    )

    assert result.status is VideoGenerationStatus.FAILED
    assert result.error_code == "VIDEO_GENERATION_FAILED"


async def test_timeout_marks_failed(tmp_path: Path) -> None:
    generation = _generation().mark_submitted(
        provider="tokenhub", provider_task_id="task-1", model="minimax-video-h3"
    )
    provider = AlwaysRunningProvider([])
    persister = InMemoryPersister()

    async def sleep(_seconds: float) -> None:
        return None

    result = await run_video_generation(
        generation,
        provider=provider,
        intake=FakeIntake(),
        probe=FakeProbe(),
        output_root=tmp_path,
        persister=persister,
        submit_attempted=True,
        poll_interval_seconds=1.0,
        max_polls=2,
        sleep=sleep,
    )

    assert result.status is VideoGenerationStatus.FAILED
    assert result.error_code == "VIDEO_GENERATION_TIMEOUT"
