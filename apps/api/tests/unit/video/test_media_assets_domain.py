"""Unit tests for M3-2 Media Asset Library domain logic."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest

from app.domain.video.media_assets import (
    AssetRenditionRole,
    MediaAssetKind,
    MediaAssetReuseRole,
    MediaAssetReviewVerdict,
    MediaAssetRightsStatus,
    MediaAssetStorageStatus,
    MediaAssetValidationError,
    check_asset_downloadable,
    check_asset_reusable,
    effective_rights_status,
    extract_step_asset_descriptors,
    normalize_tags,
)
from app.domain.video.projects import (
    VideoProject,
    VideoProjectStatus,
    VideoProjectStep,
    VideoStepStatus,
)
from app.domain.video.scenes import GateKey, SceneKey, StepKey


def _project() -> VideoProject:
    now = datetime.now(UTC)
    return VideoProject(
        id=uuid4(),
        scene=SceneKey.S1_PRODUCT_DIRECT,
        title="合成测试项目",
        brief={},
        status=VideoProjectStatus.RUNNING,
        steps=(),
        current_step_index=0,
        revision=3,
        created_at=now,
        updated_at=now,
    )


def test_normalize_tags_lowercases_dedupes_and_enforces_limits() -> None:
    assert normalize_tags(["  Hero ", "hero", "Winter", "", "  "]) == ["hero", "winter"]
    with pytest.raises(MediaAssetValidationError):
        normalize_tags(["a" * 49])
    with pytest.raises(MediaAssetValidationError):
        normalize_tags([f"t{i}" for i in range(33)])


def test_effective_rights_status_detects_live_expiry() -> None:
    now = datetime(2026, 12, 26, 12, 0, tzinfo=UTC)
    assert (
        effective_rights_status(
            MediaAssetRightsStatus.AUTHORIZED,
            now - timedelta(seconds=1),
            now=now,
        )
        is MediaAssetRightsStatus.EXPIRED
    )
    assert (
        effective_rights_status(
            MediaAssetRightsStatus.AUTHORIZED,
            now + timedelta(seconds=60),
            now=now,
        )
        is MediaAssetRightsStatus.AUTHORIZED
    )
    assert (
        effective_rights_status(MediaAssetRightsStatus.AUTHORIZED, None, now=now)
        is MediaAssetRightsStatus.AUTHORIZED
    )


def test_download_and_reuse_eligibility_matrix() -> None:
    now = datetime(2026, 12, 26, 12, 0, tzinfo=UTC)
    future = now + timedelta(days=7)
    past = now - timedelta(seconds=1)

    assert check_asset_downloadable(
        storage_status=MediaAssetStorageStatus.AVAILABLE,
        review_verdict=MediaAssetReviewVerdict.PASSED,
        rights_status=MediaAssetRightsStatus.AUTHORIZED,
        rights_expires_at=future,
        now=now,
    ) == (True, None)

    assert check_asset_downloadable(
        storage_status=MediaAssetStorageStatus.MISSING_ARTIFACT,
        review_verdict=MediaAssetReviewVerdict.PASSED,
        rights_status=MediaAssetRightsStatus.AUTHORIZED,
        rights_expires_at=future,
        now=now,
    ) == (False, "MEDIA_ASSET_UNAVAILABLE")

    for bad_verdict in (
        MediaAssetReviewVerdict.PENDING,
        MediaAssetReviewVerdict.NEEDS_REVISION,
        MediaAssetReviewVerdict.REJECTED,
    ):
        assert check_asset_downloadable(
            storage_status=MediaAssetStorageStatus.AVAILABLE,
            review_verdict=bad_verdict,
            rights_status=MediaAssetRightsStatus.AUTHORIZED,
            rights_expires_at=future,
            now=now,
        ) == (False, "MEDIA_ASSET_REVIEW_NOT_PASSED")

    for bad_rights, exp in (
        (MediaAssetRightsStatus.UNVERIFIED, None),
        (MediaAssetRightsStatus.RESTRICTED, future),
        (MediaAssetRightsStatus.REVOKED, future),
        (MediaAssetRightsStatus.EXPIRED, past),
        (MediaAssetRightsStatus.AUTHORIZED, past),
    ):
        assert check_asset_downloadable(
            storage_status=MediaAssetStorageStatus.AVAILABLE,
            review_verdict=MediaAssetReviewVerdict.PASSED,
            rights_status=bad_rights,
            rights_expires_at=exp,
            now=now,
        ) == (False, "MEDIA_ASSET_RIGHTS_BLOCKED")

    assert check_asset_reusable(
        asset_kind=MediaAssetKind.KEYFRAME_IMAGE,
        storage_status=MediaAssetStorageStatus.AVAILABLE,
        review_verdict=MediaAssetReviewVerdict.PASSED,
        rights_status=MediaAssetRightsStatus.AUTHORIZED,
        rights_expires_at=future,
        archived_at=now,
        role=MediaAssetReuseRole.KEYFRAME_REFERENCE,
        now=now,
    ) == (False, "MEDIA_ASSET_ARCHIVED")

    assert check_asset_reusable(
        asset_kind=MediaAssetKind.VOICEOVER_AUDIO,
        storage_status=MediaAssetStorageStatus.AVAILABLE,
        review_verdict=MediaAssetReviewVerdict.PASSED,
        rights_status=MediaAssetRightsStatus.AUTHORIZED,
        rights_expires_at=future,
        archived_at=None,
        role=MediaAssetReuseRole.KEYFRAME_REFERENCE,
        now=now,
    ) == (False, "MEDIA_ASSET_REUSE_INCOMPATIBLE")


def test_extract_step_asset_descriptors_covers_all_five_categories() -> None:
    project = _project()
    sha = "a" * 64
    sub_sha = "b" * 64

    kf_step = VideoProjectStep(
        key=StepKey.KEYFRAME_IMAGES,
        label="kf",
        gate_after=GateKey.KEYFRAME,
        status=VideoStepStatus.COMPLETED,
    )
    kf = extract_step_asset_descriptors(
        project,
        kf_step,
        {
            "provider": "vod",
            "model": "img-v1",
            "data": {
                "images": [
                    {
                        "storage_path": f"tenants/t/{project.id}/images/k0.png",
                        "sha256": sha,
                        "size_bytes": 128,
                        "mime_type": "image/png",
                    }
                ]
            },
        },
    )
    assert len(kf) == 1 and kf[0].asset_kind is MediaAssetKind.KEYFRAME_IMAGE

    tts_step = VideoProjectStep(
        key=StepKey.TTS_AUDIO,
        label="tts",
        gate_after=None,
        status=VideoStepStatus.COMPLETED,
    )
    tts = extract_step_asset_descriptors(
        project,
        tts_step,
        {
            "provider": "mps",
            "model": "tts-1",
            "data": {
                "storage_path": f"tenants/t/{project.id}/audio/tts_audio.mp3",
                "sha256": sha,
                "size_bytes": 256,
                "mime_type": "audio/mpeg",
                "duration_seconds": 3.5,
            },
        },
    )
    assert len(tts) == 1 and tts[0].asset_kind is MediaAssetKind.VOICEOVER_AUDIO

    clip_step = VideoProjectStep(
        key=StepKey.SEEDANCE_CLIPS,
        label="clip",
        gate_after=GateKey.CLIP,
        status=VideoStepStatus.COMPLETED,
    )
    clip = extract_step_asset_descriptors(
        project,
        clip_step,
        {
            "provider": "tokenhub",
            "model": "vid-1",
            "data": {
                "storage_path": f"tenants/t/{project.id}/clips/seedance_clips.mp4",
                "sha256": sha,
                "size_bytes": 1024,
                "duration_seconds": 5.0,
            },
        },
    )
    assert len(clip) == 1 and clip[0].asset_kind is MediaAssetKind.VIDEO_CLIP

    asm_step = VideoProjectStep(
        key=StepKey.ASSEMBLE_FINAL,
        label="asm",
        gate_after=GateKey.FINAL,
        status=VideoStepStatus.COMPLETED,
    )
    asm = extract_step_asset_descriptors(
        project,
        asm_step,
        {
            "data": {
                "storage_path": f"tenants/t/{project.id}/final.mp4",
                "sha256": sha,
                "size_bytes": 2048,
                "duration_seconds": 5.0,
                "subtitle_path": f"tenants/t/{project.id}/subtitles/assemble_final.srt",
                "subtitle_sha256": sub_sha,
                "subtitle_size_bytes": 64,
            }
        },
    )
    assert {d.asset_kind for d in asm} == {
        MediaAssetKind.FINAL_VIDEO,
        MediaAssetKind.SUBTITLE_TRACK,
    }
    final_desc = next(d for d in asm if d.asset_kind is MediaAssetKind.FINAL_VIDEO)
    assert final_desc.extra_renditions[0].rendition_role is AssetRenditionRole.SUBTITLE_SIDECAR
