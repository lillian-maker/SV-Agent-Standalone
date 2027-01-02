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


def _extract_rgb_frame(video_path: Path, width: int, height: int, at_seconds: float = 0.5) -> bytes:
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
    assert len(raw) == width * height * 3
    return raw


def _pixel(frame: bytes, width: int, x: int, y: int) -> tuple[int, int, int]:
    idx = (y * width + x) * 3
    return frame[idx], frame[idx + 1], frame[idx + 2]


def _subtitle_vertical_span(
    no_sub_frame: bytes,
    with_sub_frame: bytes,
    *,
    width: int,
    height: int,
) -> int:
    diff_rows: list[int] = []
    start_y = int(height * 0.55)
    for y in range(start_y, height):
        row_has_diff = False
        for x in range(0, width, 2):
            r0, g0, b0 = _pixel(no_sub_frame, width, x, y)
            r1, g1, b1 = _pixel(with_sub_frame, width, x, y)
            if abs(r1 - r0) + abs(g1 - g0) + abs(b1 - b0) > 60:
                row_has_diff = True
                break
        if row_has_diff:
            diff_rows.append(y)
    assert diff_rows, "Expected visible subtitle pixels in lower frame"
    return diff_rows[-1] - diff_rows[0] + 1


def test_blur_pad_vertical_to_horizontal_preserves_edges_and_subtitle_ratio(tmp_path: Path) -> None:
    """W5-FIX8 Item 3: 9:16 -> 16:9 blur_pad keeps top red & bottom blue bands and preserves subtitle height ratio."""
    src = _banded_vertical_clip(tmp_path / "banded_9x16.mp4", width=360, height=640, duration=1.5)
    srt = tmp_path / "zh_caption.srt"
    srt.write_text("1\n00:00:00,000 --> 00:00:01,500\n12小时长效保温保冷\n", encoding="utf-8")
    assembler = FfmpegMediaAssembler()

    out_16x9_nosub = tmp_path / "blur_16x9_nosub.mp4"
    out_16x9_sub = tmp_path / "blur_16x9_sub.mp4"
    out_9x16_nosub = tmp_path / "ref_9x16_nosub.mp4"
    out_9x16_sub = tmp_path / "ref_9x16_sub.mp4"

    asyncio.run(
        assembler.compose(
            MediaAssemblyRequest(
                clips=(src,),
                output_path=out_16x9_nosub,
                width=1280,
                height=720,
                fps=24,
                fit_mode="blur_pad",  # type: ignore[arg-type]
            )
        )
    )
    asyncio.run(
        assembler.compose(
            MediaAssemblyRequest(
                clips=(src,),
                output_path=out_16x9_sub,
                width=1280,
                height=720,
                fps=24,
                subtitles_path=srt,
                fit_mode="blur_pad",  # type: ignore[arg-type]
            )
        )
    )
    asyncio.run(
        assembler.compose(
            MediaAssemblyRequest(
                clips=(src,),
                output_path=out_9x16_nosub,
                width=720,
                height=1280,
                fps=24,
                fit_mode="pad",
            )
        )
    )
    asyncio.run(
        assembler.compose(
            MediaAssemblyRequest(
                clips=(src,),
                output_path=out_9x16_sub,
                width=720,
                height=1280,
                fps=24,
                subtitles_path=srt,
                fit_mode="pad",
            )
        )
    )

    assert _probe_dims(out_16x9_nosub) == (1280, 720)
    assert _probe_dims(out_16x9_sub) == (1280, 720)

    f16_no = _extract_rgb_frame(out_16x9_nosub, 1280, 720, 0.5)
    f16_sub = _extract_rgb_frame(out_16x9_sub, 1280, 720, 0.5)
    f9_no = _extract_rgb_frame(out_9x16_nosub, 720, 1280, 0.5)
    f9_sub = _extract_rgb_frame(out_9x16_sub, 720, 1280, 0.5)

    # Top center must keep red edge band; bottom center must keep blue edge band.
    top_r, top_g, top_b = _pixel(f16_no, 1280, 640, 20)
    bot_r, bot_g, bot_b = _pixel(f16_no, 1280, 640, 700)
    assert top_r > top_g + 40 and top_r > top_b + 40, f"Top red band missing: {(top_r, top_g, top_b)}"
    assert bot_b > bot_r + 40 and bot_b > bot_g + 40, f"Bottom blue band missing: {(bot_r, bot_g, bot_b)}"

    # Left/right margins must show non-black blurred fill from the source frame.
    left_r, left_g, left_b = _pixel(f16_no, 1280, 40, 360)
    right_r, right_g, right_b = _pixel(f16_no, 1280, 1240, 360)
    assert max(left_r, left_g, left_b) > 20, f"Left blur fill unexpectedly black: {(left_r, left_g, left_b)}"
    assert max(right_r, right_g, right_b) > 20, f"Right blur fill unexpectedly black: {(right_r, right_g, right_b)}"

    # Subtitle height ratio relative to frame height must not noticeably shrink in 16:9.
    sub_h_16 = _subtitle_vertical_span(f16_no, f16_sub, width=1280, height=720)
    sub_h_9 = _subtitle_vertical_span(f9_no, f9_sub, width=720, height=1280)
    assert (sub_h_16 / 720.0) >= 0.85 * (sub_h_9 / 1280.0), (
        f"Subtitle shrank too much: 16:9={sub_h_16}/720 ({sub_h_16/720:.4f}) "
        f"vs 9:16={sub_h_9}/1280 ({sub_h_9/1280:.4f})"
    )


