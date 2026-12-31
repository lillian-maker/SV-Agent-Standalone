from dataclasses import dataclass
from pathlib import Path
from typing import Protocol


@dataclass(frozen=True, slots=True)
class DownloadedMedia:
    path: Path
    sha256: str
    size_bytes: int
    mime_type: str


@dataclass(frozen=True, slots=True)
class MediaProbeResult:
    duration_seconds: float | None
    width: int | None
    height: int | None
    video_codec: str | None
    has_audio: bool | None


class MediaIntakeError(Exception):
    code = "MEDIA_INTAKE_ERROR"


class MediaIntakeUnavailable(MediaIntakeError):
    code = "MEDIA_INTAKE_UNAVAILABLE"


class MediaIntakeRejected(MediaIntakeError):
    code = "MEDIA_INTAKE_REJECTED"


class MediaProbeError(Exception):
    code = "MEDIA_PROBE_ERROR"


class MediaProbeUnavailable(MediaProbeError):
    code = "MEDIA_PROBE_UNAVAILABLE"


class MediaIntake(Protocol):
    async def download(self, url: str, destination_dir: Path) -> DownloadedMedia: ...


class MediaProbe(Protocol):
    async def probe(self, media: DownloadedMedia) -> MediaProbeResult: ...

    async def probe_audio(self, media: DownloadedMedia) -> MediaProbeResult: ...
