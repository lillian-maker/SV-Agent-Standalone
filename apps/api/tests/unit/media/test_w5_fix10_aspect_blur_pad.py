"""W5-FIX10 unit tests: auto blur_pad when assembling opposite-orientation clips (no ffmpeg needed)."""

from __future__ import annotations

from pathlib import Path

import pytest

from app.adapters.media.ffmpeg_assembler import FfmpegMediaAssembler
from app.ports.media_assembly import MediaAssemblyRequest
from app.ports.media_intake import DownloadedMedia, MediaProbeResult


class _MapProbe:
    def __init__(self, by_name: dict[str, MediaProbeResult]) -> None:
        self._by_name = by_name

    async def probe(self, media: DownloadedMedia) -> MediaProbeResult:
        return self._by_name[media.path.name]

    async def probe_audio(self, media: DownloadedMedia) -> MediaProbeResult:
        return self._by_name[media.path.name]


def _extract_vf(args: list[str]) -> str:
    idx = args.index("-vf")
    return args[idx + 1]


def test_resolve_clip_fit_mode_matrix() -> None:
    from app.domain.video.aspect_ratio import resolve_clip_fit_mode

    cases = [
        ("pad", 1280, 720, 720, 1280, "blur_pad"),
        ("pad", 720, 1280, 1280, 720, "blur_pad"),
        ("pad", 768, 1344, 720, 1280, "pad"),
        ("pad", 1280, 720, 1920, 1080, "pad"),
        ("pad", 1024, 1024, 720, 1280, "pad"),
        ("pad", 1280, 720, 720, 720, "pad"),
        ("crop", 360, 640, 1280, 720, "crop"),
        ("blur_pad", 720, 1280, 720, 1280, "blur_pad"),
        ("pad", None, None, 720, 1280, "pad"),
    ]
    for requested, src_w, src_h, tgt_w, tgt_h, expected in cases:
        actual = resolve_clip_fit_mode(
            requested_fit_mode=requested,  # type: ignore[arg-type]
            source_width=src_w,
            source_height=src_h,
            target_width=tgt_w,
            target_height=tgt_h,
        )
        assert actual == expected, (
            f"({requested}, {src_w}x{src_h} -> {tgt_w}x{tgt_h}): expected {expected}, got {actual}"
        )


async def test_assembler_uses_blur_pad_for_landscape_clip_in_portrait_project(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    clip = tmp_path / "shot1.mp4"
    clip.write_bytes(b"fake")
    work_dir = tmp_path / "work"
    work_dir.mkdir()

    probe = _MapProbe(
        {
            "shot1.mp4": MediaProbeResult(
                duration_seconds=5.0,
                width=1280,
                height=720,
                video_codec="h264",
                has_audio=False,
            )
        }
    )
    assembler = FfmpegMediaAssembler(probe=probe)
    recorded_vfs: list[str] = []

    async def fake_run(args: list[str], *, cwd: Path | None = None) -> None:
        del cwd
        recorded_vfs.append(_extract_vf(args))
        Path(args[-1]).write_bytes(b"norm")

    monkeypatch.setattr(assembler, "_run", fake_run)

    await assembler._normalize_clips(
        MediaAssemblyRequest(
            clips=(clip,),
            output_path=tmp_path / "out.mp4",
            width=720,
            height=1280,
            fps=30,
        ),
        work_dir,
    )

    assert len(recorded_vfs) == 1
    vf = recorded_vfs[0]
    assert "split=2[bg][fg]" in vf
    assert "gblur=sigma=20" in vf
    assert "overlay=(W-w)/2:(H-h)/2,setsar=1" in vf
    assert "pad=720:1280" not in vf


async def test_assembler_per_clip_mixed_orientations_and_square_keep_pad_where_appropriate(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    portrait = tmp_path / "portrait.mp4"
    landscape = tmp_path / "landscape.mp4"
    square = tmp_path / "square.mp4"
    for p in (portrait, landscape, square):
        p.write_bytes(b"fake")
    work_dir = tmp_path / "work"
    work_dir.mkdir()

    probe = _MapProbe(
        {
            "portrait.mp4": MediaProbeResult(5.0, 720, 1280, "h264", False),
            "landscape.mp4": MediaProbeResult(5.0, 1280, 720, "h264", False),
            "square.mp4": MediaProbeResult(5.0, 1024, 1024, "h264", False),
        }
    )
    assembler = FfmpegMediaAssembler(probe=probe)
    recorded_vfs: list[str] = []

    async def fake_run(args: list[str], *, cwd: Path | None = None) -> None:
        del cwd
        recorded_vfs.append(_extract_vf(args))
        Path(args[-1]).write_bytes(b"norm")

    monkeypatch.setattr(assembler, "_run", fake_run)

    await assembler._normalize_clips(
        MediaAssemblyRequest(
            clips=(portrait, landscape, square),
            output_path=tmp_path / "out.mp4",
            width=720,
            height=1280,
            fps=30,
        ),
        work_dir,
    )

    assert len(recorded_vfs) == 3
    # clip 0: portrait -> portrait stays pad
    assert "pad=720:1280" in recorded_vfs[0]
    assert "gblur" not in recorded_vfs[0]
    # clip 1: landscape -> portrait upgrades to blur_pad
    assert "split=2[bg][fg]" in recorded_vfs[1]
    assert "gblur=sigma=20" in recorded_vfs[1]
    assert "pad=720:1280" not in recorded_vfs[1]
    # clip 2: square -> portrait stays pad
    assert "pad=720:1280" in recorded_vfs[2]
    assert "gblur" not in recorded_vfs[2]


async def test_assembler_preserves_explicit_crop_on_opposite_orientation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    clip = tmp_path / "vert.mp4"
    clip.write_bytes(b"fake")
    work_dir = tmp_path / "work"
    work_dir.mkdir()

    probe = _MapProbe({"vert.mp4": MediaProbeResult(5.0, 360, 640, "h264", False)})
    assembler = FfmpegMediaAssembler(probe=probe)
    recorded_vfs: list[str] = []

    async def fake_run(args: list[str], *, cwd: Path | None = None) -> None:
        del cwd
        recorded_vfs.append(_extract_vf(args))
        Path(args[-1]).write_bytes(b"norm")

    monkeypatch.setattr(assembler, "_run", fake_run)

    await assembler._normalize_clips(
        MediaAssemblyRequest(
            clips=(clip,),
            output_path=tmp_path / "out.mp4",
            width=1280,
            height=720,
            fps=30,
            fit_mode="crop",
            crop_anchor="top",
        ),
        work_dir,
    )

    assert len(recorded_vfs) == 1
    assert "crop=1280:720:(iw-ow)/2:0,setsar=1" in recorded_vfs[0]
    assert "gblur" not in recorded_vfs[0]
