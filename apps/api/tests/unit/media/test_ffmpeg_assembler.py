import asyncio
import shutil
import subprocess
from pathlib import Path

import pytest

from app.adapters.media.ffmpeg_assembler import FfmpegMediaAssembler
from app.ports.media_assembly import MediaAssemblyError, MediaAssemblyRequest

pytestmark = pytest.mark.skipif(
    shutil.which("ffmpeg") is None or shutil.which("ffprobe") is None,
    reason="ffmpeg and ffprobe are required for the assembler tests",
)


def _clip(path: Path, color: str, duration: int = 1) -> Path:
    subprocess.run(
        [
            "ffmpeg",
            "-y",
            "-loglevel",
            "error",
            "-f",
            "lavfi",
            "-i",
            f"color=c={color}:s=320x240:d={duration}",
            "-c:v",
            "libx264",
            "-pix_fmt",
            "yuv420p",
            "-an",
            str(path),
        ],
        check=True,
        capture_output=True,
    )
    return path


def _audio(path: Path, duration: int = 2) -> Path:
    subprocess.run(
        [
            "ffmpeg",
            "-y",
            "-loglevel",
            "error",
            "-f",
            "lavfi",
            "-i",
            f"sine=frequency=440:duration={duration}",
            "-c:a",
            "aac",
            str(path),
        ],
        check=True,
        capture_output=True,
    )
    return path


def _has_subtitles_filter() -> bool:
    try:
        result = subprocess.run(
            ["ffmpeg", "-hide_banner", "-filters"],
            check=True,
            capture_output=True,
            text=True,
        )
        return "subtitles" in result.stdout
    except (subprocess.CalledProcessError, FileNotFoundError, OSError):
        return False


def _subtitles(path: Path) -> Path:
    path.write_text(
        "1\n00:00:00,000 --> 00:00:01,000\nFirst shot\n\n"
        "2\n00:00:01,000 --> 00:00:02,000\nSecond shot\n",
        encoding="utf-8",
    )
    return path


@pytest.mark.skipif(
    not _has_subtitles_filter(),
    reason="this ffmpeg build does not include the subtitles filter (libass)",
)
def test_assembles_two_clips_with_voiceover_and_subtitles(tmp_path: Path) -> None:
    first = _clip(tmp_path / "first.mp4", "black")
    second = _clip(tmp_path / "second.mp4", "white")
    voiceover = _audio(tmp_path / "voiceover.m4a")
    subtitles = _subtitles(tmp_path / "captions.srt")

    result = asyncio.run(
        FfmpegMediaAssembler().compose(
            MediaAssemblyRequest(
                clips=(first, second),
                output_path=tmp_path / "final.mp4",
                voiceover_path=voiceover,
                subtitles_path=subtitles,
            )
        )
    )

    assert result.path.is_file()
    assert len(result.sha256) == 64
    assert result.width == 720
    assert result.height == 1280
    assert result.has_audio is True
    assert result.duration_seconds == pytest.approx(2.0, abs=0.3)


def test_assembles_clips_with_voiceover_only(tmp_path: Path) -> None:
    first = _clip(tmp_path / "first.mp4", "black")
    voiceover = _audio(tmp_path / "voiceover.m4a")

    result = asyncio.run(
        FfmpegMediaAssembler().compose(
            MediaAssemblyRequest(
                clips=(first,),
                output_path=tmp_path / "final.mp4",
                voiceover_path=voiceover,
                width=320,
                height=240,
            )
        )
    )

    assert result.path.is_file()
    assert result.has_audio is True
    assert result.width == 320
    assert result.height == 240
    assert result.duration_seconds == pytest.approx(1.0, abs=0.3)


def test_assembles_silent_clips_without_audio(tmp_path: Path) -> None:
    first = _clip(tmp_path / "first.mp4", "black")
    second = _clip(tmp_path / "second.mp4", "white")

    result = asyncio.run(
        FfmpegMediaAssembler().compose(
            MediaAssemblyRequest(
                clips=(first, second),
                output_path=tmp_path / "final.mp4",
            )
        )
    )

    assert result.path.is_file()
    assert result.has_audio is False
    assert result.duration_seconds == pytest.approx(2.0, abs=0.3)


def test_missing_clip_is_rejected_before_ffmpeg(tmp_path: Path) -> None:
    with pytest.raises(MediaAssemblyError):
        asyncio.run(
            FfmpegMediaAssembler().compose(
                MediaAssemblyRequest(
                    clips=(tmp_path / "missing.mp4",),
                    output_path=tmp_path / "final.mp4",
                )
            )
        )
