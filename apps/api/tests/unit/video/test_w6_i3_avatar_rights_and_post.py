"""Unit tests for W6-I3 avatar_rights native en-US rule, blur_pad preservation, and post wiring."""

from __future__ import annotations

from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

import pytest

from app.application.video_project_executor import VideoProjectStepExecutor
from app.application.video_shot_executor import VideoShotExecutor
from app.domain.video.avatar_rights import (
    project_ai_disclosure_trigger_shots,
    shot_requires_licensed_voice,
)
from app.domain.video.projects import FactBindingMode, StepKey, VideoProject
from app.domain.video.scenes import SceneKey
from app.domain.video.shots import ShotKind, ShotStatus, TransitionType, VideoShot
from app.ports.media_assembly import MediaAssemblyRequest, MediaAssemblyResult


def _make_en_project(*, brief_extra: dict | None = None) -> VideoProject:
    brief: dict = {
        "product_name": "KleanPal Pro",
        "selling_points": ["Rapid Wash in 19 minutes"],
        "usage_scene": "Home kitchen",
        "tone": "Warm and practical",
        "language": "en-US",
        "source_locale": "en-US",
        "target_region": "US",
        "aspect_ratio": "9:16",
        "duration_seconds": 15,
    }
    if brief_extra:
        brief.update(brief_extra)
    return VideoProject.create(
        scene=SceneKey.S1_PRODUCT_DIRECT,
        title="EN Native",
        brief=brief,
        now=datetime.now(UTC),
        fact_binding_mode=FactBindingMode.EXEMPT,
        target_duration_seconds=15,
    )


def _make_shot(project_id, *, locale: str = "en-US", position: int = 1, duration: int = 5) -> VideoShot:
    now = datetime.now(UTC)
    return VideoShot(
        id=uuid4(),
        project_id=project_id,
        position=position,
        visual_prompt="Kitchen counter hero shot",
        voiceover_text="Rapid Wash in minutes",
        caption_text="Rapid Wash in minutes",
        duration_seconds=duration,
        transition_type=TransitionType.NONE,
        transition_duration_seconds=0.0,
        bound_fact_ids=(),
        status=ShotStatus.SUCCEEDED,
        current_version_id=None,
        current_version_number=1,
        invalidated_downstream=False,
        created_at=now,
        updated_at=now,
        clip_storage_path=f"clips/shot-{position}.mp4",
        shot_kind=ShotKind.STANDARD_GEN,
        locale=locale,
        target_region="US",
    )


def test_shot_requires_licensed_voice_native_en_vs_guarded_cases() -> None:
    en_brief = {"language": "en-US", "source_locale": "en-US", "target_region": "US"}

    # 1. Native en-US standard_gen without lip_sync, multilingual_dub, or voice_asset_id -> allowed
    assert (
        shot_requires_licensed_voice(
            shot_kind="standard_gen",
            lip_sync_enabled=False,
            locale="en-US",
            derivation_kind=None,
            brief=en_brief,
        )
        is False
    )

    # 2. locale != source_locale -> MUST require licensed voice
    assert (
        shot_requires_licensed_voice(
            shot_kind="standard_gen",
            lip_sync_enabled=False,
            locale="en-US",
            source_locale="zh-CN",
            derivation_kind=None,
            brief={"language": "zh-CN", "source_locale": "zh-CN"},
        )
        is True
    )

    # 3. multilingual_dub derivation (arg or brief) -> MUST require licensed voice
    assert (
        shot_requires_licensed_voice(
            shot_kind="standard_gen",
            lip_sync_enabled=False,
            locale="en-US",
            derivation_kind="multilingual_dub",
            brief=en_brief,
        )
        is True
    )
    assert (
        shot_requires_licensed_voice(
            shot_kind="standard_gen",
            lip_sync_enabled=False,
            locale="en-US",
            brief={**en_brief, "derivation_kind": "multilingual_dub"},
        )
        is True
    )

    # 4. Non-empty voice_asset_id -> MUST require licensed voice
    assert (
        shot_requires_licensed_voice(
            shot_kind="standard_gen",
            lip_sync_enabled=False,
            locale="en-US",
            voice_asset_id=uuid4(),
            brief=en_brief,
        )
        is True
    )

    # 5. Avatar shot or lip-sync enabled -> MUST require licensed voice
    assert (
        shot_requires_licensed_voice(
            shot_kind="avatar_talking_head",
            lip_sync_enabled=False,
            locale="en-US",
            brief=en_brief,
        )
        is True
    )
    assert (
        shot_requires_licensed_voice(
            shot_kind="standard_gen",
            lip_sync_enabled=True,
            locale="en-US",
            brief=en_brief,
        )
        is True
    )


