import asyncio
from pathlib import Path

from app.ports.media_frames import (
    MediaFrameError,
    MediaFrameUnavailable,
)


class FfmpegFrameExtractor:
    def __init__(self, ffmpeg_path: str = "ffmpeg") -> None:
        self.ffmpeg_path = ffmpeg_path

    async def extract(
        self,
        source: Path,
        *,
        count: int,
        output_dir: Path,
    ) -> tuple[Path, ...]:
        output_dir.mkdir(parents=True, exist_ok=True)
        pattern = output_dir / "frame-%02d.jpg"
        try:
            process = await asyncio.create_subprocess_exec(
                self.ffmpeg_path,
                "-y",
                "-loglevel",
                "error",
                "-i",
                str(source.resolve()),
                "-vf",
                "thumbnail=100,scale='min(512,iw)':-2",
                "-frames:v",
                str(max(1, min(count, 4))),
                "-vsync",
                "vfr",
                str(pattern),
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
            )
        except FileNotFoundError as exc:
            raise MediaFrameUnavailable("ffmpeg is not installed.") from exc
        _stdout, stderr = await process.communicate()
        if process.returncode != 0:
            detail = stderr.decode("utf-8", "ignore").strip()[:300]
            raise MediaFrameError(
                detail or "ffmpeg could not extract frames from the video."
            )
        frames = tuple(sorted(output_dir.glob("frame-*.jpg")))
        if not frames:
            raise MediaFrameError("ffmpeg returned no frames.")
        return frames
