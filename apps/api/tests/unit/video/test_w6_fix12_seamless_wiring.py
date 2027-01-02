"""W6-FIX12 red-light tests: wire seamless_extension from hygiene record through executors and record fallback_reason."""

from __future__ import annotations

import base64
import hashlib
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any
from uuid import uuid4

import pytest

from app.application import video_project_executor as vpe_mod
from app.application import video_shot_executor as vse_mod
from app.application.video_project_executor import VideoProjectStepExecutor
from app.application.video_shot_executor import VideoShotExecutor
from app.domain.products.entities import FactStatus, ProductFact, ProductSnapshot
from app.domain.video.asset_hygiene import AssetHygieneGrade, make_synthetic_png
from app.domain.video.budget import BudgetLimits
from app.domain.video.consistency import ShotExecutionClass
from app.domain.video.contracts import VideoTaskState
from app.domain.video.fact_gate import FactSnapshotBundle
from app.domain.video.projects import FactBindingMode, VideoProject
from app.domain.video.scenes import SceneKey, StepKey
from app.domain.video.shots import ShotStatus, TransitionType, VideoShot, VideoShotVersion
from app.domain.video.subject_prompt import (
    build_product_subject_spec,
    select_primary_product_image,
)
from app.ports.media_intake import DownloadedMedia, MediaProbeResult
from app.ports.video_provider import (
    VideoGenerationRequest,
    VideoSubmission,
    VideoTaskStatus,
)
from app.settings import settings

_MINIMAL_MP4 = b"\x00\x00\x00\x18ftypmp42\x00\x00\x00\x00mp42isom" + b"\x00" * 64


def _make_attested_entry(
    *,
    bg_rgb: tuple[int, int, int] = (255, 255, 255),
    seamless_extension: bool | None = True,
    attested: bool = True,
    include_seamless_key: bool = True,
) -> tuple[str, dict[str, Any]]:
    png_bytes = make_synthetic_png(64, 80, bg_rgb=bg_rgb)
    clean_sha = hashlib.sha256(png_bytes).hexdigest()
    data_uri = "data:image/png;base64," + base64.b64encode(png_bytes).decode("ascii")
    entry: dict[str, Any] = {
        "original_sha256": hashlib.sha256(b"orig-" + png_bytes).hexdigest(),
        "cleaned_sha256": clean_sha,
        "grade": AssetHygieneGrade.CLEANABLE_HERO.value,
        "cleaned_image_url": data_uri,
        "claim_free_attested_by": "qa-reviewer" if attested else None,
        "claim_free_attested_at": "2027-01-02T12:00:00+00:00" if attested else None,
    }
    if include_seamless_key and seamless_extension is not None:
        entry["seamless_extension"] = seamless_extension
    return data_uri, entry


def _make_bundle() -> FactSnapshotBundle:
    pid = uuid4()
    snapshot = ProductSnapshot.create(
        source_id=pid,
        title="Momcozy KleanPal Pro",
        description="glossy white rounded-rectangular countertop bottle washer",
        category_path=("Baby Care", "Bottle Washer"),
        images=(),
        price_amount=Decimal("299.99"),
        price_currency="USD",
    )
    fact = ProductFact.create(
        snapshot_id=snapshot.id,
        claim_type="feature",
        claim="Countertop bottle washer format",
        value={},
        evidence_kind="user_assertion",
        evidence_locator="manual-form",
        evidence_excerpt="Countertop bottle washer format",
        confidence=Decimal(1),
    ).transition_to(FactStatus.CONFIRMED)
    return FactSnapshotBundle(
        product_id=pid,
        snapshot=snapshot,
        selected_facts={fact.id: fact},
        excluded_facts={},
        all_snapshot_facts={fact.id: fact},
    )


@dataclass
class _StubSessionCtx:
    async def __aenter__(self) -> Any:
        return self

    async def __aexit__(self, *_: object) -> None:
        return None

    def begin(self) -> _StubSessionCtx:
        return self


class _SpyVideoProvider:
    provider_label = "tokenhub"

    def __init__(self) -> None:
        self.requests: list[VideoGenerationRequest] = []

    async def submit(self, request: VideoGenerationRequest) -> VideoSubmission:
        self.requests.append(request)
        return VideoSubmission(
            provider=self.provider_label,
            model=request.model,
            task_id=f"w6fix12-{len(self.requests)}",
            state=VideoTaskState.QUEUED,
        )

    async def get_status(self, submission: VideoSubmission) -> VideoTaskStatus:
        return VideoTaskStatus(
            task_id=submission.task_id,
            state=VideoTaskState.SUCCEEDED,
            output_url=f"https://cdn.example.test/{submission.task_id}.mp4",
        )


