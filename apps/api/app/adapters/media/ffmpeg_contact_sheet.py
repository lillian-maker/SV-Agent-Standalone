from pathlib import Path

from app.adapters.media._subprocess import MediaSubprocessTimeout, run_media_subprocess
from app.ports.media_review import MediaContactSheetError


class FfmpegContactSheet:
    def __init__(
        self,
        ffmpeg_path: str = "ffmpeg",
        *,
        timeout_seconds: float = 15.0,
    ) -> None:
        self.ffmpeg_path = ffmpeg_path
        self.timeout_seconds = timeout_seconds

    async def create(self, video: Path, output_path: Path) -> Path:
        output_path.parent.mkdir(parents=True, exist_ok=True)
        args = [
            "-y",
            "-loglevel",
            "error",
            "-protocol_whitelist",
            "file",
            "-i",
            str(video.resolve()),
            "-vf",
            "fps=1,scale=240:-2,tile=3x3:padding=4:margin=4",
            "-frames:v",
            "1",
            "--",
            str(output_path),
        ]
        try:
            returncode, _stdout, stderr = await run_media_subprocess(
                self.ffmpeg_path,
                args,
                timeout_seconds=self.timeout_seconds,
            )
        except FileNotFoundError as exc:
            raise MediaContactSheetError("ffmpeg is not installed.") from exc
        except MediaSubprocessTimeout as exc:
            raise MediaContactSheetError(
                "ffmpeg timed out while creating a contact sheet."
            ) from exc
        if returncode != 0 or not output_path.is_file():
            detail = stderr.decode("utf-8", "ignore").strip()[:300]
            raise MediaContactSheetError(
                detail or "ffmpeg could not create a contact sheet."
            )
        return output_path
