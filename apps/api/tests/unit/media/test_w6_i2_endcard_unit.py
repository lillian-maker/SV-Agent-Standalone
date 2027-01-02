"""W6-I2 unit tests (non-FFmpeg): endcard command builder & T6 zero-outbound executor routing."""

from __future__ import annotations

import base64
import hashlib
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from uuid import uuid4

import pytest

from app.adapters.media.ffmpeg_endcard import (
    EndcardRenderError,
    EndcardRenderRequest,
    EndcardRenderResult,
    build_endcard_ffmpeg_args,
)
from app.application.video_shot_executor import VideoShotExecutor
from app.domain.video.asset_hygiene import AssetHygieneGrade, make_synthetic_png
from app.domain.video.budget import BudgetLimits
from app.domain.video.consistency import ShotExecutionClass
from app.domain.video.projects import FactBindingMode, VideoProject
from app.domain.video.scenes import SceneKey
from app.domain.video.shots import ShotStatus, TransitionType, VideoShot, VideoShotVersion


def test_build_endcard_ffmpeg_args_structure(tmp_path: Path) -> None:
    img = tmp_path / "clean.png"
    img.write_bytes(make_synthetic_png(64, 64))
    out = tmp_path / "endcard.mp4"
    ass = tmp_path / "overlay.ass"
    ass.write_text("[Script Info]\nTitle: Endcard\n", encoding="utf-8")

    args = build_endcard_ffmpeg_args(
        EndcardRenderRequest(
            image_path=img,
            output_path=out,
            duration_seconds=4.0,
            width=720,
            height=1280,
            fps=30,
            zoom_ratio=0.05,
            headline_text="Momcozy KleanPal Pro",
            cta_text="Tap below to shop",
        ),
        ass_path=ass,
    )
    assert "-i" in args and str(img.resolve()) in args
    assert "-loop" not in args  # zoompan runs on a single input frame without hanging
    vf = args[args.index("-vf") + 1]
    assert "zoompan=" in vf
    assert "s=720x1280" in vf
    assert "fps=30" in vf
    assert "ass=" in vf
    assert "-an" in args
    assert "libx264" in args
    assert str(out.resolve()) == args[-1]


def test_build_endcard_rejects_missing_image_or_bad_duration(tmp_path: Path) -> None:
    with pytest.raises(EndcardRenderError):
        build_endcard_ffmpeg_args(
            EndcardRenderRequest(
                image_path=tmp_path / "missing.png",
                output_path=tmp_path / "out.mp4",
                duration_seconds=4.0,
            )
        )
    img = tmp_path / "ok.png"
    img.write_bytes(make_synthetic_png(32, 32))
    with pytest.raises(EndcardRenderError):
        build_endcard_ffmpeg_args(
            EndcardRenderRequest(
                image_path=img,
                output_path=tmp_path / "out.mp4",
                duration_seconds=0.0,
            )
        )


@dataclass
class _StubSessionCtx:
    async def __aenter__(self) -> Any:
        return self

    async def __aexit__(self, *_: object) -> None:
        return None

    def begin(self) -> _StubSessionCtx:
        return self


