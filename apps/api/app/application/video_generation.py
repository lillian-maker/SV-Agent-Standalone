import asyncio
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from pathlib import Path

from app.domain.video.contracts import VideoTaskState
from app.ports.media_intake import MediaIntake, MediaProbe
from app.ports.video_provider import (
    VideoGenerationRequest,
    VideoOutputInvalid,
    VideoProvider,
    VideoSubmission,
    VideoTaskStatus,
)


class VideoGenerationTimeout(Exception):
    code = "VIDEO_GENERATION_TIMEOUT"


class VideoGenerationFailed(Exception):
    code = "VIDEO_GENERATION_FAILED"

    def __init__(self, status: VideoTaskStatus) -> None:
        super().__init__(status.error_message or "Video generation failed.")
        self.status = status


@dataclass(frozen=True, slots=True)
class VideoArtifact:
    path: Path
    sha256: str
    size_bytes: int
    mime_type: str
    duration_seconds: float | None
    width: int | None
    height: int | None
    video_codec: str | None
    has_audio: bool | None


@dataclass(frozen=True, slots=True)
class VideoGenerationResult:
    submission: VideoSubmission
    status: VideoTaskStatus
    artifact: VideoArtifact


class VideoGenerationService:
    def __init__(
        self,
        provider: VideoProvider,
        intake: MediaIntake,
        probe: MediaProbe,
        *,
        poll_interval_seconds: float = 5.0,
        max_polls: int = 60,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
    ) -> None:
        if poll_interval_seconds <= 0:
            raise ValueError("poll_interval_seconds must be positive")
        if max_polls < 1:
            raise ValueError("max_polls must be at least 1")
        self.provider = provider
        self.intake = intake
        self.probe = probe
        self.poll_interval_seconds = poll_interval_seconds
        self.max_polls = max_polls
        self.sleep = sleep

    async def generate(
        self,
        request: VideoGenerationRequest,
        destination_dir: Path,
    ) -> VideoGenerationResult:
        submission = await self.submit(request)
        return await self.complete(submission, destination_dir)

    async def submit(self, request: VideoGenerationRequest) -> VideoSubmission:
        return await self.provider.submit(request)

    async def complete(
        self,
        submission: VideoSubmission,
        destination_dir: Path,
    ) -> VideoGenerationResult:
        for attempt in range(self.max_polls):
            status = await self.provider.get_status(submission)
            if status.state is VideoTaskState.SUCCEEDED:
                if not status.output_url:
                    raise VideoOutputInvalid(
                        "Video provider reported success without an output URL."
                    )
                media = await self.intake.download(status.output_url, destination_dir)
                probe = await self.probe.probe(media)
                artifact = VideoArtifact(
                    path=media.path,
                    sha256=media.sha256,
                    size_bytes=media.size_bytes,
                    mime_type=media.mime_type,
                    duration_seconds=probe.duration_seconds,
                    width=probe.width,
                    height=probe.height,
                    video_codec=probe.video_codec,
                    has_audio=probe.has_audio,
                )
                return VideoGenerationResult(
                    submission=submission,
                    status=status,
                    artifact=artifact,
                )
            if status.state in (VideoTaskState.FAILED, VideoTaskState.CANCELLED):
                raise VideoGenerationFailed(status)
            if attempt + 1 < self.max_polls:
                await self.sleep(self.poll_interval_seconds)
        raise VideoGenerationTimeout(
            f"Video task {submission.task_id} did not finish within {self.max_polls} polls."
        )