def test_native_en_project_not_flagged_as_foreign_dubbing() -> None:
    proj = _make_en_project()
    shot = _make_shot(proj.id, locale="en-US")
    assert project_ai_disclosure_trigger_shots(proj, [shot]) == []


async def test_video_project_executor_assemble_wires_bgm_transitions_blur_pad_and_ai_meta(
    tmp_path: Path,
) -> None:
    clips_dir = tmp_path / "clips"
    clips_dir.mkdir(parents=True, exist_ok=True)
    clip1 = clips_dir / "clip1.mp4"
    clip2 = clips_dir / "clip2.mp4"
    bgm = tmp_path / "bgm.wav"
    clip1.write_bytes(b"mp4-1")
    clip2.write_bytes(b"mp4-2")
    bgm.write_bytes(b"RIFF")

    captured: list[MediaAssemblyRequest] = []

    class _RecAssembler:
        async def compose(self, request: MediaAssemblyRequest) -> MediaAssemblyResult:
            captured.append(request)
            request.output_path.parent.mkdir(parents=True, exist_ok=True)
            request.output_path.write_bytes(b"OUT")
            return MediaAssemblyResult(
                path=request.output_path,
                sha256="a" * 64,
                size_bytes=3,
                duration_seconds=15.0,
                width=720,
                height=1280,
                video_codec="h264",
                has_audio=True,
            )

    proj = _make_en_project(
        brief_extra={
            "fit_mode": "blur_pad",
            "music_path": str(bgm),
            "transition_type": "dissolve",
            "transition_duration_seconds": 0.25,
            "voiceover": "Rapid Wash in minutes",
        }
    )
    rel1 = str(clip1.relative_to(tmp_path))
    rel2 = str(clip2.relative_to(tmp_path))
    updated_steps = list(proj.steps)
    # _resolve_clip_paths collects one storage_path containing "clips/" per step.
    placed = 0
    for idx, step in enumerate(updated_steps):
        if step.key in (StepKey.SEEDANCE_CLIPS, StepKey.KEYFRAME_IMAGES) and placed < 2:
            updated_steps[idx] = replace(
                step,
                output={"data": {"storage_path": rel1 if placed == 0 else rel2}},
            )
            placed += 1
    proj = replace(proj, steps=tuple(updated_steps))

    executor = VideoProjectStepExecutor(
        text_provider=object(),  # type: ignore[arg-type]
        video_provider=object(),  # type: ignore[arg-type]
        intake=object(),  # type: ignore[arg-type]
        probe=object(),  # type: ignore[arg-type]
        assembler=_RecAssembler(),  # type: ignore[arg-type]
        journal=object(),  # type: ignore[arg-type]
        output_root=tmp_path,
    )
    out = await executor._assemble(proj)
    assert len(captured) == 1
    req = captured[0]
    assert req.fit_mode == "blur_pad"
    assert req.music_path == bgm.resolve()
    assert req.music_volume == 0.18
    assert req.enable_music_ducking is True
    assert req.music_fade_in_seconds == 0.3
    assert req.music_fade_out_seconds == 0.8
    assert len(req.transitions) == 1
    assert req.transitions[0].transition_type == "dissolve"
    assert req.transitions[0].duration_seconds == 0.25
    assert req.ai_disclosure_metadata is not None
    assert req.ai_disclosure_metadata["ai_generated"] == "true"
    assert out["data"]["has_music"] is True


