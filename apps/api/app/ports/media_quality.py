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
    first_second_black_seconds: float = 0.0
    first_second_black_verdict: str = "pass"
    first_second_black_detail: str = ""


class MediaQualityError(Exception):
    code = "MEDIA_QUALITY_ERROR"


class MediaQualityProbe(Protocol):
    async def measure(self, path: Path) -> MediaQualityResult: ...
