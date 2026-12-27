import sys
from pathlib import Path

import pytest

from app.adapters.media._subprocess import MediaSubprocessTimeout, run_media_subprocess
from app.adapters.media.ffmpeg_assembler import (
    FfmpegMediaAssembler,
    SubtitleFontMissingError,
)
from app.adapters.media.magic import (
    sniff_video_container,
    validate_video_dimensions,
    validate_video_magic,
)
from app.ports.media_assembly import MediaAssemblyError, MediaAssemblyRequest

VALID_MP4_HEADER = b"\x00\x00\x00\x18ftypisom\x00\x00\x02\x00isomiso2"
VALID_WEBM_HEADER = b"\x1a\x45\xdf\xa3\x9f\x42\x86\x81\x01"
HLS_PLAYLIST = b"#EXTM3U\n#EXT-X-VERSION:3\n#EXTINF:10.0,\nhttp://127.0.0.1:9999/secret.ts\n"


def test_magic_sniffing_accepts_valid_containers_and_rejects_hls() -> None:
    assert sniff_video_container(VALID_MP4_HEADER) == "isobmff"
    assert sniff_video_container(VALID_WEBM_HEADER) == "ebml"
    assert sniff_video_container(HLS_PLAYLIST) is None
    validate_video_magic(".mp4", VALID_MP4_HEADER)
    validate_video_magic(".mov", VALID_MP4_HEADER)
    validate_video_magic(".m4v", VALID_MP4_HEADER)
    validate_video_magic(".webm", VALID_WEBM_HEADER)

    with pytest.raises(ValueError):
        validate_video_magic(".mp4", HLS_PLAYLIST)
    with pytest.raises(ValueError):
        validate_video_magic(".mp4", VALID_WEBM_HEADER)
    with pytest.raises(ValueError):
        validate_video_magic(".webm", VALID_MP4_HEADER)


def test_dimension_and_fps_bounds_reject_excessive_values() -> None:
    validate_video_dimensions(width=1080, height=1920, fps=30.0)
    with pytest.raises(ValueError):
        validate_video_dimensions(width=4097, height=1080)
    with pytest.raises(ValueError):
        validate_video_dimensions(width=1080, height=4097)
    with pytest.raises(ValueError):
        validate_video_dimensions(width=1080, height=1080, fps=121.0)


def test_assembler_rejects_unlisted_subtitle_suffix_and_oversized_dims(tmp_path: Path) -> None:
    clip = tmp_path / "clip.mp4"
    clip.write_bytes(VALID_MP4_HEADER)
    evil_sub = tmp_path / "captions.txt"
    evil_sub.write_text("evil", encoding="utf-8")

    with pytest.raises(MediaAssemblyError, match="subtitle format"):
        FfmpegMediaAssembler()._validate(
            MediaAssemblyRequest(
                clips=(clip,),
                output_path=tmp_path / "out.mp4",
                subtitles_path=evil_sub,
            )
        )

    with pytest.raises(MediaAssemblyError, match="dimensions or frame rate"):
        FfmpegMediaAssembler()._validate(
            MediaAssemblyRequest(
                clips=(clip,),
                output_path=tmp_path / "out.mp4",
                width=8192,
                height=1080,
            )
        )


def _count_matching_processes(marker: str) -> int:
    proc = Path("/proc")
    if not proc.is_dir():
        return 0
    count = 0
    for entry in proc.iterdir():
        if not entry.name.isdigit():
            continue
        try:
            cmdline = (entry / "cmdline").read_text(encoding="utf-8", errors="ignore")
        except OSError:
            continue
        if marker in cmdline and "pytest" not in cmdline:
            count += 1
    return count


async def test_run_media_subprocess_kills_and_reaps_on_timeout() -> None:
    marker = "sv-agent-timeout-reap-probe"
    with pytest.raises(MediaSubprocessTimeout):
        await run_media_subprocess(
            sys.executable,
            ["-c", f"import time; x='{marker}'; time.sleep(30)"],
            timeout_seconds=0.2,
        )
    assert _count_matching_processes(marker) == 0


async def test_assembler_fails_closed_before_ffmpeg_when_subtitle_font_missing(
    tmp_path: Path,
) -> None:
    clip = tmp_path / "clip.mp4"
    clip.write_bytes(VALID_MP4_HEADER)
    sub = tmp_path / "captions.srt"
    sub.write_text("1\n00:00:00,000 --> 00:00:01,000\n中文字幕\n", encoding="utf-8")
    out = tmp_path / "should_not_exist.mp4"

    assembler = FfmpegMediaAssembler(
        ffmpeg_path="/nonexistent/ffmpeg-must-not-run",
        fc_list_path="/nonexistent/fc-list",
    )
    with pytest.raises(SubtitleFontMissingError) as exc_info:
        await assembler.compose(
            MediaAssemblyRequest(
                clips=(clip,),
                output_path=out,
                subtitles_path=sub,
            )
        )
    assert exc_info.value.code == "MEDIA_ASSEMBLY_ERROR"
    assert not out.exists()
