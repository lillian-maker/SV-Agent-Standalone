import shutil
import subprocess
from pathlib import Path

import pytest

from app.adapters.media.ffmpeg_quality import FfmpegQualityProbe

pytestmark = pytest.mark.skipif(
    shutil.which("ffmpeg") is None or shutil.which("ffprobe") is None,
    reason="ffmpeg and ffprobe are required for quality tests",
)


def _video(path: Path, *, audio: bool) -> None:
    args = [
        "ffmpeg",
        "-y",
        "-loglevel",
        "error",
        "-f",
        "lavfi",
        "-i",
        "testsrc2=size=320x240:rate=15:duration=1",
    ]
    if audio:
        args.extend(["-f", "lavfi", "-i", "sine=frequency=440:duration=1"])
    args.extend(["-c:v", "libx264", "-pix_fmt", "yuv420p"])
    if audio:
        args.extend(["-c:a", "aac", "-shortest"])
    args.append(str(path))
    subprocess.run(args, check=True)


async def test_quality_probe_reads_audio_and_black_facts(tmp_path: Path) -> None:
    path = tmp_path / "final.mp4"
    _video(path, audio=True)

    result = await FfmpegQualityProbe().measure(path)

    assert result.has_audio is True
    assert result.mean_volume_db is not None
    assert result.max_volume_db is not None
    assert result.silence_seconds >= 0
    assert result.black_seconds >= 0


async def test_quality_probe_skips_audio_measurement_for_silent_video(
    tmp_path: Path,
) -> None:
    path = tmp_path / "silent.mp4"
    _video(path, audio=False)

    result = await FfmpegQualityProbe().measure(path)

    assert result.has_audio is False
    assert result.mean_volume_db is None
    assert result.max_volume_db is None
    assert result.silence_seconds == 0
