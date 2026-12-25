import ast
from pathlib import Path

import pytest

from app.application.video_poll_service import (
    VideoPollFailed,
    VideoPollService,
    VideoPollTimeout,
)
from app.domain.video.contracts import VideoTaskState
from app.ports.media_intake import DownloadedMedia, MediaProbeResult
from app.ports.video_provider import (
    VideoGenerationRequest,
    VideoOutputInvalid,
    VideoSubmission,
    VideoTaskStatus,
)
from app.worker.celery_app import celery_app


class StaticStatusProvider:
    provider_label = "fake"

    def __init__(self, states: list[VideoTaskState]) -> None:
        self.states = states
        self.index = 0

    async def submit(self, request: VideoGenerationRequest) -> VideoSubmission:
        return VideoSubmission(
            provider=self.provider_label,
            model=request.model,
            task_id="task-1",
            state=VideoTaskState.QUEUED,
        )

    async def get_status(self, submission: VideoSubmission) -> VideoTaskStatus:
        state = self.states[min(self.index, len(self.states) - 1)]
        self.index += 1
        return VideoTaskStatus(
            task_id=submission.task_id,
            state=state,
            output_url="https://cdn.test/video.mp4" if state is VideoTaskState.SUCCEEDED else None,
        )


class FakeIntake:
    async def download(self, _url: str, destination_dir: Path) -> DownloadedMedia:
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
            duration_seconds=5.0,
            width=720,
            height=1280,
            video_codec="h264",
            has_audio=True,
        )


def _request() -> VideoGenerationRequest:
    return VideoGenerationRequest(
        model="pixverse-video-c1",
        prompt="A product on a kitchen counter.",
        duration_seconds=5,
        resolution="720p",
        aspect_ratio="9:16",
        idempotency_key="video-poll-001",
    )


def _service(provider: StaticStatusProvider, calls: list[float]) -> VideoPollService:
    async def sleep(seconds: float) -> None:
        calls.append(seconds)

    return VideoPollService(
        provider,
        FakeIntake(),
        FakeProbe(),
        poll_interval_seconds=1.0,
        max_polls=3,
        sleep=sleep,
    )


async def test_polls_until_success_then_downloads_and_probes(tmp_path: Path) -> None:
    calls: list[float] = []
    provider = StaticStatusProvider([VideoTaskState.RUNNING, VideoTaskState.SUCCEEDED])

    result = await _service(provider, calls).generate(_request(), tmp_path)

    assert calls == [1.0]
    assert result.artifact.path == tmp_path / "clip.mp4"
    assert result.artifact.sha256 == "a" * 64
    assert result.artifact.duration_seconds == 5.0
    assert result.artifact.has_audio is True


async def test_poll_once_returns_none_while_running_then_result(tmp_path: Path) -> None:
    calls: list[float] = []
    provider = StaticStatusProvider([VideoTaskState.QUEUED, VideoTaskState.RUNNING, VideoTaskState.SUCCEEDED])
    service = _service(provider, calls)
    submission = await service.submit(_request())

    assert await service.poll_once(submission, tmp_path) is None
    assert await service.poll_once(submission, tmp_path) is None
    result = await service.poll_once(submission, tmp_path)

    assert result is not None
    assert result.artifact.path == tmp_path / "clip.mp4"
    assert calls == []


async def test_terminal_failure_is_reported(tmp_path: Path) -> None:
    calls: list[float] = []
    provider = StaticStatusProvider([VideoTaskState.FAILED])

    with pytest.raises(VideoPollFailed):
        await _service(provider, calls).generate(_request(), tmp_path)


async def test_polling_timeout_is_reported(tmp_path: Path) -> None:
    calls: list[float] = []
    provider = StaticStatusProvider([VideoTaskState.RUNNING])

    with pytest.raises(VideoPollTimeout):
        await _service(provider, calls).generate(_request(), tmp_path)

    assert calls == [1.0, 1.0]


async def test_success_without_an_output_url_is_invalid(tmp_path: Path) -> None:
    calls: list[float] = []

    class MissingUrlProvider(StaticStatusProvider):
        async def get_status(self, submission: VideoSubmission) -> VideoTaskStatus:
            return VideoTaskStatus(task_id=submission.task_id, state=VideoTaskState.SUCCEEDED)

    with pytest.raises(VideoOutputInvalid):
        await _service(MissingUrlProvider([VideoTaskState.SUCCEEDED]), calls).generate(
            _request(), tmp_path
        )


def test_video_projects_and_worker_do_not_reference_retired_video_generation_modules() -> None:
    app_root = Path(__file__).parents[3] / "app"
    checked = [
        *sorted((app_root / "application").glob("video_project*.py")),
        *sorted((app_root / "api" / "routes").glob("video_project*.py")),
        app_root / "worker" / "tasks.py",
    ]
    forbidden_fragments = (
        "app.application.video_generation",
        "app.application.video_generations",
        "app.application.video_generation_runner",
        "app.application.video_generation_persistence",
        "app.api.routes.video_generations",
        "generate_video",
    )
    for path in checked:
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom) and node.module:
                assert not any(
                    node.module == frag or node.module.startswith(f"{frag}.")
                    for frag in forbidden_fragments
                ), f"{path} imports retired module {node.module}"
            if isinstance(node, ast.Import):
                for alias in node.names:
                    assert not any(
                        alias.name == frag or alias.name.startswith(f"{frag}.")
                        for frag in forbidden_fragments
                    ), f"{path} imports retired module {alias.name}"
    assert "app.worker.tasks.generate_video" not in celery_app.tasks