class _FakeIntake:
    async def download(self, url: str, target_dir: Path, **_: Any) -> DownloadedMedia:
        del url
        target_dir.mkdir(parents=True, exist_ok=True)
        out = target_dir / "dl.mp4"
        out.write_bytes(_MINIMAL_MP4)
        return DownloadedMedia(
            path=out,
            sha256=hashlib.sha256(_MINIMAL_MP4).hexdigest(),
            size_bytes=len(_MINIMAL_MP4),
            mime_type="video/mp4",
        )


class _FakeProbe:
    async def probe(self, media: DownloadedMedia) -> MediaProbeResult:
        del media
        return MediaProbeResult(
            duration_seconds=4.0,
            width=720,
            height=1280,
            has_audio=False,
            video_codec="h264",
        )


class _SpyReservation:
    attempt_id = None
    kind = "submit"
    submission = None
    credits_reserved = None


class _SpyJournal:
    def __init__(self) -> None:
        self.completed: list[dict[str, Any]] = []

    async def reserve_video_submit(self, *args: Any, **kwargs: Any) -> _SpyReservation:
        del args, kwargs
        return _SpyReservation()

    async def record_submitted(self, *args: Any, **kwargs: Any) -> None:
        del args, kwargs

    async def record_provider_completed(
        self, project_id: Any, step_key: str, payload: dict[str, Any]
    ) -> None:
        del project_id, step_key
        self.completed.append(payload)


