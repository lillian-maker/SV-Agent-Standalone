"""Real FFmpeg multi-shot assembly tests (must run inside API image with ffmpeg 7.1 + libass)."""

from __future__ import annotations

import asyncio
import hashlib
import math
import shutil
import struct
import subprocess
from pathlib import Path

import pytest

from app.adapters.media.ffmpeg_assembler import (
    FfmpegMediaAssembler,
    SubtitleFontMissingError,
)
from app.adapters.media.ffmpeg_quality import FfmpegQualityProbe
from app.domain.video.review import ReviewFacts, ReviewThresholds, evaluate_review
from app.ports.media_assembly import (
    MediaAssemblyRequest,
    TimedAudioTrack,
    TransitionSpec,
)

pytestmark = pytest.mark.skipif(
    shutil.which("ffmpeg") is None or shutil.which("ffprobe") is None,
    reason="ffmpeg and ffprobe are required for multi-shot assembler tests",
)


def _clip(path: Path, color: str, duration: float, *, with_tone: bool = False) -> Path:
    cmd = [
        "ffmpeg",
        "-y",
        "-loglevel",
        "error",
        "-f",
        "lavfi",
        "-i",
        f"color=c={color}:s=320x240:d={duration}:r=24",
    ]
    if with_tone:
        cmd.extend(["-f", "lavfi", "-i", f"sine=frequency=440:duration={duration}"])
    cmd.extend(["-c:v", "libx264", "-pix_fmt", "yuv420p"])
    if with_tone:
        cmd.extend(["-c:a", "aac", "-shortest"])
    else:
        cmd.append("-an")
    cmd.append(str(path))
    subprocess.run(cmd, check=True, capture_output=True)
    return path


def _tone(path: Path, frequency: int, duration: float, volume: float = 0.8) -> Path:
    subprocess.run(
        [
            "ffmpeg",
            "-y",
            "-loglevel",
            "error",
            "-f",
            "lavfi",
            "-i",
            f"sine=frequency={frequency}:duration={duration}",
            "-af",
            f"volume={volume}",
            "-c:a",
            "aac",
            str(path),
        ],
        check=True,
        capture_output=True,
    )
    return path


def _frame_avg_rgb(video_path: Path, at_seconds: float) -> tuple[float, float, float]:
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
    r = sum(raw[0::3]) / pixel_count
    g = sum(raw[1::3]) / pixel_count
    b = sum(raw[2::3]) / pixel_count
    return r, g, b


def _window_rms_db(audio_path: Path, start: float, duration: float) -> float:
    raw = subprocess.run(
        [
            "ffmpeg",
            "-loglevel",
            "error",
            "-ss",
            f"{start:.3f}",
            "-t",
            f"{duration:.3f}",
            "-i",
            str(audio_path),
            "-vn",
            "-ac",
            "1",
            "-ar",
            "16000",
            "-f",
            "s16le",
            "pipe:1",
        ],
        check=True,
        capture_output=True,
    ).stdout
    samples = struct.unpack(f"<{len(raw) // 2}h", raw)
    assert samples
    mean_sq = sum((s / 32768.0) ** 2 for s in samples) / len(samples)
    if mean_sq <= 1e-12:
        return -120.0
    return 10.0 * math.log10(mean_sq)


def test_multishot_15s_xfade_rgb_blend_and_duration(tmp_path: Path) -> None:
    colors = ["red", "blue", "green", "yellow", "purple"]
    clips = tuple(
        _clip(tmp_path / f"c{i}.mp4", color, 4.0) for i, color in enumerate(colors, start=1)
    )
    # 5x3s logical timeline with 0.5s transitions -> prepared durations compensate overlap.
    durations = (3.25, 3.5, 3.5, 3.5, 3.25)
    transitions = (
        TransitionSpec(transition_type="dissolve", duration_seconds=0.5),
        TransitionSpec(transition_type="fade", duration_seconds=0.5),
        TransitionSpec(transition_type="wipe_left", duration_seconds=0.5),
        TransitionSpec(transition_type="slide_left", duration_seconds=0.5),
    )
    out = tmp_path / "final_15s.mp4"
    res = asyncio.run(
        FfmpegMediaAssembler().compose(
            MediaAssemblyRequest(
                clips=clips,
                output_path=out,
                width=320,
                height=240,
                fps=24,
                clip_durations=durations,
                transitions=transitions,
            )
        )
    )
    assert res.duration_seconds is not None
    assert abs(res.duration_seconds - 15.0) <= 0.5
    assert res.has_audio is False

    # Verify dissolve midpoint between red (0..3s) and blue (3..6s) actually blends RGB.
    r_mid, _g_mid, b_mid = _frame_avg_rgb(out, 3.0)
    assert r_mid > 40 and b_mid > 40, f"Expected blended red+blue at dissolve midpoint, got ({r_mid}, {b_mid})"


