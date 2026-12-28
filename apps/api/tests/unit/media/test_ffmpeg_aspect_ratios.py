"""Real FFmpeg multi-aspect-ratio and crop-anchor reframe tests (B8 / AD-11)."""

from __future__ import annotations

import asyncio
import shutil
import subprocess
from pathlib import Path

import pytest

from app.adapters.media.ffmpeg_assembler import FfmpegMediaAssembler
from app.adapters.media.ffprobe import FfprobeMediaProbe
from app.domain.video.aspect_ratio import resolve_output_dimensions
from app.ports.media_assembly import MediaAssemblyRequest
from app.ports.media_intake import DownloadedMedia

pytestmark = pytest.mark.skipif(
    shutil.which("ffmpeg") is None or shutil.which("ffprobe") is None,
    reason="ffmpeg and ffprobe are required for multi-aspect-ratio tests",
)


def _banded_vertical_clip(path: Path, *, width: int = 360, height: int = 640, duration: float = 1.5) -> Path:
    """Create a clip with red top third, green middle third, blue bottom third."""
    band_h = height // 3
    subprocess.run(
        [
            "ffmpeg",
            "-y",
            "-loglevel",
            "error",
            "-f",
            "lavfi",
            "-i",
            f"color=c=red:s={width}x{band_h}:d={duration}:r=24",
            "-f",
            "lavfi",
            "-i",
            f"color=c=green:s={width}x{band_h}:d={duration}:r=24",
            "-f",
            "lavfi",
            "-i",
            f"color=c=blue:s={width}x{height - 2 * band_h}:d={duration}:r=24",
            "-filter_complex",
            "[0:v][1:v][2:v]vstack=inputs=3[v]",
            "-map",
            "[v]",
            "-an",
            "-c:v",
            "libx264",
            "-pix_fmt",
            "yuv420p",
            str(path),
        ],
        check=True,
        capture_output=True,
    )
    return path


def _avg_rgb(video_path: Path, at_seconds: float = 0.5) -> tuple[float, float, float]:
    raw = subprocess.run(
        [
            "ffmpeg",
            "-loglevel",
            "error",
            "-ss",
            f"{at_seconds:.3f}",
            "-i",
            str(video_path),
            "-frames:v",
            "1",
            "-f",
            "rawvideo",
            "-pix_fmt",
            "rgb24",
            "pipe:1",
        ],
        check=True,
        capture_output=True,
    ).stdout
    pixel_count = len(raw) // 3
    assert pixel_count > 0
    return (
        sum(raw[0::3]) / pixel_count,
        sum(raw[1::3]) / pixel_count,
        sum(raw[2::3]) / pixel_count,
    )


def _probe_dims(path: Path) -> tuple[int, int]:
    media = asyncio.run(
        FfprobeMediaProbe().probe(
            DownloadedMedia(path=path, sha256="", size_bytes=0, mime_type="video/mp4")
        )
    )
    assert media.width is not None and media.height is not None
    return media.width, media.height


def test_aspect_ratio_9_16_16_9_1_1_real_dimensions(tmp_path: Path) -> None:
    """Resolve and render real 9:16, 16:9, and 1:1 MP4 files matching exact target dimensions."""
    src = _banded_vertical_clip(tmp_path / "src.mp4", width=360, height=640, duration=1.0)
    assembler = FfmpegMediaAssembler()

    expected_by_ratio = {
        "9:16": (720, 1280),
        "16:9": (1280, 720),
        "1:1": (720, 720),
    }
    for ratio, (exp_w, exp_h) in expected_by_ratio.items():
        w, h = resolve_output_dimensions({"aspect_ratio": ratio})
        assert (w, h) == (exp_w, exp_h)
        out = tmp_path / f"out_{ratio.replace(':', 'x')}.mp4"
        asyncio.run(
            assembler.compose(
                MediaAssemblyRequest(
                    clips=(src,),
                    output_path=out,
                    width=w,
                    height=h,
                    fps=24,
                    fit_mode="pad",
                )
            )
        )
        assert out.is_file()
        assert _probe_dims(out) == (exp_w, exp_h)


def test_crop_reframe_anchors_center_top_bottom_and_reburns_subtitles(tmp_path: Path) -> None:
    """Crop-reframe raw clips with distinct top/center/bottom anchors and re-burn SRT subtitles."""
    src = _banded_vertical_clip(tmp_path / "banded.mp4", width=360, height=640, duration=1.5)
    srt = tmp_path / "captions.srt"
    srt.write_text("1\n00:00:00,000 --> 00:00:01,500\n多尺寸重排测试字幕\n", encoding="utf-8")
    assembler = FfmpegMediaAssembler()

    avgs: dict[str, tuple[float, float, float]] = {}
    for anchor in ("top", "center", "bottom"):
        out = tmp_path / f"crop_16x9_{anchor}.mp4"
        asyncio.run(
            assembler.compose(
                MediaAssemblyRequest(
                    clips=(src,),
                    output_path=out,
                    width=1280,
                    height=720,
                    fps=24,
                    subtitles_path=srt,
                    fit_mode="crop",
                    crop_anchor=anchor,  # type: ignore[arg-type]
                )
            )
        )
        assert out.is_file()
        assert _probe_dims(out) == (1280, 720)
        avgs[anchor] = _avg_rgb(out, at_seconds=0.5)

    # Top band is red-dominant, center band is green-dominant, bottom band is blue-dominant.
    assert avgs["top"][0] > avgs["top"][1] and avgs["top"][0] > avgs["top"][2]
    assert avgs["center"][1] > avgs["center"][0] and avgs["center"][1] > avgs["center"][2]
    assert avgs["bottom"][2] > avgs["bottom"][0] and avgs["bottom"][2] > avgs["bottom"][1]