def _banded_horizontal_clip(
    path: Path, *, width: int = 1280, height: int = 720, duration: float = 1.5
) -> Path:
    """Create a landscape clip with bright red top, green middle, and blue bottom bands."""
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


def test_default_pad_auto_blur_pads_landscape_clip_in_portrait_project_with_subtitles(
    tmp_path: Path,
) -> None:
    """W5-FIX10: default fit_mode='pad' auto-selects blur_pad for 16:9 clip in 9:16 canvas."""
    src = _banded_horizontal_clip(tmp_path / "landscape_16x9.mp4", width=1280, height=720, duration=1.5)
    srt = tmp_path / "zh_caption.srt"
    srt.write_text("1\n00:00:00,000 --> 00:00:01,500\n纯钛双层真空结构\n", encoding="utf-8")
    assembler = FfmpegMediaAssembler()

    out_nosub = tmp_path / "auto_blur_9x16_nosub.mp4"
    out_sub = tmp_path / "auto_blur_9x16_sub.mp4"

    asyncio.run(
        assembler.compose(
            MediaAssemblyRequest(
                clips=(src,),
                output_path=out_nosub,
                width=720,
                height=1280,
                fps=24,
            )
        )
    )
    asyncio.run(
        assembler.compose(
            MediaAssemblyRequest(
                clips=(src,),
                output_path=out_sub,
                width=720,
                height=1280,
                fps=24,
                subtitles_path=srt,
            )
        )
    )

    assert _probe_dims(out_nosub) == (720, 1280)
    assert _probe_dims(out_sub) == (720, 1280)

    f_no = _extract_rgb_frame(out_nosub, 720, 1280, 0.5)
    f_sub = _extract_rgb_frame(out_sub, 720, 1280, 0.5)

    # Top and bottom bars must contain blurred non-black source pixels rather than black letterbox bars.
    top_r, top_g, top_b = _pixel(f_no, 720, 360, 40)
    bot_r, bot_g, bot_b = _pixel(f_no, 720, 360, 1240)
    assert max(top_r, top_g, top_b) > 20, f"Top letterbox unexpectedly black: {(top_r, top_g, top_b)}"
    assert max(bot_r, bot_g, bot_b) > 20, f"Bottom letterbox unexpectedly black: {(bot_r, bot_g, bot_b)}"

    # Subtitle remains rendered in the lower portion of the frame.
    assert _subtitle_vertical_span(f_no, f_sub, width=720, height=1280) > 10


