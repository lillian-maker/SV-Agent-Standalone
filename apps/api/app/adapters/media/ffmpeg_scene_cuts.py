"""Local free FFmpeg scene-cut detector, perceptual dHash, and PCM audio fingerprint (B7 / AD-10).

Zero third-party dependencies (invokes ffmpeg/ffprobe via repo subprocess helper only).
"""

from __future__ import annotations

import json
import re
from pathlib import Path

from app.adapters.media._subprocess import MediaSubprocessTimeout, run_media_subprocess
from app.domain.viral_replication.originality import (
    compute_audio_fingerprint_from_pcm_s16le,
    compute_dhash_from_gray_9x8,
)
from app.ports.viral_replication import (
    SceneAnalysisResult,
    SceneCut,
    SceneCutDetectorError,
)

_PTS_TIME_RE = re.compile(r"pts_time:([0-9]+(?:\.[0-9]+)?)")
_MIN_CUT_GAP_SECONDS = 0.2


class FfmpegSceneCutDetector:
    """Detect scene cuts, 64-bit frame dHashes, and audio envelope fingerprints locally."""

    def __init__(
        self,
        ffmpeg_path: str = "ffmpeg",
        ffprobe_path: str = "ffprobe",
        *,
        scene_threshold: float = 0.35,
        timeout_seconds: float = 45.0,
    ) -> None:
        self.ffmpeg_path = ffmpeg_path
        self.ffprobe_path = ffprobe_path
        self.scene_threshold = scene_threshold
        self.timeout_seconds = timeout_seconds

    async def _probe_duration_and_audio(self, source: Path) -> tuple[float, bool]:
        args = [
            "-v",
            "error",
            "-print_format",
            "json",
            "-show_format",
            "-show_streams",
            "--",
            str(source.resolve()),
        ]
        try:
            rc, stdout, stderr = await run_media_subprocess(
                self.ffprobe_path,
                args,
                timeout_seconds=self.timeout_seconds,
            )
        except FileNotFoundError as exc:
            raise SceneCutDetectorError("ffprobe is not installed.") from exc
        except MediaSubprocessTimeout as exc:
            raise SceneCutDetectorError("ffprobe timed out.") from exc
        if rc != 0:
            raise SceneCutDetectorError(
                stderr.decode("utf-8", "ignore").strip()[:200] or "ffprobe failed."
            )
        try:
            info = json.loads(stdout.decode("utf-8", "ignore"))
        except ValueError as exc:
            raise SceneCutDetectorError("ffprobe returned invalid JSON.") from exc
        streams = info.get("streams") or []
        has_video = any(s.get("codec_type") == "video" for s in streams)
        if not has_video:
            raise SceneCutDetectorError("Reference file contains no video stream.")
        has_audio = any(s.get("codec_type") == "audio" for s in streams)
        raw_dur = (info.get("format") or {}).get("duration")
        if raw_dur is None:
            raise SceneCutDetectorError("Unable to determine video duration.")
        try:
            duration = float(raw_dur)
        except (TypeError, ValueError) as exc:
            raise SceneCutDetectorError("Unable to determine video duration.") from exc
        if duration <= 0:
            raise SceneCutDetectorError("Video duration must be positive.")
        return duration, has_audio

    async def _detect_cut_times(self, source: Path, *, duration: float) -> list[float]:
        vf = f"select='gt(scene,{self.scene_threshold})',showinfo"
        args = [
            "-hide_banner",
            "-nostats",
            "-loglevel",
            "info",
            "-protocol_whitelist",
            "file",
            "-i",
            str(source.resolve()),
            "-vf",
            vf,
            "-f",
            "null",
            "-",
        ]
        try:
            rc, _stdout, stderr = await run_media_subprocess(
                self.ffmpeg_path,
                args,
                timeout_seconds=self.timeout_seconds,
            )
        except FileNotFoundError as exc:
            raise SceneCutDetectorError("ffmpeg is not installed.") from exc
        except MediaSubprocessTimeout as exc:
            raise SceneCutDetectorError("ffmpeg scene detection timed out.") from exc
        if rc != 0:
            raise SceneCutDetectorError(
                stderr.decode("utf-8", "ignore").strip()[:200]
                or "ffmpeg scene detection failed."
            )
        text = stderr.decode("utf-8", "ignore")
        points: list[float] = []
        for match in _PTS_TIME_RE.finditer(text):
            t = float(match.group(1))
            if t <= _MIN_CUT_GAP_SECONDS or t >= duration - _MIN_CUT_GAP_SECONDS:
                continue
            if not points or t - points[-1] >= _MIN_CUT_GAP_SECONDS:
                points.append(round(t, 3))
        return points

    async def extract_frame_dhashes(
        self,
        source: Path,
        *,
        fps: float = 1.0,
        max_frames: int = 12,
    ) -> tuple[str, ...]:
        args = [
            "-hide_banner",
            "-nostats",
            "-loglevel",
            "error",
            "-protocol_whitelist",
            "file",
            "-i",
            str(source.resolve()),
            "-vf",
            f"fps={fps},scale=9:8,format=gray",
            "-frames:v",
            str(max(1, min(max_frames, 30))),
            "-f",
            "rawvideo",
            "pipe:1",
        ]
        try:
            rc, stdout, _stderr = await run_media_subprocess(
                self.ffmpeg_path,
                args,
                timeout_seconds=self.timeout_seconds,
            )
        except (FileNotFoundError, MediaSubprocessTimeout):
            return ()
        if rc != 0 or len(stdout) < 72:
            return ()
        hashes: list[str] = []
        for offset in range(0, len(stdout) - (len(stdout) % 72), 72):
            hashes.append(compute_dhash_from_gray_9x8(stdout[offset : offset + 72]))
        return tuple(hashes)

    async def extract_audio_fingerprint(self, source: Path) -> tuple[float, ...]:
        args = [
            "-hide_banner",
            "-nostats",
            "-loglevel",
            "error",
            "-protocol_whitelist",
            "file",
            "-i",
            str(source.resolve()),
            "-vn",
            "-ac",
            "1",
            "-ar",
            "8000",
            "-f",
            "s16le",
            "pipe:1",
        ]
        try:
            rc, stdout, _stderr = await run_media_subprocess(
                self.ffmpeg_path,
                args,
                timeout_seconds=self.timeout_seconds,
            )
        except (FileNotFoundError, MediaSubprocessTimeout):
            return ()
        if rc != 0 or len(stdout) < 2:
            return ()
        return tuple(compute_audio_fingerprint_from_pcm_s16le(stdout))

    async def analyze_media(
        self,
        source: Path,
        *,
        duration_seconds: float | None = None,
    ) -> SceneAnalysisResult:
        probed_duration, has_audio = await self._probe_duration_and_audio(source)
        dur = duration_seconds if (duration_seconds and duration_seconds > 0) else probed_duration
        cut_times = await self._detect_cut_times(source, duration=dur)
        cuts: tuple[SceneCut, ...]
        if not cut_times:
            cuts = (SceneCut(start_seconds=0.0, end_seconds=round(dur, 3), degraded=True),)
            degraded = True
        else:
            boundaries = [0.0, *cut_times, round(dur, 3)]
            cuts = tuple(
                SceneCut(
                    start_seconds=boundaries[i],
                    end_seconds=boundaries[i + 1],
                    degraded=False,
                )
                for i in range(len(boundaries) - 1)
                if boundaries[i + 1] > boundaries[i]
            )
            degraded = False

        frame_dhashes = await self.extract_frame_dhashes(source)
        audio_fp = await self.extract_audio_fingerprint(source) if has_audio else ()
        return SceneAnalysisResult(
            duration_seconds=round(dur, 3),
            cuts=cuts,
            degraded=degraded,
            frame_dhashes=frame_dhashes,
            audio_fingerprint=audio_fp,
            has_audio=has_audio and bool(audio_fp),
        )