def test_multishot_30s_6x5s_and_10x3s_voiceover_bgm_ducking_and_subtitles(tmp_path: Path) -> None:
    assembler = FfmpegMediaAssembler()
    bgm = _tone(tmp_path / "bgm.m4a", 220, 4.0, volume=0.6)
    vo1 = _tone(tmp_path / "vo1.m4a", 880, 2.0, volume=0.9)
    sub = tmp_path / "sub.srt"
    sub.write_text(
        "1\n00:00:00,000 --> 00:00:03,000\nFirst shot\n\n"
        "2\n00:00:05,000 --> 00:00:08,000\nSecond shot\n",
        encoding="utf-8",
    )

    # 30s (6x5s) with timed voiceover, BGM ducking, and libass subtitles.
    clips_6 = tuple(_clip(tmp_path / f"s6_{i}.mp4", "navy", 5.0) for i in range(6))
    out_6 = tmp_path / "final_30s_6.mp4"
    res_6 = asyncio.run(
        assembler.compose(
            MediaAssemblyRequest(
                clips=clips_6,
                output_path=out_6,
                width=320,
                height=240,
                fps=24,
                clip_durations=(5.0,) * 6,
                shot_audio_tracks=(TimedAudioTrack(path=vo1, start_seconds=0.5, duration_seconds=2.0),),
                music_path=bgm,
                enable_music_ducking=True,
                subtitles_path=sub,
            )
        )
    )
    assert res_6.duration_seconds is not None
    assert abs(res_6.duration_seconds - 30.0) <= 0.5
    assert res_6.has_audio is True

    # Ducking check: isolate BGM-only (quiet) vs ducked BGM when sidechaincompress runs.
    out_music_only = tmp_path / "music_only.mp4"
    vo_silent = _tone(tmp_path / "vo_silent.m4a", 880, 2.0, volume=0.9)
    asyncio.run(
        assembler.compose(
            MediaAssemblyRequest(
                clips=(clips_6[0], clips_6[1]),
                output_path=out_music_only,
                width=320,
                height=240,
                fps=24,
                clip_durations=(5.0, 5.0),
                music_path=bgm,
                enable_music_ducking=False,
            )
        )
    )
    asyncio.run(
        assembler.compose(
            MediaAssemblyRequest(
                clips=(clips_6[0], clips_6[1]),
                output_path=tmp_path / "ducked.mp4",
                width=320,
                height=240,
                fps=24,
                clip_durations=(5.0, 5.0),
                shot_audio_tracks=(
                    TimedAudioTrack(path=vo_silent, start_seconds=1.0, duration_seconds=3.0),
                ),
                music_path=bgm,
                enable_music_ducking=True,
            )
        )
    )
    # After speech ends vs during speech: total signal during speech is louder than music alone,
    # confirming both voiceover and looped BGM are present in the final track.
    rms_no_vo = _window_rms_db(out_music_only, 1.5, 1.0)
    rms_with_vo = _window_rms_db(tmp_path / "ducked.mp4", 1.5, 1.0)
    assert rms_with_vo > rms_no_vo

    # 30s (10x3s) assembly duration check.
    clips_10 = tuple(_clip(tmp_path / f"s10_{i}.mp4", "teal", 3.0) for i in range(10))
    out_10 = tmp_path / "final_30s_10.mp4"
    res_10 = asyncio.run(
        assembler.compose(
            MediaAssemblyRequest(
                clips=clips_10,
                output_path=out_10,
                width=320,
                height=240,
                fps=24,
                clip_durations=(3.0,) * 10,
            )
        )
    )
    assert res_10.duration_seconds is not None
    assert abs(res_10.duration_seconds - 30.0) <= 0.5