def _make_shot_and_version(
    project: VideoProject,
    *,
    shot_id: Any,
    model_id: str,
) -> tuple[VideoShot, VideoShotVersion]:
    now = datetime.now(UTC)
    shot = VideoShot(
        id=shot_id,
        project_id=project.id,
        position=1,
        visual_prompt="Glossy white bottle washer on counter",
        voiceover_text="Countertop bottle washer format",
        caption_text="Countertop bottle washer format",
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
        prompt_snapshot="Glossy white bottle washer on counter",
        voiceover_snapshot="Countertop bottle washer format",
        caption_snapshot="Countertop bottle washer format",
        duration_seconds=4,
        requested_provider_duration_seconds=4,
        bound_fact_ids_snapshot=(),
        model=model_id,
        resolution="720p",
        aspect_ratio="9:16",
        seed=None,
        consistency_mode="text_only",
        degraded_fields=(),
        input_digest="a" * 64,
        idempotency_key=f"w6fix12-{uuid4().hex[:12]}",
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
    return shot, version


class _NeverCancelled:
    async def is_cancelled(self, project_id: Any, *, shot_id: Any = None) -> bool:
        del project_id, shot_id
        return False


def _make_shot_executor(
    tmp_path: Path,
    *,
    spy: _SpyVideoProvider,
    journal: _SpyJournal,
    bundle: FactSnapshotBundle | None,
) -> VideoShotExecutor:
    async def _fact_loader(project: VideoProject) -> FactSnapshotBundle | None:
        del project
        return bundle

    return VideoShotExecutor(
        session_factory=lambda: _StubSessionCtx(),  # type: ignore[arg-type]
        video_provider=spy,
        intake=_FakeIntake(),  # type: ignore[arg-type]
        probe=_FakeProbe(),  # type: ignore[arg-type]
        assembler=object(),  # type: ignore[arg-type]
        journal=journal,  # type: ignore[arg-type]
        output_root=tmp_path,
        poll_interval_seconds=0.01,
        max_polls=3,
        requeue_on_poll_pending=False,
        fact_loader=_fact_loader if bundle is not None else None,
        cancellation_check=_NeverCancelled(),  # type: ignore[arg-type]
    )


def _make_project_executor(
    tmp_path: Path,
    *,
    spy: _SpyVideoProvider,
    journal: _SpyJournal,
) -> VideoProjectStepExecutor:
    class _DummyText:
        provider_label = "fake-text"

    return VideoProjectStepExecutor(
        text_provider=_DummyText(),  # type: ignore[arg-type]
        video_provider=spy,
        intake=_FakeIntake(),  # type: ignore[arg-type]
        probe=_FakeProbe(),  # type: ignore[arg-type]
        assembler=object(),  # type: ignore[arg-type]
        journal=journal,  # type: ignore[arg-type]
        output_root=tmp_path,
        poll_interval_seconds=0.01,
    )


async def _allow_paid(_op: str) -> None:
    return None


@pytest.mark.asyncio
async def test_shot_executor_t1_seamless_true_uses_first_frame(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """1. Shot executor T1 + attested seamless_extension=True uses first_frame."""
    monkeypatch.setattr(settings, "paid_calls_enabled", True)
    monkeypatch.setattr(vse_mod, "ensure_paid_calls_enabled", _allow_paid)

    clean_uri, entry = _make_attested_entry(seamless_extension=True)
    bundle = _make_bundle()
    shot_id = uuid4()
    project = VideoProject.create(
        scene=SceneKey.S1_PRODUCT_DIRECT,
        title="T1 Seamless True",
        brief={
            "product_name": "Momcozy KleanPal Pro",
            "selling_points": ["Countertop bottle washer format"],
            "usage_scene": "kitchen",
            "tone": "warm",
            "aspect_ratio": "9:16",
            "duration_seconds": 4,
            "product_image_hygiene": [entry],
            "shot_routing_metadata": {
                str(shot_id): {
                    "execution_class": ShotExecutionClass.T1_PRODUCT_HERO_I2V.value,
                    "camera": "slow push-in",
                }
            },
        },
        product_id=bundle.product_id,
        fact_snapshot_id=bundle.snapshot.id,
        fact_binding_mode=FactBindingMode.BOUND,
        selected_fact_ids=tuple(bundle.selected_facts.keys()),
    )
    shot, version = _make_shot_and_version(project, shot_id=shot_id, model_id="kling-video-v4")
    shot_dir = tmp_path / "shots" / str(shot.id) / "v1"
    shot_dir.mkdir(parents=True, exist_ok=True)

    spy = _SpyVideoProvider()
    journal = _SpyJournal()
    executor = _make_shot_executor(tmp_path, spy=spy, journal=journal, bundle=bundle)
    result = await executor._execute_shot_video(
        project=project,
        shot=shot,
        version=version,
        model_id="kling-video-v4",
        resolution="720p",
        aspect_ratio="9:16",
        limits=BudgetLimits(),
        shot_dir=shot_dir,
    )

    assert result is not None
    assert len(spy.requests) == 1
    assert spy.requests[0].first_frame_url == clean_uri
    assert spy.requests[0].reference_image_urls == []
    assert result["consistency_mode"] == "first_frame"
    assert result["fallback_reason"] is None
    assert journal.completed[-1]["consistency_mode"] == "first_frame"
    assert journal.completed[-1]["fallback_reason"] is None


@pytest.mark.asyncio
async def test_shot_executor_t1_seamless_false_degrades_to_reference_images_and_records_fallback_reason(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """2. Shot executor T1 + attested seamless_extension=False degrades with fallback_reason."""
    monkeypatch.setattr(settings, "paid_calls_enabled", True)
    monkeypatch.setattr(vse_mod, "ensure_paid_calls_enabled", _allow_paid)

    clean_uri, entry = _make_attested_entry(
        bg_rgb=(155, 130, 100),
        seamless_extension=False,
    )
    bundle = _make_bundle()
    shot_id = uuid4()
    project = VideoProject.create(
        scene=SceneKey.S1_PRODUCT_DIRECT,
        title="T1 Seamless False",
        brief={
            "product_name": "Momcozy KleanPal Pro",
            "selling_points": ["Countertop bottle washer format"],
            "usage_scene": "kitchen",
            "tone": "warm",
            "aspect_ratio": "9:16",
            "duration_seconds": 4,
            "product_image_hygiene": [entry],
            "shot_routing_metadata": {
                str(shot_id): {
                    "execution_class": ShotExecutionClass.T1_PRODUCT_HERO_I2V.value,
                    "camera": "slow push-in",
                }
            },
        },
        product_id=bundle.product_id,
        fact_snapshot_id=bundle.snapshot.id,
        fact_binding_mode=FactBindingMode.BOUND,
        selected_fact_ids=tuple(bundle.selected_facts.keys()),
    )

    # Model supporting reference_images (kling-video-v4)
    shot, version = _make_shot_and_version(project, shot_id=shot_id, model_id="kling-video-v4")
    shot_dir = tmp_path / "shots" / str(shot.id) / "v1"
    shot_dir.mkdir(parents=True, exist_ok=True)
    spy = _SpyVideoProvider()
    journal = _SpyJournal()
    executor = _make_shot_executor(tmp_path, spy=spy, journal=journal, bundle=bundle)
    result = await executor._execute_shot_video(
        project=project,
        shot=shot,
        version=version,
        model_id="kling-video-v4",
        resolution="720p",
        aspect_ratio="9:16",
        limits=BudgetLimits(),
        shot_dir=shot_dir,
    )
    assert result is not None
    assert spy.requests[0].first_frame_url is None
    assert spy.requests[0].reference_image_urls == [clean_uri]
    assert result["consistency_mode"] == "reference_images"
    assert "first_frame_url" in result["degraded_fields"]
    assert result["fallback_reason"] == "first_frame_aspect_mismatch"
    assert result["reference_image_fallback_reason"] == "first_frame_aspect_mismatch"
    assert journal.completed[-1]["fallback_reason"] == "first_frame_aspect_mismatch"
    assert journal.completed[-1]["reference_image_fallback_reason"] == "first_frame_aspect_mismatch"

    # Model without reference_images (kling-video-v3)
    shot_v3, ver_v3 = _make_shot_and_version(project, shot_id=shot_id, model_id="kling-video-v3")
    res_v3 = await executor._execute_shot_video(
        project=project,
        shot=shot_v3,
        version=ver_v3,
        model_id="kling-video-v3",
        resolution="720p",
        aspect_ratio="9:16",
        limits=BudgetLimits(),
        shot_dir=shot_dir,
    )
    assert res_v3 is not None
    assert spy.requests[1].first_frame_url is None
    assert spy.requests[1].reference_image_urls == []
    assert res_v3["consistency_mode"] == "text_only"
    assert res_v3["fallback_reason"] == "first_frame_aspect_mismatch"
    assert journal.completed[-1]["fallback_reason"] == "first_frame_aspect_mismatch"


@pytest.mark.asyncio
async def test_legacy_hygiene_record_missing_seamless_extension_defaults_to_false(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """3. Legacy hygiene record without seamless_extension key defaults to False."""
    monkeypatch.setattr(settings, "paid_calls_enabled", True)
    monkeypatch.setattr(vse_mod, "ensure_paid_calls_enabled", _allow_paid)

    clean_uri, entry = _make_attested_entry(include_seamless_key=False)
    assert "seamless_extension" not in entry
    bundle = _make_bundle()
    brief: dict[str, Any] = {
        "product_name": "Momcozy KleanPal Pro",
        "product_image_hygiene": [entry],
    }
    spec = build_product_subject_spec(
        snapshot=bundle.snapshot,
        selected_facts=list(bundle.selected_facts.values()),
        excluded_facts={},
        brief=brief,
        is_bound=True,
    )
    assert spec is not None
    assert spec.primary_image_url == clean_uri
    assert spec.primary_image_seamless_extension is False

    shot_id = uuid4()
    project = VideoProject.create(
        scene=SceneKey.S1_PRODUCT_DIRECT,
        title="Legacy Missing Seamless",
        brief={
            "product_name": "Momcozy KleanPal Pro",
            "selling_points": ["Countertop bottle washer format"],
            "usage_scene": "kitchen",
            "tone": "warm",
            "aspect_ratio": "9:16",
            "duration_seconds": 4,
            "product_image_hygiene": [entry],
            "shot_routing_metadata": {
                str(shot_id): {
                    "execution_class": ShotExecutionClass.T1_PRODUCT_HERO_I2V.value,
                    "camera": "slow push-in",
                }
            },
        },
        product_id=bundle.product_id,
        fact_snapshot_id=bundle.snapshot.id,
        fact_binding_mode=FactBindingMode.BOUND,
        selected_fact_ids=tuple(bundle.selected_facts.keys()),
    )
    shot, version = _make_shot_and_version(project, shot_id=shot_id, model_id="kling-video-v4")
    shot_dir = tmp_path / "shots" / str(shot.id) / "v1"
    shot_dir.mkdir(parents=True, exist_ok=True)
    spy = _SpyVideoProvider()
    journal = _SpyJournal()
    executor = _make_shot_executor(tmp_path, spy=spy, journal=journal, bundle=bundle)
    result = await executor._execute_shot_video(
        project=project,
        shot=shot,
        version=version,
        model_id="kling-video-v4",
        resolution="720p",
        aspect_ratio="9:16",
        limits=BudgetLimits(),
        shot_dir=shot_dir,
    )

    assert result is not None
    assert spy.requests[0].first_frame_url is None
    assert spy.requests[0].reference_image_urls == [clean_uri]
    assert result["consistency_mode"] == "reference_images"
    assert result["fallback_reason"] == "first_frame_aspect_mismatch"


@pytest.mark.asyncio
async def test_two_records_unattested_seamless_a_and_attested_non_seamless_b_never_borrows_flag(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """4. Seamless flag MUST come from the exact attested record supplying primary_image_url."""
    monkeypatch.setattr(settings, "paid_calls_enabled", True)
    monkeypatch.setattr(vse_mod, "ensure_paid_calls_enabled", _allow_paid)

    _uri_a, entry_a = _make_attested_entry(
        bg_rgb=(255, 255, 255),
        seamless_extension=True,
        attested=False,
    )
    uri_b, entry_b = _make_attested_entry(
        bg_rgb=(150, 140, 130),
        seamless_extension=False,
        attested=True,
    )
    bundle = _make_bundle()
    brief = {
        "product_name": "Momcozy KleanPal Pro",
        "product_image_hygiene": [entry_a, entry_b],
    }
    # Existing 2-tuple return signature stays intact.
    selected_url, selected_reason = select_primary_product_image(brief=brief)
    assert (selected_url, selected_reason) == (uri_b, None)

    spec = build_product_subject_spec(
        snapshot=bundle.snapshot,
        selected_facts=list(bundle.selected_facts.values()),
        excluded_facts={},
        brief=brief,
        is_bound=True,
    )
    assert spec is not None
    assert spec.primary_image_url == uri_b
    assert spec.primary_image_seamless_extension is False

    # Reverse order: two attested records (first non-seamless, second seamless) -> selects first, flag False.
    uri_c, entry_c = _make_attested_entry(
        bg_rgb=(245, 245, 245),
        seamless_extension=True,
        attested=True,
    )
    assert uri_c != uri_b
    spec_rev = build_product_subject_spec(
        snapshot=bundle.snapshot,
        selected_facts=list(bundle.selected_facts.values()),
        excluded_facts={},
        brief={
            "product_name": "Momcozy KleanPal Pro",
            "product_image_hygiene": [entry_b, entry_c],
        },
        is_bound=True,
    )
    assert spec_rev is not None
    assert spec_rev.primary_image_url == uri_b
    assert spec_rev.primary_image_seamless_extension is False

    # No-image and unattested-only briefs default to False.
    spec_empty = build_product_subject_spec(
        snapshot=bundle.snapshot,
        selected_facts=list(bundle.selected_facts.values()),
        excluded_facts={},
        brief={"product_name": "Momcozy KleanPal Pro"},
        is_bound=True,
    )
    assert spec_empty is not None
    assert spec_empty.primary_image_url is None
    assert spec_empty.primary_image_seamless_extension is False

    spec_unattested = build_product_subject_spec(
        snapshot=bundle.snapshot,
        selected_facts=list(bundle.selected_facts.values()),
        excluded_facts={},
        brief={"product_name": "Momcozy KleanPal Pro", "product_image_hygiene": [entry_a]},
        is_bound=True,
    )
    assert spec_unattested is not None
    assert spec_unattested.primary_image_url is None
    assert spec_unattested.primary_image_seamless_extension is False

    shot_id = uuid4()
    project = VideoProject.create(
        scene=SceneKey.S1_PRODUCT_DIRECT,
        title="No Flag Borrowing",
        brief={
            "product_name": "Momcozy KleanPal Pro",
            "selling_points": ["Countertop bottle washer format"],
            "usage_scene": "kitchen",
            "tone": "warm",
            "aspect_ratio": "9:16",
            "duration_seconds": 4,
            "product_image_hygiene": [entry_a, entry_b],
            "shot_routing_metadata": {
                str(shot_id): {
                    "execution_class": ShotExecutionClass.T1_PRODUCT_HERO_I2V.value,
                    "camera": "slow push-in",
                }
            },
        },
        product_id=bundle.product_id,
        fact_snapshot_id=bundle.snapshot.id,
        fact_binding_mode=FactBindingMode.BOUND,
        selected_fact_ids=tuple(bundle.selected_facts.keys()),
    )
    shot, version = _make_shot_and_version(project, shot_id=shot_id, model_id="kling-video-v4")
    shot_dir = tmp_path / "shots" / str(shot.id) / "v1"
    shot_dir.mkdir(parents=True, exist_ok=True)
    spy = _SpyVideoProvider()
    journal = _SpyJournal()
    executor = _make_shot_executor(tmp_path, spy=spy, journal=journal, bundle=bundle)
    result = await executor._execute_shot_video(
        project=project,
        shot=shot,
        version=version,
        model_id="kling-video-v4",
        resolution="720p",
        aspect_ratio="9:16",
        limits=BudgetLimits(),
        shot_dir=shot_dir,
    )
    assert result is not None
    assert spy.requests[0].first_frame_url is None
    assert spy.requests[0].reference_image_urls == [uri_b]
    assert result["consistency_mode"] == "reference_images"
    assert result["fallback_reason"] == "first_frame_aspect_mismatch"


@pytest.mark.asyncio
async def test_project_executor_explicit_first_frame_url_t1_keeps_first_frame_and_product_image_wiring(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """5. Project executor: explicit user first_frame keeps first_frame; otherwise uses product record flag."""
    monkeypatch.setattr(vpe_mod, "ensure_paid_calls_enabled", _allow_paid)
    bundle = _make_bundle()

    # Case A: explicit user keyframe + T1 + non-seamless product image -> STILL uses explicit first_frame.
    _prod_uri_false, entry_false = _make_attested_entry(
        bg_rgb=(150, 140, 130),
        seamless_extension=False,
    )
    keyframe_png = make_synthetic_png(64, 80, bg_rgb=(20, 40, 80))
    explicit_keyframe_uri = "data:image/png;base64," + base64.b64encode(keyframe_png).decode("ascii")

    project_a = VideoProject.create(
        scene=SceneKey.S1_PRODUCT_DIRECT,
        title="Project Explicit First Frame",
        brief={
            "product_name": "Momcozy KleanPal Pro",
            "selling_points": ["Countertop bottle washer format"],
            "usage_scene": "kitchen",
            "tone": "warm",
            "aspect_ratio": "9:16",
            "duration_seconds": 4,
            "shot_execution_class": ShotExecutionClass.T1_PRODUCT_HERO_I2V.value,
            "product_image_hygiene": [entry_false],
        },
        product_id=bundle.product_id,
        fact_snapshot_id=bundle.snapshot.id,
        fact_binding_mode=FactBindingMode.BOUND,
        selected_fact_ids=tuple(bundle.selected_facts.keys()),
    )
    kf_rel = f"{project_a.id}/images/keyframe_images-1.png"
    kf_abs = tmp_path / kf_rel
    kf_abs.parent.mkdir(parents=True, exist_ok=True)
    kf_abs.write_bytes(keyframe_png)

    kf_idx = next(i for i, s in enumerate(project_a.steps) if s.key is StepKey.KEYFRAME_IMAGES)
    clip_idx = next(i for i, s in enumerate(project_a.steps) if s.key is StepKey.SEEDANCE_CLIPS)
    steps_a = list(project_a.steps)
    steps_a[kf_idx] = replace(
        steps_a[kf_idx],
        output={
            "step": StepKey.KEYFRAME_IMAGES.value,
            "data": {"images": [{"storage_path": kf_rel, "mime_type": "image/png"}]},
        },
    )
    project_a = replace(project_a, steps=tuple(steps_a), current_step_index=clip_idx)
    spy_a = _SpyVideoProvider()
    journal_a = _SpyJournal()
    exec_a = _make_project_executor(tmp_path, spy=spy_a, journal=journal_a)
    out_a = await exec_a._video(project_a, project_a.steps[clip_idx], fact_bundle=bundle)
    assert spy_a.requests[0].first_frame_url == explicit_keyframe_uri
    assert out_a["data"]["consistency_mode"] == "first_frame"
    assert out_a["data"]["fallback_reason"] is None
    assert journal_a.completed[-1]["fallback_reason"] is None

    # Case B: no explicit first_frame + T1 + attested seamless product image -> first_frame.
    prod_uri_true, entry_true = _make_attested_entry(
        bg_rgb=(255, 255, 255),
        seamless_extension=True,
    )
    project_b = VideoProject.create(
        scene=SceneKey.S1_PRODUCT_DIRECT,
        title="Project Product Seamless True",
        brief={
            "product_name": "Momcozy KleanPal Pro",
            "selling_points": ["Countertop bottle washer format"],
            "usage_scene": "kitchen",
            "tone": "warm",
            "aspect_ratio": "9:16",
            "duration_seconds": 4,
            "shot_execution_class": ShotExecutionClass.T1_PRODUCT_HERO_I2V.value,
            "product_image_hygiene": [entry_true],
        },
        product_id=bundle.product_id,
        fact_snapshot_id=bundle.snapshot.id,
        fact_binding_mode=FactBindingMode.BOUND,
        selected_fact_ids=tuple(bundle.selected_facts.keys()),
    )
    step_b = next(s for s in project_b.steps if s.key is StepKey.SEEDANCE_CLIPS)
    spy_b = _SpyVideoProvider()
    journal_b = _SpyJournal()
    exec_b = _make_project_executor(tmp_path, spy=spy_b, journal=journal_b)
    out_b = await exec_b._video(project_b, step_b, fact_bundle=bundle)
    assert spy_b.requests[0].first_frame_url == prod_uri_true
    assert spy_b.requests[0].reference_image_urls == []
    assert out_b["data"]["consistency_mode"] == "first_frame"
    assert out_b["data"]["fallback_reason"] is None
    assert journal_b.completed[-1]["fallback_reason"] is None

    # Case C: no explicit first_frame + T1 + attested non-seamless product image -> reference_images + fallback_reason.
    project_c = VideoProject.create(
        scene=SceneKey.S1_PRODUCT_DIRECT,
        title="Project Product Seamless False",
        brief={
            "product_name": "Momcozy KleanPal Pro",
            "selling_points": ["Countertop bottle washer format"],
            "usage_scene": "kitchen",
            "tone": "warm",
            "aspect_ratio": "9:16",
            "duration_seconds": 4,
            "shot_execution_class": ShotExecutionClass.T1_PRODUCT_HERO_I2V.value,
            "product_image_hygiene": [entry_false],
        },
        product_id=bundle.product_id,
        fact_snapshot_id=bundle.snapshot.id,
        fact_binding_mode=FactBindingMode.BOUND,
        selected_fact_ids=tuple(bundle.selected_facts.keys()),
    )
    step_c = next(s for s in project_c.steps if s.key is StepKey.SEEDANCE_CLIPS)
    spy_c = _SpyVideoProvider()
    journal_c = _SpyJournal()
    exec_c = _make_project_executor(tmp_path, spy=spy_c, journal=journal_c)
    out_c = await exec_c._video(project_c, step_c, fact_bundle=bundle)
    assert spy_c.requests[0].first_frame_url is None
    assert spy_c.requests[0].reference_image_urls == [_prod_uri_false]
    assert out_c["data"]["consistency_mode"] == "reference_images"
    assert out_c["data"]["fallback_reason"] == "first_frame_aspect_mismatch"
    assert journal_c.completed[-1]["fallback_reason"] == "first_frame_aspect_mismatch"


@pytest.mark.asyncio
async def test_non_t1_shots_t2_and_t3_behavior_unchanged_and_unbound_spec_none(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """6. T2/T3 shots behave identically regardless of seamless_extension; unbound T1 has no spec."""
    monkeypatch.setattr(settings, "paid_calls_enabled", True)
    monkeypatch.setattr(vse_mod, "ensure_paid_calls_enabled", _allow_paid)
    bundle = _make_bundle()

    for seamless in (True, False):
        clean_uri, entry = _make_attested_entry(
            bg_rgb=(255, 255, 255) if seamless else (150, 140, 130),
            seamless_extension=seamless,
        )
        # T2_HAND_INTERACTION_MID
        shot_id_t2 = uuid4()
        proj_t2 = VideoProject.create(
            scene=SceneKey.S1_PRODUCT_DIRECT,
            title=f"T2 seamless={seamless}",
            brief={
                "product_name": "Momcozy KleanPal Pro",
                "selling_points": ["Countertop bottle washer format"],
                "usage_scene": "kitchen",
                "tone": "warm",
                "aspect_ratio": "9:16",
                "duration_seconds": 4,
                "product_image_hygiene": [entry],
                "shot_routing_metadata": {
                    str(shot_id_t2): {
                        "execution_class": ShotExecutionClass.T2_HAND_INTERACTION_MID.value,
                        "camera": "slow push-in",
                    }
                },
            },
            product_id=bundle.product_id,
            fact_snapshot_id=bundle.snapshot.id,
            fact_binding_mode=FactBindingMode.BOUND,
            selected_fact_ids=tuple(bundle.selected_facts.keys()),
        )
        shot_t2, ver_t2 = _make_shot_and_version(proj_t2, shot_id=shot_id_t2, model_id="kling-video-v4")
        shot_dir = tmp_path / "shots" / str(shot_t2.id) / "v1"
        shot_dir.mkdir(parents=True, exist_ok=True)
        spy_t2 = _SpyVideoProvider()
        journal_t2 = _SpyJournal()
        exec_t2 = _make_shot_executor(tmp_path, spy=spy_t2, journal=journal_t2, bundle=bundle)
        res_t2 = await exec_t2._execute_shot_video(
            project=proj_t2,
            shot=shot_t2,
            version=ver_t2,
            model_id="kling-video-v4",
            resolution="720p",
            aspect_ratio="9:16",
            limits=BudgetLimits(),
            shot_dir=shot_dir,
        )
        assert res_t2 is not None
        assert spy_t2.requests[0].first_frame_url is None
        assert spy_t2.requests[0].reference_image_urls == [clean_uri]
        assert res_t2["consistency_mode"] == "reference_images"
        assert res_t2["fallback_reason"] is None

        # T3_WORN_CONCEALED_LIFESTYLE
        shot_id_t3 = uuid4()
        proj_t3 = VideoProject.create(
            scene=SceneKey.S1_PRODUCT_DIRECT,
            title=f"T3 seamless={seamless}",
            brief={
                "product_name": "Momcozy KleanPal Pro",
                "selling_points": ["Countertop bottle washer format"],
                "usage_scene": "living room",
                "tone": "warm",
                "aspect_ratio": "9:16",
                "duration_seconds": 4,
                "product_image_hygiene": [entry],
                "shot_routing_metadata": {
                    str(shot_id_t3): {
                        "execution_class": ShotExecutionClass.T3_WORN_CONCEALED_LIFESTYLE.value,
                        "camera": "subtle lateral tracking shot",
                    }
                },
            },
            product_id=bundle.product_id,
            fact_snapshot_id=bundle.snapshot.id,
            fact_binding_mode=FactBindingMode.BOUND,
            selected_fact_ids=tuple(bundle.selected_facts.keys()),
        )
        shot_t3, ver_t3 = _make_shot_and_version(proj_t3, shot_id=shot_id_t3, model_id="kling-video-v4")
        shot_dir_t3 = tmp_path / "shots" / str(shot_t3.id) / "v1"
        shot_dir_t3.mkdir(parents=True, exist_ok=True)
        spy_t3 = _SpyVideoProvider()
        journal_t3 = _SpyJournal()
        exec_t3 = _make_shot_executor(tmp_path, spy=spy_t3, journal=journal_t3, bundle=bundle)
        res_t3 = await exec_t3._execute_shot_video(
            project=proj_t3,
            shot=shot_t3,
            version=ver_t3,
            model_id="kling-video-v4",
            resolution="720p",
            aspect_ratio="9:16",
            limits=BudgetLimits(),
            shot_dir=shot_dir_t3,
        )
        assert res_t3 is not None
        assert spy_t3.requests[0].first_frame_url is None
        assert spy_t3.requests[0].reference_image_urls == []
        assert res_t3["consistency_mode"] == "text_only"
        assert res_t3["fallback_reason"] is None

    # Unbound (EXEMPT, subject_spec is None) with T1
    shot_id_u = uuid4()
    proj_u = VideoProject.create(
        scene=SceneKey.S1_PRODUCT_DIRECT,
        title="Unbound T1",
        brief={
            "product_name": "Sample",
            "selling_points": ["demo"],
            "usage_scene": "studio",
            "tone": "warm",
            "aspect_ratio": "9:16",
            "duration_seconds": 4,
            "shot_routing_metadata": {
                str(shot_id_u): {
                    "execution_class": ShotExecutionClass.T1_PRODUCT_HERO_I2V.value,
                    "camera": "slow push-in",
                }
            },
        },
        fact_binding_mode=FactBindingMode.EXEMPT,
    )
    shot_u, ver_u = _make_shot_and_version(proj_u, shot_id=shot_id_u, model_id="kling-video-v4")
    shot_dir_u = tmp_path / "shots" / str(shot_u.id) / "v1"
    shot_dir_u.mkdir(parents=True, exist_ok=True)
    spy_u = _SpyVideoProvider()
    journal_u = _SpyJournal()
    exec_u = _make_shot_executor(tmp_path, spy=spy_u, journal=journal_u, bundle=None)
    res_u = await exec_u._execute_shot_video(
        project=proj_u,
        shot=shot_u,
        version=ver_u,
        model_id="kling-video-v4",
        resolution="720p",
        aspect_ratio="9:16",
        limits=BudgetLimits(),
        shot_dir=shot_dir_u,
    )
    assert res_u is not None
    assert spy_u.requests[0].first_frame_url is None
    assert spy_u.requests[0].reference_image_urls == []
    assert res_u["consistency_mode"] == "text_only"
    assert res_u["fallback_reason"] is None
