"""FFmpeg container tests for B9 multilingual subtitles & AI disclosure metadata/badge.

Per Q-T8 approval: EXACTLY 1 English pixel test (reusing Noto Sans CJK SC) +
1 unsupported-locale fail-closed test. Zero large binaries committed.
"""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest

from app.adapters.media.ffmpeg_assembler import (
    FfmpegMediaAssembler,
    SubtitleFontMissingError,
    verify_subtitle_font_for_locale_sync,
)
from app.ports.media_assembly import MediaAssemblyRequest


def _make_synthetic_clip(target: Path, *, duration: float = 2.0, color: str = "0x1d2d44") -> Path:
    subprocess.run(
        [
            "ffmpeg",
            "-y",
            "-loglevel",
            "error",
            "-f",
            "lavfi",
            "-i",
            f"color=c={color}:s=360x640:r=25:d={duration}",
            "-c:v",
            "libx264",
            "-preset",
            "ultrafast",
            "-pix_fmt",
            "yuv420p",
            str(target),
        ],
        check=True,
    )
    return target


def _extract_subtitle_band_luma_diff(video_no_sub: Path, video_with_sub: Path, work_dir: Path) -> int:
    raw_a = work_dir / "frame_a.raw"
    raw_b = work_dir / "frame_b.raw"
    for src, dst in ((video_no_sub, raw_a), (video_with_sub, raw_b)):
        subprocess.run(
            [
                "ffmpeg",
                "-y",
                "-loglevel",
                "error",
                "-ss",
                "1.0",
                "-i",
                str(src),
                "-frames:v",
                "1",
                "-f",
                "rawvideo",
                "-pix_fmt",
                "gray",
                str(dst),
            ],
            check=True,
        )
    a = raw_a.read_bytes()
    b = raw_b.read_bytes()
    assert len(a) == len(b) and len(a) > 0
    return sum(1 for x, y in zip(a, b, strict=True) if abs(x - y) > 25)


def _probe_format_tags(path: Path) -> str:
    return subprocess.run(
        [
            "ffprobe",
            "-v",
            "error",
            "-show_entries",
            "format_tags=comment,ai_generated",
            "-of",
            "default=noprint_wrappers=1",
            str(path),
        ],
        capture_output=True,
        text=True,
        check=True,
    ).stdout


@pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="ffmpeg not installed on host")
async def test_multishot_english_subtitles_render_visible_pixels(tmp_path: Path) -> None:
    clip = _make_synthetic_clip(tmp_path / "base.mp4")
    srt = tmp_path / "en.srt"
    srt.write_text(
        "1\n00:00:00,000 --> 00:00:02,000\nGentle comfort for sensitive skin\n",
        encoding="utf-8",
    )
    assembler = FfmpegMediaAssembler()

    plain_out = tmp_path / "plain.mp4"
    await assembler.compose(
        MediaAssemblyRequest(
            clips=(clip,),
            output_path=plain_out,
            width=360,
            height=640,
            fps=25,
            clip_durations=(2.0,),
            subtitle_locale="en-US",
        )
    )

    sub_out = tmp_path / "en_sub.mp4"
    await assembler.compose(
        MediaAssemblyRequest(
            clips=(clip,),
            output_path=sub_out,
            width=360,
            height=640,
            fps=25,
            clip_durations=(2.0,),
            subtitles_path=srt,
            subtitle_locale="en-US",
            ai_disclosure_metadata={
                "ai_generated": "true",
                "comment": "ai_generated=true;disclosure_policy=avatar-rights-v1;target_region=US;locale=en-US",
            },
            ai_disclosure_badge_text="AI-generated",
        )
    )
    changed_pixels = _extract_subtitle_band_luma_diff(plain_out, sub_out, tmp_path)
    assert changed_pixels > 200, f"Expected visible EN subtitle + AI badge pixels, got {changed_pixels}"

    import asyncio

    probe_out = await asyncio.to_thread(_probe_format_tags, sub_out)
    assert "ai_generated=true" in probe_out


def test_unsupported_locale_subtitle_font_fails_closed() -> None:
    with pytest.raises(SubtitleFontMissingError) as exc_info:
        verify_subtitle_font_for_locale_sync("ja-JP")
    assert exc_info.value.code == "LOCALE_NOT_SUPPORTED"


@pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="ffmpeg not installed on host")
async def test_w6_i3_tiktok_ass_subtitles_render_without_force_style_override(
    tmp_path: Path,
) -> None:
    """Verify libass respects ASS PlayRes/MarginV=380/outline/highlight without force_style overwrite."""
    from app.domain.video.ass_subtitles import SubtitleCue, render_ass_subtitles
    from app.domain.video.avatar_rights import build_implicit_ai_disclosure_metadata

    clip = _make_synthetic_clip(tmp_path / "base_ass.mp4", duration=2.0, color="0x1d2d44")
    ass_path = tmp_path / "tiktok.ass"
    ass_path.write_text(
        render_ass_subtitles(
            [
                SubtitleCue(
                    start_seconds=0.0,
                    end_seconds=2.0,
                    text="Rapid Wash in 19 minutes",
                    kind="claim",
                    highlight_terms=("Rapid Wash",),
                )
            ],
            locale="en-US",
            platform="tiktok",
        ),
        encoding="utf-8",
    )
    assembler = FfmpegMediaAssembler()
    plain = tmp_path / "plain_ass.mp4"
    out = tmp_path / "burned_ass.mp4"
    await assembler.compose(
        MediaAssemblyRequest(
            clips=(clip,),
            output_path=plain,
            width=360,
            height=640,
            fps=25,
            clip_durations=(2.0,),
            subtitle_locale="en-US",
        )
    )
    ai_meta = build_implicit_ai_disclosure_metadata(locale="en-US", target_region="US")
    await assembler.compose(
        MediaAssemblyRequest(
            clips=(clip,),
            output_path=out,
            width=360,
            height=640,
            fps=25,
            clip_durations=(2.0,),
            subtitles_path=ass_path,
            subtitle_locale="en-US",
            ai_disclosure_metadata=ai_meta,
        )
    )

    # Locate changed rows on the 360x640 output: MarginV=380 on 1920px maps to ~127px from bottom (rows ~470..520),
    # NOT ~18/288*640 (~40px from bottom, rows ~580..605) which would happen if force_style overrode ASS!
    raw_a = tmp_path / "ass_a.raw"
    raw_b = tmp_path / "ass_b.raw"
    import asyncio

    def _dump_raw(src: Path, dst: Path) -> None:
        subprocess.run(
            [
                "ffmpeg",
                "-y",
                "-loglevel",
                "error",
                "-ss",
                "1.0",
                "-i",
                str(src),
                "-frames:v",
                "1",
                "-f",
                "rawvideo",
                "-pix_fmt",
                "gray",
                str(dst),
            ],
            check=True,
        )

    for src, dst in ((plain, raw_a), (out, raw_b)):
        await asyncio.to_thread(_dump_raw, src, dst)
    a = raw_a.read_bytes()
    b = raw_b.read_bytes()
    changed_rows = [
        y
        for y in range(640)
        if any(abs(a[y * 360 + x] - b[y * 360 + x]) > 25 for x in range(360))
    ]
    assert len(changed_rows) >= 8, f"Expected visible ASS text rows, got {changed_rows}"
    avg_y = sum(changed_rows) / len(changed_rows)
    assert 400 <= avg_y <= 545, (
        f"ASS MarginV=380 should place text in lower-third (~470-515px on 640p), got avg_y={avg_y:.1f}"
    )

    tags = await asyncio.to_thread(_probe_format_tags, out)
    assert "ai_generated=true" in tags