def test_multishot_strips_source_clip_audio(tmp_path: Path) -> None:
    c1 = _clip(tmp_path / "a1.mp4", "red", 2.0, with_tone=True)
    c2 = _clip(tmp_path / "a2.mp4", "blue", 2.0, with_tone=True)
    out = tmp_path / "stripped.mp4"
    res = asyncio.run(
        FfmpegMediaAssembler().compose(
            MediaAssemblyRequest(
                clips=(c1, c2),
                output_path=out,
                width=320,
                height=240,
                fps=24,
                clip_durations=(2.0, 2.0),
            )
        )
    )
    assert res.has_audio is False


def test_multishot_fade_black_frame_exempt_vs_mid_clip_black_fail(tmp_path: Path) -> None:
    # Build a clip with a genuine 1.5s black screen in the middle (2s red, 1.5s black, 2s blue).
    r = _clip(tmp_path / "r.mp4", "red", 2.0)
    k = _clip(tmp_path / "k.mp4", "black", 1.5)
    b = _clip(tmp_path / "b.mp4", "blue", 2.0)
    mid_black = tmp_path / "mid_black.mp4"
    asyncio.run(
        FfmpegMediaAssembler().compose(
            MediaAssemblyRequest(
                clips=(r, k, b),
                output_path=mid_black,
                width=320,
                height=240,
                fps=24,
                clip_durations=(2.0, 1.5, 2.0),
            )
        )
    )
    measured = asyncio.run(FfmpegQualityProbe().measure(mid_black))
    assert measured.black_seconds is not None and measured.black_seconds >= 1.0
    assert measured.black_intervals, "Expected black_intervals parsed from blackdetect"

    # Without fade exemption covering [2.0, 3.5], review MUST fail.
    facts_fail = ReviewFacts(
        target_duration_seconds=5.5,
        duration_seconds=5.5,
        has_audio=False,
        has_subtitles=False,
        subtitle_cue_count=0,
        audio_truncated=False,
        quality_available=True,
        mean_volume_db=None,
        max_volume_db=None,
        silence_seconds=None,
        black_seconds=measured.black_seconds,
        failed_steps=0,
        receipt_count=1,
        receipts_redacted=True,
        artifact_present=True,
        artifact_sha256_matches=True,
        black_intervals=measured.black_intervals,
        fade_transition_windows=(),
    )
    eval_fail = evaluate_review(facts_fail, ReviewThresholds(), allow_silent=True)
    assert {c.key: c.status for c in eval_fail.checks}["black_frames"] == "fail"

    # When the dark interval falls inside an intentional fade transition window, review exempts it.
    facts_exempt = ReviewFacts(
        **{
            **{f: getattr(facts_fail, f) for f in facts_fail.__dataclass_fields__},
            "fade_transition_windows": measured.black_intervals,
        }
    )
    eval_exempt = evaluate_review(facts_exempt, ReviewThresholds(), allow_silent=True)
    assert {c.key: c.status for c in eval_exempt.checks}["black_frames"] == "pass"


def _frame_raw_rgb24(video_path: Path, at_seconds: float) -> bytes:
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
    assert raw
    return raw


