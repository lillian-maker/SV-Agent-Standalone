"""FFmpeg container tests for W4-FIX2 item 2: CN/US/standard_gen AI disclosure rules."""

from __future__ import annotations

import asyncio
import shutil
import subprocess
from datetime import UTC, datetime
from pathlib import Path
from uuid import uuid4

import pytest

from app.adapters.media.ffmpeg_assembler import FfmpegMediaAssembler
from app.domain.video.avatar_rights import resolve_project_ai_disclosure_policy
from app.domain.video.projects import FactBindingMode, VideoProject
from app.domain.video.scenes import SceneKey
from app.domain.video.shots import ShotKind, ShotStatus, TransitionType, VideoShot
from app.ports.media_assembly import MediaAssemblyRequest


def _make_clip(target: Path, *, duration: float = 2.0, color: str = "0x1d2d44") -> Path:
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


def _top_right_luma_diff(video_a: Path, video_b: Path, work_dir: Path) -> int:
    raw_a = work_dir / f"a_{uuid4().hex[:6]}.raw"
    raw_b = work_dir / f"b_{uuid4().hex[:6]}.raw"
    for src, dst in ((video_a, raw_a), (video_b, raw_b)):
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
                "-vf",
                "crop=180:80:180:0",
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


def _probe_tags(path: Path) -> str:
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


def _make_project_and_shot(
    *,
    shot_kind: ShotKind,
    locale: str,
    target_region: str | None,
    brief_ai_disclosure: dict | None = None,
) -> tuple[VideoProject, VideoShot]:
    now = datetime.now(UTC)
    brief: dict = {
        "prompt": "demo",
        "aspect_ratio": "9:16",
        "duration_seconds": 15,
        "language": locale,
    }
    if brief_ai_disclosure is not None:
        brief["ai_disclosure"] = brief_ai_disclosure
    proj = VideoProject.create(
        scene=SceneKey.FAST_MODE,
        title="Disclosure Media Test",
        brief=brief,
        now=now,
        fact_binding_mode=FactBindingMode.EXEMPT,
        target_duration_seconds=15,
    )
    shot = VideoShot(
        id=uuid4(),
        project_id=proj.id,
        position=1,
        visual_prompt="demo",
        voiceover_text="",
        caption_text="",
        duration_seconds=15,
        transition_type=TransitionType.NONE,
        transition_duration_seconds=0.0,
        bound_fact_ids=(),
        status=ShotStatus.SUCCEEDED,
        current_version_id=None,
        current_version_number=0,
        invalidated_downstream=False,
        created_at=now,
        updated_at=now,
        shot_kind=shot_kind,
        locale=locale,
        target_region=target_region,
    )
    return proj, shot


@pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="ffmpeg not installed on host")
async def test_cn_avatar_project_ffmpeg_writes_implicit_metadata_and_visible_badge(
    tmp_path: Path,
) -> None:
    clip = _make_clip(tmp_path / "base.mp4")
    assembler = FfmpegMediaAssembler()
    plain = tmp_path / "plain.mp4"
    await assembler.compose(
        MediaAssemblyRequest(
            clips=(clip,),
            output_path=plain,
            width=360,
            height=640,
            fps=25,
            clip_durations=(2.0,),
            subtitle_locale="zh-CN",
        )
    )
    proj, shot = _make_project_and_shot(
        shot_kind=ShotKind.AVATAR_TALKING_HEAD, locale="zh-CN", target_region="CN"
    )
    policy = resolve_project_ai_disclosure_policy(project=proj, shots=[shot])
    assert policy is not None and policy.visible_badge_applied is True
    out = tmp_path / "cn_avatar.mp4"
    await assembler.compose(
        MediaAssemblyRequest(
            clips=(clip,),
            output_path=out,
            width=360,
            height=640,
            fps=25,
            clip_durations=(2.0,),
            subtitle_locale="zh-CN",
            ai_disclosure_metadata=policy.to_mp4_metadata(),
            ai_disclosure_badge_text=policy.badge_text,
        )
    )
    diff = _top_right_luma_diff(plain, out, tmp_path)
    assert diff > 100, f"Expected visible CN AI badge pixels, got {diff}"
    tags = await asyncio.to_thread(_probe_tags, out)
    assert "ai_generated=true" in tags
    assert "target_region=CN" in tags
    assert "visible_badge=true" in tags


@pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="ffmpeg not installed on host")
async def test_us_avatar_project_default_badge_and_opt_out_keeps_implicit_metadata(
    tmp_path: Path,
) -> None:
    clip = _make_clip(tmp_path / "base_us.mp4")
    assembler = FfmpegMediaAssembler()
    plain = tmp_path / "plain_us.mp4"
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
    proj_def, shot_us = _make_project_and_shot(
        shot_kind=ShotKind.AVATAR_TALKING_HEAD, locale="en-US", target_region="US"
    )
    pol_def = resolve_project_ai_disclosure_policy(project=proj_def, shots=[shot_us])
    assert pol_def is not None and pol_def.visible_badge_applied is True
    out_def = tmp_path / "us_default.mp4"
    await assembler.compose(
        MediaAssemblyRequest(
            clips=(clip,),
            output_path=out_def,
            width=360,
            height=640,
            fps=25,
            clip_durations=(2.0,),
            subtitle_locale="en-US",
            ai_disclosure_metadata=pol_def.to_mp4_metadata(),
            ai_disclosure_badge_text=pol_def.badge_text,
        )
    )
    assert _top_right_luma_diff(plain, out_def, tmp_path) > 100

    proj_opt, shot_opt = _make_project_and_shot(
        shot_kind=ShotKind.AVATAR_TALKING_HEAD,
        locale="en-US",
        target_region="US",
        brief_ai_disclosure={
            "required": True,
            "implicit_metadata_applied": True,
            "visible_badge_applied": False,
            "badge_text": None,
            "target_region": "US",
            "locale": "en-US",
            "policy_version": "avatar-rights-v1",
            "user_opted_out_visible_badge": True,
        },
    )
    pol_opt = resolve_project_ai_disclosure_policy(project=proj_opt, shots=[shot_opt])
    assert pol_opt is not None and pol_opt.visible_badge_applied is False
    out_opt = tmp_path / "us_optout.mp4"
    await assembler.compose(
        MediaAssemblyRequest(
            clips=(clip,),
            output_path=out_opt,
            width=360,
            height=640,
            fps=25,
            clip_durations=(2.0,),
            subtitle_locale="en-US",
            ai_disclosure_metadata=pol_opt.to_mp4_metadata(),
            ai_disclosure_badge_text=None,
        )
    )
    assert _top_right_luma_diff(plain, out_opt, tmp_path) == 0
    tags = await asyncio.to_thread(_probe_tags, out_opt)
    assert "ai_generated=true" in tags
    assert "target_region=US" in tags
    assert "visible_badge=false" in tags


@pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="ffmpeg not installed on host")
async def test_pure_standard_gen_ffmpeg_has_no_ai_disclosure_metadata_or_badge(
    tmp_path: Path,
) -> None:
    clip = _make_clip(tmp_path / "base_std.mp4")
    proj, shot = _make_project_and_shot(
        shot_kind=ShotKind.STANDARD_GEN, locale="zh-CN", target_region=None
    )
    assert resolve_project_ai_disclosure_policy(project=proj, shots=[shot]) is None
    assembler = FfmpegMediaAssembler()
    out = tmp_path / "std.mp4"
    await assembler.compose(
        MediaAssemblyRequest(
            clips=(clip,),
            output_path=out,
            width=360,
            height=640,
            fps=25,
            clip_durations=(2.0,),
            subtitle_locale="zh-CN",
        )
    )
    tags = await asyncio.to_thread(_probe_tags, out)
    assert "ai_generated" not in tags


