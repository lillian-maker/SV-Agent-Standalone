import asyncio
import json
from typing import Any

from app.ports.media_intake import (
    DownloadedMedia,
    MediaProbeError,
    MediaProbeResult,
    MediaProbeUnavailable,
)


class FfprobeMediaProbe:
    def __init__(self, ffprobe_path: str = "ffprobe") -> None:
        self.ffprobe_path = ffprobe_path

    async def probe(self, media: DownloadedMedia) -> MediaProbeResult:
        try:
            process = await asyncio.create_subprocess_exec(
                self.ffprobe_path,
                "-v",
                "error",
                "-print_format",
                "json",
                "-show_format",
                "-show_streams",
                str(media.path),
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
            )
        except FileNotFoundError as exc:
            raise MediaProbeUnavailable("ffprobe is not installed.") from exc
        stdout, _stderr = await process.communicate()
        if process.returncode != 0:
            raise MediaProbeError("ffprobe could not read the media file.")
        try:
            payload = json.loads(stdout.decode("utf-8", "ignore"))
        except (json.JSONDecodeError, ValueError) as exc:
            raise MediaProbeError("ffprobe returned non-JSON output.") from exc
        if not isinstance(payload, dict):
            raise MediaProbeError("ffprobe returned an unexpected payload.")
        streams = payload.get("streams")
        streams = streams if isinstance(streams, list) else []
        video = next(
            (
                stream
                for stream in streams
                if isinstance(stream, dict) and stream.get("codec_type") == "video"
            ),
            None,
        )
        if video is None:
            raise MediaProbeError("The downloaded file has no video stream.")
        has_audio = any(
            isinstance(stream, dict) and stream.get("codec_type") == "audio" for stream in streams
        )
        fmt = payload.get("format")
        fmt = fmt if isinstance(fmt, dict) else {}
        duration = _number(fmt.get("duration")) or _number(video.get("duration"))
        return MediaProbeResult(
            duration_seconds=duration,
            width=_integer(video.get("width")),
            height=_integer(video.get("height")),
            video_codec=_text(video.get("codec_name")),
            has_audio=has_audio,
        )


def _number(value: Any) -> float | None:
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _integer(value: Any) -> int | None:
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _text(value: Any) -> str | None:
    return value if isinstance(value, str) and value else None
