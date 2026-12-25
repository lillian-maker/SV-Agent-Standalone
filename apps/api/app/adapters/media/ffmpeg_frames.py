from pathlib import Path

from app.adapters.media._subprocess import MediaSubprocessTimeout, run_media_subprocess
from app.ports.media_frames import (
    MediaFrameError,
    MediaFrameUnavailable,
)


class FfmpegFrameExtractor:
    def __init__(
        self,
        ffmpeg_path: str = "ffmpeg",
        *,
        timeout_seconds: float = 30.0,
    ) -> None:
        self.ffmpeg_path = ffmpeg_path
        self.timeout_seconds = timeout_seconds

    async def extract(
        self,
        source: Path,
        *,
        count: int,
        output_dir: Path,
    ) -> tuple[Path, ...]:
        output_dir.mkdir(parents=True, exist_ok=True)
        pattern = output_dir / "frame-%02d.jpg"
        args = [
            "-y",
            "-loglevel",
            "error",
            "-protocol_whitelist",
            "file",
            "-i",
            str(source.resolve()),
            "-vf",
            "thumbnail=100,scale='min(512,iw)':-2",
            "-frames:v",
            str(max(1, min(count, 4))),
            "-vsync",
            "vfr",
            "--",
            str(pattern),
        ]
        try:
            returncode, _stdout, stderr = await run_media_subprocess(
                self.ffmpeg_path,
                args,
                timeout_seconds=self.timeout_seconds,
            )
        except FileNotFoundError as exc:
            raise MediaFrameUnavailable("ffmpeg is not installed.") from exc
        except MediaSubprocessTimeout as exc:
            raise MediaFrameError("ffmpeg timed out while extracting frames.") from exc
        if returncode != 0:
            detail = stderr.decode("utf-8", "ignore").strip()[:300]
            raise MediaFrameError(
                detail or "ffmpeg could not extract frames from the video."
            )
        frames = tuple(sorted(output_dir.glob("frame-*.jpg")))
        if not frames:
            raise MediaFrameError("ffmpeg returned no frames.")
        return frames
