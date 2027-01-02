import shutil
import subprocess
from pathlib import Path

import pytest

from app.adapters.media._subprocess import MediaSubprocessTimeout, run_media_subprocess
from app.adapters.media.ffmpeg_contact_sheet import FfmpegContactSheet
from app.adapters.media.ffmpeg_frames import FfmpegFrameExtractor
from app.adapters.media.ffmpeg_quality import FfmpegQualityProbe
from app.ports.media_frames import MediaFrameError
from app.ports.media_quality import MediaQualityError
from app.ports.media_review import MediaContactSheetError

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

    # Real ffmpeg smoke & timeout kill/reap checks across media adapters.
    sheet = await FfmpegContactSheet(timeout_seconds=15.0).create(path, tmp_path / "sheet.jpg")
    assert sheet.is_file() and sheet.stat().st_size > 0
    frames = await FfmpegFrameExtractor(timeout_seconds=15.0).extract(
        path, count=2, output_dir=tmp_path / "frames"
    )
    assert len(frames) >= 1

    with pytest.raises(MediaContactSheetError, match="timed out"):
        await FfmpegContactSheet(timeout_seconds=0.001).create(path, tmp_path / "slow.jpg")
    with pytest.raises(MediaFrameError, match="timed out"):
        await FfmpegFrameExtractor(timeout_seconds=0.001).extract(
            path, count=1, output_dir=tmp_path / "slow_frames"
        )
    with pytest.raises(MediaQualityError, match="timed out"):
        await FfmpegQualityProbe(timeout_seconds=0.001).measure(path)
    with pytest.raises(MediaSubprocessTimeout):
        await run_media_subprocess(
            "ffmpeg",
            [
                "-y",
                "-loglevel",
                "error",
                "-f",
                "lavfi",
                "-i",
                "testsrc2=size=640x480:rate=30",
                "-c:v",
                "libx264",
                "-preset",
                "veryslow",
                "--",
                str(tmp_path / "never.mp4"),
            ],
            timeout_seconds=0.3,
        )
    proc = Path("/proc")
    if proc.is_dir():
        leftover: list[str] = []
        for entry in proc.iterdir():
            if not entry.name.isdigit():
                continue
            try:
                cmdline = (entry / "cmdline").read_text(encoding="utf-8", errors="ignore")
            except OSError:
                continue
            if "ffmpeg" in cmdline and "pytest" not in cmdline:
                leftover.append(entry.name)
        assert leftover == []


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


async def test_w6_i3_first_second_black_frame_gate(tmp_path: Path) -> None:
    """Opening 0.5s black segment fails the gate; clean bright opening passes without false alarm."""
    import asyncio

    black_head = tmp_path / "black_head.mp4"

    def _make_black_head() -> None:
        subprocess.run(
            [
                "ffmpeg",
                "-y",
                "-loglevel",
                "error",
                "-f",
                "lavfi",
                "-i",
                "color=c=black:s=320x240:r=25:d=0.5",
                "-f",
                "lavfi",
                "-i",
                "testsrc2=size=320x240:rate=25:duration=1.5",
                "-filter_complex",
                "[0:v][1:v]concat=n=2:v=1:a=0[v]",
                "-map",
                "[v]",
                "-c:v",
                "libx264",
                "-preset",
                "ultrafast",
                "-pix_fmt",
                "yuv420p",
                str(black_head),
            ],
            check=True,
        )

    await asyncio.to_thread(_make_black_head)
    res_black = await FfmpegQualityProbe().measure(black_head)
    assert res_black.first_second_black_seconds >= 0.4
    assert res_black.first_second_black_verdict == "fail_opening_black_frame"
    assert "0.08" in res_black.first_second_black_detail

    clean_head = tmp_path / "clean_head.mp4"
    _video(clean_head, audio=True)
    res_clean = await FfmpegQualityProbe().measure(clean_head)
    assert res_clean.first_second_black_seconds <= 0.08
    assert res_clean.first_second_black_verdict == "pass"
