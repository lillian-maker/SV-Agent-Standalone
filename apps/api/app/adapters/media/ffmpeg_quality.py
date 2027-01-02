import re
from pathlib import Path

from app.adapters.media._subprocess import MediaSubprocessTimeout, run_media_subprocess
from app.adapters.media.ffprobe import FfprobeMediaProbe
from app.ports.media_intake import (
    DownloadedMedia,
    MediaProbe,
    MediaProbeError,
)
from app.ports.media_quality import (
    MediaQualityError,
    MediaQualityResult,
)

_MEAN_VOLUME = re.compile(r"mean_volume:\s*(-?\d+(?:\.\d+)?) dB")
_MAX_VOLUME = re.compile(r"max_volume:\s*(-?\d+(?:\.\d+)?) dB")
_SILENCE_DURATION = re.compile(r"silence_duration:\s*(\d+(?:\.\d+)?)")
_BLACK_DURATION = re.compile(r"black_duration:\s*(\d+(?:\.\d+)?)")
_BLACK_INTERVAL = re.compile(
    r"black_start:\s*(\d+(?:\.\d+)?)\s+black_end:\s*(\d+(?:\.\d+)?)\s+black_duration:\s*(\d+(?:\.\d+)?)"
)

FIRST_SECOND_BLACK_MAX_SECONDS = 0.08


def compute_first_second_black_seconds(
    intervals: tuple[tuple[float, float], ...] | list[tuple[float, float]],
) -> float:
    """Total black-frame overlap inside the opening [0.0, 1.0] second window."""
    total = 0.0
    for start, end in intervals:
        overlap_start = max(0.0, float(start))
        overlap_end = min(1.0, float(end))
        if overlap_end > overlap_start:
            total += overlap_end - overlap_start
    return round(min(1.0, total), 3)


def evaluate_first_second_black_gate(
    first_second_black_seconds: float,
    *,
    max_seconds: float = FIRST_SECOND_BLACK_MAX_SECONDS,
) -> tuple[bool, str, str]:
    """Return ``(passed, verdict, detail)`` for the W6-Q1 v1.2 §3.5.5 opening black-frame gate."""
    measured = round(max(0.0, float(first_second_black_seconds)), 3)
    if measured > max_seconds:
        return (
            False,
            "fail_opening_black_frame",
            f"Opening first second contains {measured:.3f}s of black frames (max allowed {max_seconds:.2f}s).",
        )
    return (
        True,
        "pass",
        f"Opening first second black frames {measured:.3f}s within {max_seconds:.2f}s limit.",
    )


class FfmpegQualityProbe:
    def __init__(
        self,
        *,
        ffmpeg_path: str = "ffmpeg",
        probe: MediaProbe | None = None,
        timeout_seconds: float = 60.0,
    ) -> None:
        self.ffmpeg_path = ffmpeg_path
        self.probe = probe or FfprobeMediaProbe()
        self.timeout_seconds = timeout_seconds

    async def measure(self, path: Path) -> MediaQualityResult:
        try:
            media = await self.probe.probe(
                DownloadedMedia(
                    path=path,
                    sha256="",
                    size_bytes=0,
                    mime_type="video/mp4",
                )
            )
        except MediaProbeError as exc:
            raise MediaQualityError("The final artifact is not readable.") from exc
        black_seconds = 0.0
        black_intervals: tuple[tuple[float, float], ...] = ()
        first_second_black = 0.0
        if media.duration_seconds is not None and media.duration_seconds > 0:
            black_seconds, black_intervals = await self._measure_black(path)
            first_second_intervals = await self._measure_first_second_black(path)
            first_second_black = max(
                compute_first_second_black_seconds(black_intervals),
                compute_first_second_black_seconds(first_second_intervals),
            )
        _ok, opening_verdict, opening_detail = evaluate_first_second_black_gate(
            first_second_black
        )
        mean_volume: float | None = None
        max_volume: float | None = None
        silence_seconds = 0.0
        if media.has_audio:
            mean_volume, max_volume, silence_seconds = await self._measure_audio(path)
        return MediaQualityResult(
            mean_volume_db=mean_volume,
            max_volume_db=max_volume,
            silence_seconds=silence_seconds,
            black_seconds=black_seconds,
            has_audio=bool(media.has_audio),
            black_intervals=black_intervals,
            first_second_black_seconds=first_second_black,
            first_second_black_verdict=opening_verdict,
            first_second_black_detail=opening_detail,
        )

    async def _measure_first_second_black(
        self, path: Path
    ) -> tuple[tuple[float, float], ...]:
        """Fine-grained [0.0, 1.0]s blackdetect (d=0.04) so >0.08s opening black is never missed."""
        output = await self._run(
            [
                "-hide_banner",
                "-protocol_whitelist",
                "file",
                "-i",
                str(path.resolve()),
                "-t",
                "1.0",
                "-vf",
                "blackdetect=d=0.04:pix_th=0.10",
                "-an",
                "-f",
                "null",
                "--",
                "-",
            ]
        )
        intervals: list[tuple[float, float]] = []
        for match in _BLACK_INTERVAL.finditer(output):
            intervals.append((float(match.group(1)), float(match.group(2))))
        return tuple(intervals)

    async def _measure_black(self, path: Path) -> tuple[float, tuple[tuple[float, float], ...]]:
        output = await self._run(
            [
                "-hide_banner",
                "-protocol_whitelist",
                "file",
                "-i",
                str(path.resolve()),
                "-vf",
                "blackdetect=d=0.1:pix_th=0.10",
                "-an",
                "-f",
                "null",
                "--",
                "-",
            ]
        )
        intervals: list[tuple[float, float]] = []
        total = 0.0
        matches = list(_BLACK_INTERVAL.finditer(output))
        if matches:
            for match in matches:
                start = float(match.group(1))
                end = float(match.group(2))
                duration = float(match.group(3))
                intervals.append((start, end))
                total += duration
        else:
            total = sum(float(match) for match in _BLACK_DURATION.findall(output))
        return total, tuple(intervals)

    async def _measure_audio(self, path: Path) -> tuple[float | None, float | None, float]:
        output = await self._run(
            [
                "-hide_banner",
                "-protocol_whitelist",
                "file",
                "-i",
                str(path.resolve()),
                "-af",
                "volumedetect,silencedetect=noise=-35dB:d=0.5",
                "-f",
                "null",
                "--",
                "-",
            ]
        )
        mean = _MEAN_VOLUME.search(output)
        maximum = _MAX_VOLUME.search(output)
        silence = sum(float(match) for match in _SILENCE_DURATION.findall(output))
        return (
            float(mean.group(1)) if mean is not None else None,
            float(maximum.group(1)) if maximum is not None else None,
            silence,
        )

    async def _run(self, args: list[str]) -> str:
        try:
            returncode, _stdout, stderr = await run_media_subprocess(
                self.ffmpeg_path,
                args,
                timeout_seconds=self.timeout_seconds,
            )
        except FileNotFoundError as exc:
            raise MediaQualityError("ffmpeg is not installed.") from exc
        except MediaSubprocessTimeout as exc:
            raise MediaQualityError("ffmpeg timed out while measuring the final artifact.") from exc
        if returncode != 0:
            raise MediaQualityError("ffmpeg could not measure the final artifact.")
        return stderr.decode("utf-8", "ignore")