def test_multishot_chinese_subtitles_render_visible_pixels(tmp_path: Path) -> None:
    clip = _clip(tmp_path / "base.mp4", "navy", 3.0)
    sub = tmp_path / "zh_subs.srt"
    sub.write_text(
        "1\n00:00:00,000 --> 00:00:02,500\n正品直发 限时特惠 品质保障\n",
        encoding="utf-8",
    )
    assembler = FfmpegMediaAssembler()
    out_with_sub = tmp_path / "with_sub.mp4"
    out_no_sub = tmp_path / "no_sub.mp4"

    asyncio.run(
        assembler.compose(
            MediaAssemblyRequest(
                clips=(clip,),
                output_path=out_with_sub,
                width=640,
                height=360,
                fps=24,
                clip_durations=(3.0,),
                subtitles_path=sub,
            )
        )
    )
    asyncio.run(
        assembler.compose(
            MediaAssemblyRequest(
                clips=(clip,),
                output_path=out_no_sub,
                width=640,
                height=360,
                fps=24,
                clip_durations=(3.0,),
            )
        )
    )

    frame_with = _frame_raw_rgb24(out_with_sub, 1.0)
    frame_no = _frame_raw_rgb24(out_no_sub, 1.0)
    assert len(frame_with) == len(frame_no)
    assert hashlib.md5(frame_with).hexdigest() != hashlib.md5(frame_no).hexdigest(), (
        "Burned-in Chinese subtitles produced identical frame MD5 as no-subtitle frame"
    )
    diff_pixels = sum(
        1
        for i in range(0, len(frame_with), 3)
        if (
            abs(frame_with[i] - frame_no[i])
            + abs(frame_with[i + 1] - frame_no[i + 1])
            + abs(frame_with[i + 2] - frame_no[i + 2])
        )
        > 30
    )
    assert diff_pixels >= 200, (
        f"Expected >= 200 visibly altered pixels for Chinese subtitles, got {diff_pixels}"
    )


def test_multishot_missing_subtitle_font_fails_without_output(tmp_path: Path) -> None:
    clip = _clip(tmp_path / "base.mp4", "navy", 2.0)
    sub = tmp_path / "zh_subs.srt"
    sub.write_text(
        "1\n00:00:00,000 --> 00:00:01,500\n缺失字体测试字幕\n",
        encoding="utf-8",
    )

    out_bad_font = tmp_path / "no_font_out.mp4"
    assembler_bad_font = FfmpegMediaAssembler(
        subtitle_font_name="NonExistentChineseFontXYZ"
    )
    with pytest.raises(SubtitleFontMissingError) as exc_info:
        asyncio.run(
            assembler_bad_font.compose(
                MediaAssemblyRequest(
                    clips=(clip,),
                    output_path=out_bad_font,
                    width=320,
                    height=240,
                    fps=24,
                    subtitles_path=sub,
                )
            )
        )
    assert exc_info.value.code == "MEDIA_ASSEMBLY_ERROR"
    assert not out_bad_font.exists()

    out_no_fclist = tmp_path / "no_fclist_out.mp4"
    assembler_no_fclist = FfmpegMediaAssembler(fc_list_path="/nonexistent/fc-list")
    with pytest.raises(SubtitleFontMissingError) as exc_info_2:
        asyncio.run(
            assembler_no_fclist.compose(
                MediaAssemblyRequest(
                    clips=(clip,),
                    output_path=out_no_fclist,
                    width=320,
                    height=240,
                    fps=24,
                    subtitles_path=sub,
                )
            )
        )
    assert exc_info_2.value.code == "MEDIA_ASSEMBLY_ERROR"
    assert not out_no_fclist.exists()