def test_w6_i2_t6_local_ffmpeg_endcard_zero_outbound_renders_valid_mp4(
    tmp_path: Path,
) -> None:
    """W6-I2: T6 local FFmpeg endcard renders real 9:16 MP4 with zero outbound video calls."""
    import base64
    import hashlib
    from dataclasses import dataclass
    from datetime import UTC, datetime
    from typing import Any
    from uuid import uuid4

    from app.adapters.media.ffmpeg_endcard import FfmpegEndcardRenderer
    from app.application.video_shot_executor import VideoShotExecutor
    from app.domain.video.asset_hygiene import AssetHygieneGrade, make_synthetic_png
    from app.domain.video.budget import BudgetLimits
    from app.domain.video.consistency import ShotExecutionClass
    from app.domain.video.projects import FactBindingMode, VideoProject
    from app.domain.video.scenes import SceneKey
    from app.domain.video.shots import ShotStatus, TransitionType, VideoShot, VideoShotVersion

    clean_png = make_synthetic_png(
        360,
        640,
        bg_rgb=(250, 248, 245),
        rects=((100, 180, 160, 280, (120, 150, 130)),),
    )
    clean_sha = hashlib.sha256(clean_png).hexdigest()
    data_uri = "data:image/png;base64," + base64.b64encode(clean_png).decode("ascii")

    class _BlockingVideoProvider:
        provider_label = "tokenhub"

        async def submit(self, request: Any) -> Any:
            raise AssertionError(f"Outbound video provider call forbidden for T6: {request}")

        async def get_status(self, submission: Any) -> Any:
            raise AssertionError(f"Outbound video status call forbidden for T6: {submission}")

    class _BlockingJournal:
        def __init__(self) -> None:
            self.events: list[dict[str, Any]] = []

        async def reserve_video_submit(self, *args: Any, **kwargs: Any) -> Any:
            raise AssertionError("Paid video reserve forbidden for T6 local endcard!")

        async def record_provider_completed(
            self, project_id: Any, step_key: str, payload: dict[str, Any]
        ) -> None:
            del project_id, step_key
            self.events.append(payload)

    @dataclass
    class _Ctx:
        async def __aenter__(self) -> Any:
            return self

        async def __aexit__(self, *_: object) -> None:
            return None

        def begin(self) -> _Ctx:
            return self

    journal = _BlockingJournal()
    executor = VideoShotExecutor(
        session_factory=lambda: _Ctx(),  # type: ignore[arg-type]
        video_provider=_BlockingVideoProvider(),  # type: ignore[arg-type]
        intake=object(),  # type: ignore[arg-type]
        probe=object(),  # type: ignore[arg-type]
        assembler=object(),  # type: ignore[arg-type]
        journal=journal,  # type: ignore[arg-type]
        output_root=tmp_path,
        endcard_renderer=FfmpegEndcardRenderer(),
    )
    now = datetime.now(UTC)
    shot_id = uuid4()
    project = VideoProject.create(
        scene=SceneKey.S1_PRODUCT_DIRECT,
        title="Momcozy T6 Real FFmpeg",
        brief={
            "product_name": "Momcozy KleanPal Pro",
            "selling_points": ["wash and dry"],
            "usage_scene": "kitchen",
            "tone": "warm",
            "aspect_ratio": "9:16",
            "duration_seconds": 15,
            "product_image_hygiene": [
                {
                    "original_sha256": "1" * 64,
                    "cleaned_sha256": clean_sha,
                    "grade": AssetHygieneGrade.CLEANABLE_HERO.value,
                    "cleaned_image_url": data_uri,
                    "claim_free_attested_by": "qa-reviewer",
                    "claim_free_attested_at": "2027-01-02T12:00:00+00:00",
                }
            ],
            "shot_routing_metadata": {
                str(shot_id): {
                    "execution_class": ShotExecutionClass.T6_STATIC_ENDCARD_PACKSHOT.value,
                    "camera": "gentle 4% push-in",
                    "endcard_headline": "Momcozy KleanPal Pro",
                    "endcard_cta": "Tap below to shop",
                }
            },
        },
        now=now,
        fact_binding_mode=FactBindingMode.EXEMPT,
    )
    shot = VideoShot(
        id=shot_id,
        project_id=project.id,
        position=4,
        visual_prompt="Static endcard",
        voiceover_text="",
        caption_text="",
        duration_seconds=4,
        transition_type=TransitionType.NONE,
        transition_duration_seconds=0.0,
        bound_fact_ids=(),
        status=ShotStatus.PENDING,
        current_version_id=None,
        current_version_number=1,
        invalidated_downstream=False,
        created_at=now,
        updated_at=now,
    )
    version = VideoShotVersion(
        id=uuid4(),
        shot_id=shot.id,
        project_id=project.id,
        version_number=1,
        status=ShotStatus.GENERATING,
        prompt_snapshot="Static endcard",
        voiceover_snapshot="",
        caption_snapshot="",
        duration_seconds=4,
        requested_provider_duration_seconds=None,
        bound_fact_ids_snapshot=(),
        model="kling-video-v4",
        resolution="720p",
        aspect_ratio="9:16",
        seed=None,
        consistency_mode="local_ffmpeg",
        degraded_fields=(),
        input_digest="a" * 64,
        idempotency_key="t6-real-ffmpeg-v1",
        keyframe_storage_path=None,
        keyframe_sha256=None,
        clip_storage_path=None,
        clip_sha256=None,
        clip_duration_seconds=None,
        tts_storage_path=None,
        tts_sha256=None,
        tts_duration_seconds=None,
        credits_reserved=0,
        credits_settled=0,
        credits_released=0,
        error_code=None,
        error_detail=None,
        regenerate_reason=None,
        created_at=now,
        updated_at=now,
    )
    shot_dir = tmp_path / "shots" / str(shot.id) / "v1"
    shot_dir.mkdir(parents=True, exist_ok=True)
    result = asyncio.run(
        executor._execute_shot_video(
            project=project,
            shot=shot,
            version=version,
            model_id="kling-video-v4",
            resolution="720p",
            aspect_ratio="9:16",
            limits=BudgetLimits(),
            shot_dir=shot_dir,
        )
    )
    assert result is not None
    assert result["consistency_mode"] == "local_ffmpeg"
    assert result["credits_settled"] == 0
    out_mp4 = tmp_path / result["storage_path"]
    assert out_mp4.is_file() and out_mp4.stat().st_size > 1000
    assert _probe_dims(out_mp4) == (720, 1280)
    assert result["duration_seconds"] == pytest.approx(4.0, abs=0.25)
    f_start = _extract_rgb_frame(out_mp4, 720, 1280, 0.2)
    f_end = _extract_rgb_frame(out_mp4, 720, 1280, 3.6)
    assert f_start != f_end, "Expected subtle zoompan motion between start and end frames"