async def test_video_shot_executor_preserves_explicit_blur_pad_and_writes_en_ai_meta(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    proj = _make_en_project(brief_extra={"fit_mode": "blur_pad"})
    shot = _make_shot(proj.id, locale="en-US", position=1, duration=15)
    clip = tmp_path / str(shot.clip_storage_path)
    clip.parent.mkdir(parents=True, exist_ok=True)
    clip.write_bytes(b"mp4")

    captured: list[MediaAssemblyRequest] = []

    class _RecAssembler:
        async def compose(self, request: MediaAssemblyRequest) -> MediaAssemblyResult:
            captured.append(request)
            request.output_path.parent.mkdir(parents=True, exist_ok=True)
            request.output_path.write_bytes(b"OUT")
            return MediaAssemblyResult(
                path=request.output_path,
                sha256="b" * 64,
                size_bytes=3,
                duration_seconds=15.0,
                width=720,
                height=1280,
                video_codec="h264",
                has_audio=False,
            )

    class _FakeSession:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *_args):
            return None

        def begin(self):
            return self

    class _FakeProjRepo:
        def __init__(self, *_a, **_kw):
            pass

        async def get(self, _pid):
            return proj

        async def update_stale_flags(self, *_a, **_kw):
            return None

    class _FakeShotRepo:
        def __init__(self, *_a, **_kw):
            pass

        async def list_shots(self, _pid):
            return [shot]

        async def list_project_versions(self, _pid):
            return []

    class _NoopEvents:
        async def append(self, *_a, **_kw):
            return None

    import app.application.video_shot_executor as mod

    monkeypatch.setattr(mod, "VideoProjectRepository", _FakeProjRepo)
    monkeypatch.setattr(mod, "VideoShotRepository", _FakeShotRepo)

    executor = VideoShotExecutor(
        session_factory=lambda: _FakeSession(),  # type: ignore[arg-type]
        video_provider=object(),  # type: ignore[arg-type]
        intake=object(),  # type: ignore[arg-type]
        probe=object(),  # type: ignore[arg-type]
        assembler=_RecAssembler(),  # type: ignore[arg-type]
        journal=object(),  # type: ignore[arg-type]
        output_root=tmp_path,
        stream_event_writer=_NoopEvents(),  # type: ignore[arg-type]
    )
    out = await executor.assemble_multishot(proj.id)
    assert len(captured) == 1
    req = captured[0]
    assert req.fit_mode == "blur_pad"
    assert req.ai_disclosure_metadata is not None
    assert req.ai_disclosure_metadata["ai_generated"] == "true"
    assert req.ai_disclosure_badge_text is None
    assert out["data"]["has_music"] is False


def test_tts_provider_routing_selects_english_fake_when_disabled() -> None:
    from app.adapters.providers.tencent_cloud_tts import FakeEnglishTtsProvider

    en_proj = _make_en_project()
    zh_proj = VideoProject.create(
        scene=SceneKey.S1_PRODUCT_DIRECT,
        title="ZH Native",
        brief={
            "product_name": "水杯",
            "selling_points": ["便携保温"],
            "usage_scene": "日常通勤",
            "tone": "自然亲切",
            "language": "zh-CN",
        },
        now=datetime.now(UTC),
    )
    mps_stub = SimpleNamespace(provider_label="tencent_mps")
    en_stub = FakeEnglishTtsProvider()
    executor = VideoProjectStepExecutor(
        text_provider=object(),  # type: ignore[arg-type]
        video_provider=object(),  # type: ignore[arg-type]
        tts_provider=mps_stub,  # type: ignore[arg-type]
        english_tts_provider=en_stub,
        intake=object(),  # type: ignore[arg-type]
        probe=object(),  # type: ignore[arg-type]
        assembler=object(),  # type: ignore[arg-type]
        journal=object(),  # type: ignore[arg-type]
        output_root=Path("/tmp/unused-w6i3"),
    )
    assert executor._resolve_tts_provider_for_project(zh_proj) is mps_stub
    assert executor._resolve_tts_provider_for_project(en_proj) is en_stub
