from dataclasses import dataclass
from pathlib import Path
from typing import Protocol


@dataclass(frozen=True, slots=True)
class MediaQualityResult:
    mean_volume_db: float | None
    max_volume_db: float | None
    silence_seconds: float
    black_seconds: float
    has_audio: bool
    black_intervals: tuple[tuple[float, float], ...] = ()


class MediaQualityError(Exception):
    code = "MEDIA_QUALITY_ERROR"


class MediaQualityProbe(Protocol):
    async def measure(self, path: Path) -> MediaQualityResult: ...