async def test_t6_shot_executes_local_endcard_with_zero_outbound_provider_calls(
    tmp_path: Path,
) -> None:
    clean_png = make_synthetic_png(64, 80, bg_rgb=(250, 248, 245))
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

    class _FakeEndcardRenderer:
        def __init__(self) -> None:
            self.requests: list[EndcardRenderRequest] = []

        async def render(self, request: EndcardRenderRequest) -> EndcardRenderResult:
            self.requests.append(request)
            payload = b"fake-endcard-mp4"
            request.output_path.parent.mkdir(parents=True, exist_ok=True)
            request.output_path.write_bytes(payload)
            return EndcardRenderResult(
                path=request.output_path,
                sha256=hashlib.sha256(payload).hexdigest(),
                size_bytes=len(payload),
                duration_seconds=request.duration_seconds,
                width=request.width,
                height=request.height,
                video_codec="h264",
            )

    journal = _BlockingJournal()
    renderer = _FakeEndcardRenderer()
    executor = VideoShotExecutor(
        session_factory=lambda: _StubSessionCtx(),  # type: ignore[arg-type]
        video_provider=_BlockingVideoProvider(),  # type: ignore[arg-type]
        intake=object(),  # type: ignore[arg-type]
        probe=object(),  # type: ignore[arg-type]
        assembler=object(),  # type: ignore[arg-type]
        journal=journal,  # type: ignore[arg-type]
        output_root=tmp_path,
        endcard_renderer=renderer,  # type: ignore[call-arg]
    )

    now = datetime.now(UTC)
    shot_id = uuid4()
    project = VideoProject.create(
        scene=SceneKey.S1_PRODUCT_DIRECT,
        title="Momcozy T6 Test",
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
        visual_prompt="Static packshot endcard",
        voiceover_text="Tap below.",
        caption_text="Tap below.",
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
        prompt_snapshot="Static packshot endcard",
        voiceover_snapshot="Tap below.",
        caption_snapshot="Tap below.",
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
        idempotency_key="t6-test-v1",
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
    assert result["cancelled"] is False
    assert result["consistency_mode"] == "local_ffmpeg"
    assert result["credits_settled"] == 0
    assert result["provider_duration_seconds"] is None
    assert len(renderer.requests) == 1
    assert renderer.requests[0].headline_text == "Momcozy KleanPal Pro"
    assert renderer.requests[0].cta_text == "Tap below to shop"
    assert (tmp_path / result["storage_path"]).is_file()
    assert journal.events[-1]["consistency_mode"] == "local_ffmpeg"
    assert journal.events[-1]["provider"] == "local_ffmpeg"


def _make_t6_fixture(
    tmp_path: Path,
    *,
    brief_extra: dict[str, Any],
    shot_meta: dict[str, Any],
) -> tuple[VideoShotExecutor, VideoProject, VideoShot, VideoShotVersion, Path, list[EndcardRenderRequest]]:
    class _BlockingVideoProvider:
        provider_label = "tokenhub"

        async def submit(self, request: Any) -> Any:
            raise AssertionError(f"Outbound video provider call forbidden for T6: {request}")

        async def get_status(self, submission: Any) -> Any:
            raise AssertionError(f"Outbound video status call forbidden for T6: {submission}")

    class _BlockingJournal:
        async def reserve_video_submit(self, *args: Any, **kwargs: Any) -> Any:
            raise AssertionError("Paid video reserve forbidden for T6 local endcard!")

        async def record_provider_completed(
            self, project_id: Any, step_key: str, payload: dict[str, Any]
        ) -> None:
            del project_id, step_key, payload

    rendered_requests: list[EndcardRenderRequest] = []

    class _SpyEndcardRenderer:
        async def render(self, request: EndcardRenderRequest) -> EndcardRenderResult:
            rendered_requests.append(request)
            payload = b"fake-endcard-mp4"
            request.output_path.parent.mkdir(parents=True, exist_ok=True)
            request.output_path.write_bytes(payload)
            return EndcardRenderResult(
                path=request.output_path,
                sha256=hashlib.sha256(payload).hexdigest(),
                size_bytes=len(payload),
                duration_seconds=request.duration_seconds,
                width=request.width,
                height=request.height,
                video_codec="h264",
            )

    out_root = tmp_path / "out"
    out_root.mkdir(parents=True, exist_ok=True)
    executor = VideoShotExecutor(
        session_factory=lambda: _StubSessionCtx(),  # type: ignore[arg-type]
        video_provider=_BlockingVideoProvider(),  # type: ignore[arg-type]
        intake=object(),  # type: ignore[arg-type]
        probe=object(),  # type: ignore[arg-type]
        assembler=object(),  # type: ignore[arg-type]
        journal=_BlockingJournal(),  # type: ignore[arg-type]
        output_root=out_root,
        endcard_renderer=_SpyEndcardRenderer(),  # type: ignore[call-arg]
    )

    now = datetime.now(UTC)
    shot_id = uuid4()
    project = VideoProject.create(
        scene=SceneKey.S1_PRODUCT_DIRECT,
        title="Momcozy T6 Security Test",
        brief={
            "product_name": "Momcozy KleanPal Pro",
            "selling_points": ["wash and dry"],
            "usage_scene": "kitchen",
            "tone": "warm",
            "aspect_ratio": "9:16",
            "duration_seconds": 15,
            **brief_extra,
            "shot_routing_metadata": {
                str(shot_id): {
                    "execution_class": ShotExecutionClass.T6_STATIC_ENDCARD_PACKSHOT.value,
                    **shot_meta,
                },
                "4": {
                    "execution_class": ShotExecutionClass.T6_STATIC_ENDCARD_PACKSHOT.value,
                    **shot_meta,
                },
            },
        },
        now=now,
        fact_binding_mode=FactBindingMode.EXEMPT,
    )
    shot = VideoShot(
        id=shot_id,
        project_id=project.id,
        position=4,
        visual_prompt="Static packshot endcard",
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
        prompt_snapshot="Static packshot endcard",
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
        input_digest="b" * 64,
        idempotency_key=f"t6-sec-{shot_id}",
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
    shot_dir = out_root / "shots" / str(shot.id) / "v1"
    shot_dir.mkdir(parents=True, exist_ok=True)
    return executor, project, shot, version, shot_dir, rendered_requests


async def test_b1_t6_endcard_blocks_unattested_data_uri_in_endcard_image_url(
    tmp_path: Path,
) -> None:
    """B1 red-light: unattested data URI stuffed into endcard_image_url MUST be blocked."""
    from app.application.video_project_executor import StepBlocked
    from app.domain.video.asset_hygiene import IMAGE_CLAIM_ATTESTATION_REQUIRED

    unattested_png = make_synthetic_png(64, 64, bg_rgb=(200, 10, 10))
    unattested_uri = "data:image/png;base64," + base64.b64encode(unattested_png).decode("ascii")

    executor, project, shot, version, shot_dir, rendered = _make_t6_fixture(
        tmp_path,
        brief_extra={},
        shot_meta={"endcard_image_url": unattested_uri},
    )
    with pytest.raises(StepBlocked) as exc_info:
        await executor._execute_shot_video(
            project=project,
            shot=shot,
            version=version,
            model_id="kling-video-v4",
            resolution="720p",
            aspect_ratio="9:16",
            limits=BudgetLimits(),
            shot_dir=shot_dir,
        )
    assert exc_info.value.code == IMAGE_CLAIM_ATTESTATION_REQUIRED
    assert rendered == []


async def test_b1_t6_endcard_blocks_reject_infographic_selector_and_verifies_disk_sha256(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """B1: endcard_image_url only selects attested hygiene records and re-hashes written disk bytes."""
    from app.application.video_project_executor import StepBlocked
    from app.domain.video.asset_hygiene import (
        IMAGE_CLAIM_ATTESTATION_REQUIRED,
        IMAGE_CONTAINS_UNCONFIRMED_CLAIM,
    )

    png_1 = make_synthetic_png(32, 32, bg_rgb=(100, 120, 140))
    uri_1 = "data:image/png;base64," + base64.b64encode(png_1).decode("ascii")
    sha_1 = hashlib.sha256(png_1).hexdigest()

    png_2 = make_synthetic_png(32, 32, bg_rgb=(20, 200, 90))
    uri_2 = "data:image/png;base64," + base64.b64encode(png_2).decode("ascii")
    sha_2 = hashlib.sha256(png_2).hexdigest()

    rejected_png = make_synthetic_png(32, 32, bg_rgb=(220, 30, 30))
    rejected_uri = "data:image/png;base64," + base64.b64encode(rejected_png).decode("ascii")

    # Case A: selector points at REJECT_INFOGRAPHIC record -> IMAGE_CONTAINS_UNCONFIRMED_CLAIM.
    exec_a, proj_a, shot_a, ver_a, dir_a, rendered_a = _make_t6_fixture(
        tmp_path / "case_a",
        brief_extra={
            "product_image_hygiene": [
                {
                    "original_sha256": "1" * 64,
                    "cleaned_sha256": sha_1,
                    "grade": AssetHygieneGrade.CLEANABLE_HERO.value,
                    "cleaned_image_url": uri_1,
                    "claim_free_attested_by": "qa-reviewer",
                    "claim_free_attested_at": "2027-01-02T12:00:00+00:00",
                },
                {
                    "original_sha256": "2" * 64,
                    "cleaned_sha256": hashlib.sha256(rejected_png).hexdigest(),
                    "grade": AssetHygieneGrade.REJECT_INFOGRAPHIC.value,
                    "cleaned_image_url": rejected_uri,
                    "rejection_reason": "infographic_layout",
                },
            ]
        },
        shot_meta={"endcard_image_url": rejected_uri},
    )
    with pytest.raises(StepBlocked) as exc_a:
        await exec_a._execute_shot_video(
            project=proj_a,
            shot=shot_a,
            version=ver_a,
            model_id="kling-video-v4",
            resolution="720p",
            aspect_ratio="9:16",
            limits=BudgetLimits(),
            shot_dir=dir_a,
        )
    assert exc_a.value.code == IMAGE_CONTAINS_UNCONFIRMED_CLAIM
    assert rendered_a == []

    # Case B: selector chooses the 2nd attested hygiene record -> uses exact 2nd PNG bytes.
    exec_b, proj_b, shot_b, ver_b, dir_b, rendered_b = _make_t6_fixture(
        tmp_path / "case_b",
        brief_extra={
            "product_image_hygiene": [
                {
                    "original_sha256": "1" * 64,
                    "cleaned_sha256": sha_1,
                    "grade": AssetHygieneGrade.CLEANABLE_HERO.value,
                    "cleaned_image_url": uri_1,
                    "claim_free_attested_by": "qa-reviewer",
                    "claim_free_attested_at": "2027-01-02T12:00:00+00:00",
                },
                {
                    "original_sha256": "3" * 64,
                    "cleaned_sha256": sha_2,
                    "grade": AssetHygieneGrade.CLEANABLE_HERO.value,
                    "cleaned_image_url": uri_2,
                    "claim_free_attested_by": "qa-reviewer",
                    "claim_free_attested_at": "2027-01-02T12:00:00+00:00",
                },
            ]
        },
        shot_meta={"endcard_image_url": uri_2},
    )
    res_b = await exec_b._execute_shot_video(
        project=proj_b,
        shot=shot_b,
        version=ver_b,
        model_id="kling-video-v4",
        resolution="720p",
        aspect_ratio="9:16",
        limits=BudgetLimits(),
        shot_dir=dir_b,
    )
    assert res_b is not None
    assert len(rendered_b) == 1
    assert rendered_b[0].image_path.read_bytes() == png_2

    # Case C: tamper disk bytes seen by post-write SHA-256 verification -> StepBlocked.
    exec_c, proj_c, shot_c, ver_c, dir_c, rendered_c = _make_t6_fixture(
        tmp_path / "case_c",
        brief_extra={
            "product_image_hygiene": [
                {
                    "original_sha256": "3" * 64,
                    "cleaned_sha256": sha_2,
                    "grade": AssetHygieneGrade.CLEANABLE_HERO.value,
                    "cleaned_image_url": uri_2,
                    "claim_free_attested_by": "qa-reviewer",
                    "claim_free_attested_at": "2027-01-02T12:00:00+00:00",
                }
            ]
        },
        shot_meta={"endcard_image_url": uri_2},
    )
    orig_read_bytes = Path.read_bytes

    def _corrupted_read_bytes(self: Path) -> bytes:
        data = orig_read_bytes(self)
        if self.name == "endcard_source.png":
            return data + b"\x00"
        return data

    monkeypatch.setattr(Path, "read_bytes", _corrupted_read_bytes)
    with pytest.raises(StepBlocked) as exc_c:
        await exec_c._execute_shot_video(
            project=proj_c,
            shot=shot_c,
            version=ver_c,
            model_id="kling-video-v4",
            resolution="720p",
            aspect_ratio="9:16",
            limits=BudgetLimits(),
            shot_dir=dir_c,
        )
    assert exc_c.value.code == IMAGE_CLAIM_ATTESTATION_REQUIRED
    assert rendered_c == []


async def test_b2_t6_endcard_blocks_path_traversal_and_symlink_outside_output_root(
    tmp_path: Path,
) -> None:
    """B2 red-light: path traversal (`output_root/../`) and symlinks MUST NOT be copied into endcards."""
    from app.application.video_project_executor import StepBlocked
    from app.domain.video.asset_hygiene import IMAGE_CLAIM_ATTESTATION_REQUIRED

    secret_png = make_synthetic_png(32, 32, bg_rgb=(255, 0, 255))

    # Case A: literal `output_root/../secret.png` traversal.
    case_a = tmp_path / "trav"
    case_a.mkdir(parents=True, exist_ok=True)
    outside_a = case_a / "secret.png"
    outside_a.write_bytes(secret_png)
    exec_a, proj_a, shot_a, ver_a, dir_a, rendered_a = _make_t6_fixture(
        case_a,
        brief_extra={},
        shot_meta={"endcard_image_url": f"{case_a / 'out'}/../secret.png"},
    )
    with pytest.raises(StepBlocked) as exc_a:
        await exec_a._execute_shot_video(
            project=proj_a,
            shot=shot_a,
            version=ver_a,
            model_id="kling-video-v4",
            resolution="720p",
            aspect_ratio="9:16",
            limits=BudgetLimits(),
            shot_dir=dir_a,
        )
    assert exc_a.value.code == IMAGE_CLAIM_ATTESTATION_REQUIRED
    assert rendered_a == []
    source_a = dir_a / "endcard_source.png"
    assert not (source_a.exists() and source_a.read_bytes() == secret_png)

    # Case B: symlink inside output_root pointing to file outside output_root.
    case_b = tmp_path / "sym"
    case_b.mkdir(parents=True, exist_ok=True)
    outside_b = case_b / "outside.png"
    outside_b.write_bytes(secret_png)
    out_b = case_b / "out"
    out_b.mkdir(parents=True, exist_ok=True)
    symlink_path = out_b / "link.png"
    symlink_path.symlink_to(outside_b)
    exec_b, proj_b, shot_b, ver_b, dir_b, rendered_b = _make_t6_fixture(
        case_b,
        brief_extra={},
        shot_meta={"endcard_image_url": str(symlink_path)},
    )
    with pytest.raises(StepBlocked) as exc_b:
        await exec_b._execute_shot_video(
            project=proj_b,
            shot=shot_b,
            version=ver_b,
            model_id="kling-video-v4",
            resolution="720p",
            aspect_ratio="9:16",
            limits=BudgetLimits(),
            shot_dir=dir_b,
        )
    assert exc_b.value.code == IMAGE_CLAIM_ATTESTATION_REQUIRED
    assert rendered_b == []
