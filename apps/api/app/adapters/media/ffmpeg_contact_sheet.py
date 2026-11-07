import asyncio
from pathlib import Path

from app.ports.media_review import MediaContactSheetError


class FfmpegContactSheet:
    def __init__(self, ffmpeg_path: str = "ffmpeg") -> None:
        self.ffmpeg_path = ffmpeg_path

    async def create(self, video: Path, output_path: Path) -> Path:
        output_path.parent.mkdir(parents=True, exist_ok=True)
        try:
            process = await asyncio.create_subprocess_exec(
                self.ffmpeg_path,
                "-y",
                "-loglevel",
                "error",
                "-i",
                str(video.resolve()),
                "-vf",
                "fps=1,scale=240:-2,tile=3x3:padding=4:margin=4",
                "-frames:v",
                "1",
                str(output_path),
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
            )
        except FileNotFoundError as exc:
            raise MediaContactSheetError("ffmpeg is not installed.") from exc
        _stdout, stderr = await process.communicate()
        if process.returncode != 0 or not output_path.is_file():
            detail = stderr.decode("utf-8", "ignore").strip()[:300]
            raise MediaContactSheetError(
                detail or "ffmpeg could not create a contact sheet."
            )
        return output_path
