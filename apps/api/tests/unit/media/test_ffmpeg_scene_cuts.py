"""Real FFmpeg scene-cut, dHash, and local PCM audio fingerprint tests (B7 / AD-10).

Registered in tools/ci/ffmpeg_media_tests.json (executed in container & main-full CI).
Generates synthetic lavfi videos on the fly; commits ZERO binary media fixtures.
"""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest

from app.adapters.media.ffmpeg_scene_cuts import FfmpegSceneCutDetector
from app.domain.viral_replication.originality import (
    audio_fingerprint_similarity,
    hamming_distance_64,
)

pytestmark = pytest.mark.skipif(
    shutil.which("ffmpeg") is None or shutil.which("ffprobe") is None,
    reason="ffmpeg and ffprobe are required for viral replication scene-cut tests",
)


def _run_ffmpeg(args: list[str]) -> None:
    proc = subprocess.run(
        ["ffmpeg", "-y", "-hide_banner", "-loglevel", "error", *args],
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr


def _build_known_cuts_video(dest: Path) -> None:
    """Create a 9-second MP4 with hard color/pattern cuts at t=3.0s and t=6.0s plus 440Hz tone."""
    _run_ffmpeg(
        [
            "-f",
            "lavfi",
            "-i",
            "testsrc=duration=3:size=320x240:rate=15",
            "-f",
            "lavfi",
            "-i",
            "color=c=red:s=320x240:d=3:r=15",
            "-f",
            "lavfi",
            "-i",
            "smptebars=duration=3:size=320x240:rate=15",
            "-f",
            "lavfi",
            "-i",
            "sine=frequency=440:duration=9:sample_rate=16000",
            "-filter_complex",
            "[0:v][1:v][2:v]concat=n=3:v=1:a=0[v]",
            "-map",
            "[v]",
            "-map",
            "3:a",
            "-c:v",
            "libx264",
            "-pix_fmt",
            "yuv420p",
            "-c:a",
            "aac",
            "-shortest",
            str(dest),
        ]
    )


def _build_solid_silent_video(dest: Path) -> None:
    _run_ffmpeg(
        [
            "-f",
            "lavfi",
            "-i",
            "color=c=navy:s=320x240:d=4:r=15",
            "-c:v",
            "libx264",
            "-pix_fmt",
            "yuv420p",
            str(dest),
        ]
    )


async def test_ffmpeg_scene_cuts_accuracy_within_0_25s(tmp_path: Path) -> None:
    video = tmp_path / "known_cuts.mp4"
    _build_known_cuts_video(video)

    detector = FfmpegSceneCutDetector()
    res = await detector.analyze_media(video)
    assert res.degraded is False
    assert abs(res.duration_seconds - 9.0) <= 0.35
    assert len(res.cuts) == 3

    detected_bounds = [c.end_seconds for c in res.cuts[:-1]]
    for expected, actual in zip((3.0, 6.0), detected_bounds, strict=True):
        assert abs(actual - expected) <= 0.25, (
            f"Expected cut near {expected}s, detected {actual}s"
        )

    assert len(res.frame_dhashes) >= 3
    assert res.has_audio is True
    assert len(res.audio_fingerprint) == 32

    # Deterministic repeat run produces identical hashes and fingerprint.
    res2 = await detector.analyze_media(video)
    assert res2.frame_dhashes == res.frame_dhashes
    assert res2.audio_fingerprint == res.audio_fingerprint
    assert hamming_distance_64(res.frame_dhashes[0], res2.frame_dhashes[0]) == 0
    assert (audio_fingerprint_similarity(res.audio_fingerprint, res2.audio_fingerprint) or 0.0) == pytest.approx(1.0)


async def test_ffmpeg_scene_cuts_solid_silent_degrades_cleanly(tmp_path: Path) -> None:
    video = tmp_path / "solid_silent.mp4"
    _build_solid_silent_video(video)

    detector = FfmpegSceneCutDetector()
    res = await detector.analyze_media(video)
    assert res.degraded is True
    assert len(res.cuts) == 1
    assert res.cuts[0].degraded is True
    assert res.cuts[0].start_seconds == 0.0
    assert abs(res.cuts[0].end_seconds - 4.0) <= 0.35
    assert res.has_audio is False
    assert res.audio_fingerprint == ()