def _badge_diff_for_size(video_a: Path, video_b: Path, *, width: int, work_dir: Path) -> int:
    raw_a = work_dir / f"ra_{uuid4().hex[:6]}.raw"
    raw_b = work_dir / f"rb_{uuid4().hex[:6]}.raw"
    crop_w = min(220, width // 2)
    crop_h = 80
    crop_x = max(0, width - crop_w)
    for src, dst in ((video_a, raw_a), (video_b, raw_b)):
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
                "-vf",
                f"crop={crop_w}:{crop_h}:{crop_x}:0",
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


@pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="ffmpeg not installed on host")
async def test_ffmpeg_crop_reframe_cn_avatar_16_9_and_1_1_have_metadata_and_badge(
    tmp_path: Path,
) -> None:
    clip = _make_clip(tmp_path / "src_9_16.mp4")
    assembler = FfmpegMediaAssembler()
    proj, shot = _make_project_and_shot(
        shot_kind=ShotKind.AVATAR_TALKING_HEAD, locale="zh-CN", target_region="CN"
    )
    policy = resolve_project_ai_disclosure_policy(project=proj, shots=[shot])
    assert policy is not None and policy.visible_badge_applied is True

    for label, width, height in (("16x9", 640, 360), ("1x1", 360, 360)):
        baseline = tmp_path / f"reframe_base_{label}.mp4"
        await assembler.compose(
            MediaAssemblyRequest(
                clips=(clip,),
                output_path=baseline,
                width=width,
                height=height,
                fps=25,
                clip_durations=(2.0,),
                fit_mode="crop",
                crop_anchor="center",
            )
        )
        out = tmp_path / f"reframe_cn_{label}.mp4"
        await assembler.compose(
            MediaAssemblyRequest(
                clips=(clip,),
                output_path=out,
                width=width,
                height=height,
                fps=25,
                clip_durations=(2.0,),
                fit_mode="crop",
                crop_anchor="center",
                ai_disclosure_metadata=policy.to_mp4_metadata(),
                ai_disclosure_badge_text=policy.badge_text,
            )
        )
        diff = _badge_diff_for_size(baseline, out, width=width, work_dir=tmp_path)
        assert diff > 100, f"Expected visible CN badge on {label}, got diff={diff}"
        tags = await asyncio.to_thread(_probe_tags, out)
        assert "ai_generated=true" in tags
        assert "target_region=CN" in tags
        assert "visible_badge=true" in tags


@pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="ffmpeg not installed on host")
async def test_ffmpeg_crop_reframe_us_opted_out_has_metadata_and_no_badge(
    tmp_path: Path,
) -> None:
    clip = _make_clip(tmp_path / "src_us_9_16.mp4")
    assembler = FfmpegMediaAssembler()
    baseline = tmp_path / "reframe_us_base.mp4"
    await assembler.compose(
        MediaAssemblyRequest(
            clips=(clip,),
            output_path=baseline,
            width=640,
            height=360,
            fps=25,
            clip_durations=(2.0,),
            fit_mode="crop",
            crop_anchor="center",
        )
    )
    proj, shot = _make_project_and_shot(
        shot_kind=ShotKind.AVATAR_TALKING_HEAD,
        locale="en-US",
        target_region="US",
        brief_ai_disclosure={
            "required": True,
            "implicit_metadata_applied": True,
            "visible_badge_applied": False,
            "badge_text": None,
            "target_region": "US",
            "locale": "en-US",
            "policy_version": "avatar-rights-v1",
            "user_opted_out_visible_badge": True,
        },
    )
    policy = resolve_project_ai_disclosure_policy(project=proj, shots=[shot])
    assert policy is not None and policy.visible_badge_applied is False
    out = tmp_path / "reframe_us_optout.mp4"
    await assembler.compose(
        MediaAssemblyRequest(
            clips=(clip,),
            output_path=out,
            width=640,
            height=360,
            fps=25,
            clip_durations=(2.0,),
            fit_mode="crop",
            crop_anchor="center",
            ai_disclosure_metadata=policy.to_mp4_metadata(),
            ai_disclosure_badge_text=None,
        )
    )
    assert _badge_diff_for_size(baseline, out, width=640, work_dir=tmp_path) == 0
    tags = await asyncio.to_thread(_probe_tags, out)
    assert "ai_generated=true" in tags
    assert "target_region=US" in tags
    assert "visible_badge=false" in tags


@pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="ffmpeg not installed on host")
async def test_ffmpeg_crop_reframe_standard_gen_unchanged_baseline(
    tmp_path: Path,
) -> None:
    clip = _make_clip(tmp_path / "src_std_9_16.mp4")
    assembler = FfmpegMediaAssembler()
    baseline = tmp_path / "reframe_std_base.mp4"
    out = tmp_path / "reframe_std_out.mp4"
    req_kwargs = {
        "clips": (clip,),
        "width": 640,
        "height": 360,
        "fps": 25,
        "clip_durations": (2.0,),
        "fit_mode": "crop",
        "crop_anchor": "center",
    }
    await assembler.compose(MediaAssemblyRequest(output_path=baseline, **req_kwargs))
    proj, shot = _make_project_and_shot(
        shot_kind=ShotKind.STANDARD_GEN, locale="zh-CN", target_region=None
    )
    assert resolve_project_ai_disclosure_policy(project=proj, shots=[shot]) is None
    await assembler.compose(MediaAssemblyRequest(output_path=out, **req_kwargs))
    assert _badge_diff_for_size(baseline, out, width=640, work_dir=tmp_path) == 0
    tags = await asyncio.to_thread(_probe_tags, out)
    assert "ai_generated" not in tags