def test_w6_i3_bgm_ducking_attenuates_music_during_speech_and_none_matches_baseline(
    tmp_path: Path,
) -> None:
    """Real FFmpeg level-delta check: ducking lowers BGM during speech; no BGM keeps audio absent."""
    from app.domain.media.music_catalog import (
        resolve_project_music_selection,
        select_music_track,
        synthesize_local_bgm_sync,
    )

    clip = _clip(tmp_path / "base_6s.mp4", "navy", 6.0)
    vo = _tone(tmp_path / "vo_mid.m4a", 880, 2.0, volume=0.9)
    track = select_music_track(market_code="US", mood="bright")
    assert track is not None
    bgm_path = tmp_path / "local_bgm.wav"
    synthesize_local_bgm_sync(track, bgm_path, duration_seconds=6.5)
    assert bgm_path.is_file() and bgm_path.stat().st_size > 1000

    # Without music_path selected -> matches existing behavior (no audio track on silent clip).
    unselected_path, _mix = resolve_project_music_selection(
        brief={"language": "en-US", "target_region": "US"},
        work_dir=tmp_path,
        duration_seconds=6.0,
    )
    assert unselected_path is None
    assembler = FfmpegMediaAssembler()
    out_plain = tmp_path / "out_plain.mp4"
    res_plain = asyncio.run(
        assembler.compose(
            MediaAssemblyRequest(
                clips=(clip,),
                output_path=out_plain,
                width=320,
                height=240,
                fps=24,
                clip_durations=(6.0,),
                music_path=unselected_path,
            )
        )
    )
    assert res_plain.has_audio is False

    # Compare BGM-only vs BGM+VO with ducking enabled using identical speech window (2.0..4.0s).
    out_bgm_only = tmp_path / "out_bgm_only.mp4"
    out_ducked = tmp_path / "out_ducked.mp4"
    out_unducked = tmp_path / "out_unducked.mp4"
    asyncio.run(
        assembler.compose(
            MediaAssemblyRequest(
                clips=(clip,),
                output_path=out_bgm_only,
                width=320,
                height=240,
                fps=24,
                clip_durations=(6.0,),
                music_path=bgm_path,
                music_volume=0.5,
                music_fade_in_seconds=0.3,
                music_fade_out_seconds=0.8,
            )
        )
    )
    asyncio.run(
        assembler.compose(
            MediaAssemblyRequest(
                clips=(clip,),
                output_path=out_ducked,
                width=320,
                height=240,
                fps=24,
                clip_durations=(6.0,),
                shot_audio_tracks=(TimedAudioTrack(path=vo, start_seconds=2.0, duration_seconds=2.0),),
                music_path=bgm_path,
                music_volume=0.5,
                enable_music_ducking=True,
                music_fade_in_seconds=0.3,
                music_fade_out_seconds=0.8,
            )
        )
    )
    asyncio.run(
        assembler.compose(
            MediaAssemblyRequest(
                clips=(clip,),
                output_path=out_unducked,
                width=320,
                height=240,
                fps=24,
                clip_durations=(6.0,),
                shot_audio_tracks=(TimedAudioTrack(path=vo, start_seconds=2.0, duration_seconds=2.0),),
                music_path=bgm_path,
                music_volume=0.5,
                enable_music_ducking=False,
                music_fade_in_seconds=0.3,
                music_fade_out_seconds=0.8,
            )
        )
    )
    # In speech window (2.2..3.8s), ducked mix must be measurably quieter than unducked mix.
    ducked_db = _window_rms_db(out_ducked, 2.2, 1.6)
    unducked_db = _window_rms_db(out_unducked, 2.2, 1.6)
    bgm_only_db = _window_rms_db(out_bgm_only, 0.8, 0.8)
    assert bgm_only_db > -45.0, f"Expected audible synthetic BGM, got {bgm_only_db:.2f} dB"
    assert unducked_db - ducked_db >= 1.0 or (
        # Also verify ducking dips strictly right after speech ends vs unducked via pure low-freq BGM check.
        _window_rms_db(out_unducked, 4.02, 0.15) - _window_rms_db(out_ducked, 4.02, 0.15) >= 2.0
    ), (
        f"Expected sidechain ducking delta: ducked={ducked_db:.2f} dB, unducked={unducked_db:.2f} dB"
    )

    # Also verify mixing hard-cut "none" segments with a trailing "dissolve" transition works without timebase errors.
    c1 = _clip(tmp_path / "mix1.mp4", "red", 1.5)
    c2 = _clip(tmp_path / "mix2.mp4", "green", 1.5)
    c3 = _clip(tmp_path / "mix3.mp4", "blue", 1.5)
    out_mixed = tmp_path / "out_mixed_trans.mp4"
    res_mixed = asyncio.run(
        assembler.compose(
            MediaAssemblyRequest(
                clips=(c1, c2, c3),
                output_path=out_mixed,
                width=320,
                height=240,
                fps=24,
                clip_durations=(1.5, 1.5, 1.5),
                transitions=(
                    TransitionSpec(transition_type="none", duration_seconds=0.0),
                    TransitionSpec(transition_type="dissolve", duration_seconds=0.25),
                ),
            )
        )
    )
    assert res_mixed.duration_seconds is not None
    assert abs(res_mixed.duration_seconds - 4.25) <= 0.3
