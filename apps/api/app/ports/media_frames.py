from pathlib import Path
from typing import Protocol


class MediaFrameError(Exception):
    code = "MEDIA_FRAME_ERROR"


class MediaFrameUnavailable(MediaFrameError):
    code = "MEDIA_FRAME_UNAVAILABLE"


class MediaFrameExtractor(Protocol):
    async def extract(
        self,
        source: Path,
        *,
        count: int,
        output_dir: Path,
    ) -> tuple[Path, ...]: ...
