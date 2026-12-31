import json
from typing import Any

from app.adapters.media._subprocess import MediaSubprocessTimeout, run_media_subprocess
from app.ports.media_intake import (
    DownloadedMedia,
    MediaProbeError,
    MediaProbeResult,
    MediaProbeUnavailable,
)


class FfprobeMediaProbe:
    def __init__(
        self,
        ffprobe_path: str = "ffprobe",
        *,
        timeout_seconds: float = 30.0,
    ) -> None:
        self.ffprobe_path = ffprobe_path
        self.timeout_seconds = timeout_seconds

    async def _run_ffprobe_json(self, media: DownloadedMedia) -> dict[str, Any]:
        resolved = str(media.path.resolve())
        args = [
            "-v",
            "error",
            "-protocol_whitelist",
            "file",
            "-print_format",
            "json",
            "-show_format",
            "-show_streams",
            "--",
            resolved,
        ]
        try:
            returncode, stdout, _stderr = await run_media_subprocess(
                self.ffprobe_path,
                args,
                timeout_seconds=self.timeout_seconds,
            )
        except FileNotFoundError as exc:
            raise MediaProbeUnavailable("ffprobe is not installed.") from exc
        except MediaSubprocessTimeout as exc:
            raise MediaProbeError("ffprobe timed out while reading the media file.") from exc
        if returncode != 0:
            raise MediaProbeError("ffprobe could not read the media file.")
        try:
            payload = json.loads(stdout.decode("utf-8", "ignore"))
        except (json.JSONDecodeError, ValueError) as exc:
            raise MediaProbeError("ffprobe returned non-JSON output.") from exc
        if not isinstance(payload, dict):
            raise MediaProbeError("ffprobe returned an unexpected payload.")
        return payload

    async def probe(self, media: DownloadedMedia) -> MediaProbeResult:
        payload = await self._run_ffprobe_json(media)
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

    async def probe_audio(self, media: DownloadedMedia) -> MediaProbeResult:
        payload = await self._run_ffprobe_json(media)
        streams = payload.get("streams")
        streams = streams if isinstance(streams, list) else []
        audio = next(
            (
                stream
                for stream in streams
                if isinstance(stream, dict) and stream.get("codec_type") == "audio"
            ),
            None,
        )
        if audio is None:
            raise MediaProbeError("The downloaded file has no audio stream.")
        fmt = payload.get("format")
        fmt = fmt if isinstance(fmt, dict) else {}
        duration = _number(audio.get("duration")) or _number(fmt.get("duration"))
        return MediaProbeResult(
            duration_seconds=duration,
            width=None,
            height=None,
            video_codec=None,
            has_audio=True,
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
