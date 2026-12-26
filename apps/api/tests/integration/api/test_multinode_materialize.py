from __future__ import annotations

import base64
import hashlib
import zipfile
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4

import pytest
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from app.adapters.db.video_project_models import VideoProjectAssetRecord
from app.adapters.db.video_project_repository import VideoProjectRepository
from app.adapters.media.ffmpeg_contact_sheet import FfmpegContactSheet
from app.adapters.storage.object_store import DualWriteObjectStore
from app.api.routes import video_projects as video_project_routes
from app.application.video_project_executor import VideoProjectStepExecutor
from app.application.video_project_reviews import VideoProjectReviewService
from app.domain.video.assets import AssetKind, VideoProjectAsset
from app.domain.video.budget import BudgetLimits, ProjectUsage
from app.domain.video.projects import (
    FactBindingMode,
    VideoProject,
    VideoStepStatus,
)
from app.domain.video.review import ReviewThresholds
from app.domain.video.scenes import SceneKey, StepKey
from app.ports.object_store import StoredObject
from app.settings import settings
from tests.integration.conftest import SYNTHETIC_TEST_TENANT_ID


class _SharedFakeRemote:
    """In-memory shared remote bucket backing two isolated local nodes."""

    def __init__(self) -> None:
        self.objects: dict[str, bytes] = {}
        self.get_calls: list[str] = []

    async def put_file(
        self,
        relative_path: str,
        source_path: Path,
        *,
        content_type: str = "application/octet-stream",
    ) -> StoredObject:
        data = source_path.read_bytes()
        self.objects[relative_path] = data
        return StoredObject(
            key=relative_path,
            sha256=hashlib.sha256(data).hexdigest(),
            size_bytes=len(data),
            content_type=content_type,
        )

    async def put_bytes(
        self,
        relative_path: str,
        data: bytes,
        *,
        content_type: str = "application/octet-stream",
    ) -> StoredObject:
        self.objects[relative_path] = data
        return StoredObject(
            key=relative_path,
            sha256=hashlib.sha256(data).hexdigest(),
            size_bytes=len(data),
            content_type=content_type,
        )

    async def get_to_file(self, relative_path: str, destination: Path) -> StoredObject | None:
        self.get_calls.append(relative_path)
        data = self.objects.get(relative_path)
        if data is None:
            return None
        destination.parent.mkdir(parents=True, exist_ok=True)
        destination.write_bytes(data)
        return StoredObject(
            key=relative_path,
            sha256=hashlib.sha256(data).hexdigest(),
            size_bytes=len(data),
            content_type="application/octet-stream",
        )


class _DummyContactSheet:
    async def create(self, _video: Path, output_path: Path) -> Path:
        output_path.parent.mkdir(parents=True, exist_ok=True)
        output_path.write_bytes(b"\xff\xd8\xff\xe0sheet")
        return output_path


class _NoopJournal:
    async def usage(self, _project_id: UUID) -> ProjectUsage:
        return ProjectUsage()

    def __getattr__(self, _name: str) -> Any:
        raise AssertionError(f"Unexpected journal call: {_name}")


async def test_multinode_materialize_across_all_asset_read_paths(
    client: AsyncClient,
    db_session: AsyncSession,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    node_a_root = tmp_path / "node_a"
    node_b_root = tmp_path / "node_b"
    node_a_root.mkdir()
    node_b_root.mkdir()

    shared_remote = _SharedFakeRemote()
    node_a_store = DualWriteObjectStore(node_a_root, remote=shared_remote)  # type: ignore[arg-type]
    node_b_store = DualWriteObjectStore(node_b_root, remote=shared_remote)  # type: ignore[arg-type]

    tenant_id = SYNTHETIC_TEST_TENANT_ID
    project_id = uuid4()
    source_asset_id = uuid4()
    now = datetime.now(UTC)
    prefix = f"tenants/{tenant_id}/{project_id}"

    payloads = {
        f"{prefix}/assets/source.mp4": b"\x00\x00\x00\x18ftypmp42source",
        f"{prefix}/images/keyframe_0.png": b"\x89PNG\r\n\x1a\nkeyframe",
        f"{prefix}/clips/clip_0.mp4": b"\x00\x00\x00\x18ftypmp42clip",
        f"{prefix}/audio/voiceover.mp3": b"ID3voiceover-bytes",
        f"{prefix}/subtitles/captions.srt": b"1\n00:00:00,000 --> 00:00:02,000\nHello\n",
        f"{prefix}/final.mp4": b"\x00\x00\x00\x18ftypmp42final",
        f"tenants/{tenant_id}/motion-references/ref-1.mp4": b"\x00\x00\x00\x18ftypmp42motion",
    }

    # Node A writes every asset through DualWriteObjectStore.
    for rel_path, content in payloads.items():
        await node_a_store.put_bytes(rel_path, content, content_type="application/octet-stream")

    # Node B local directory starts completely empty.
    assert list(node_b_root.rglob("*")) == []

    # Build a completed project referencing all asset categories.
    base = VideoProject.create(
        scene=SceneKey.S1_PRODUCT_DIRECT,
        title="Multinode project",
        brief={
            "product_name": "Bottle Warmer",
            "selling_points": ["fast heating"],
            "usage_scene": "night feed",
            "tone": "calm",
            "duration_seconds": 5,
        },
        fact_binding_mode=FactBindingMode.LEGACY_UNBOUND,
    )
    final_sha = hashlib.sha256(payloads[f"{prefix}/final.mp4"]).hexdigest()
    audio_sha = hashlib.sha256(payloads[f"{prefix}/audio/voiceover.mp3"]).hexdigest()
    steps = []
    for step in base.steps:
        if step.key is StepKey.KEYFRAME_IMAGES:
            steps.append(
                replace(
                    step,
                    status=VideoStepStatus.COMPLETED,
                    output={
                        "step": step.key.value,
                        "data": {
                            "images": [
                                {
                                    "storage_path": f"{prefix}/images/keyframe_0.png",
                                    "mime_type": "image/png",
                                }
                            ]
                        },
                    },
                )
            )
        elif step.key is StepKey.SEEDANCE_CLIPS:
            steps.append(
                replace(
                    step,
                    status=VideoStepStatus.COMPLETED,
                    output={
                        "step": step.key.value,
                        "data": {"storage_path": f"{prefix}/clips/clip_0.mp4"},
                    },
                )
            )
        elif step.key is StepKey.TTS_AUDIO:
            steps.append(
                replace(
                    step,
                    status=VideoStepStatus.COMPLETED,
                    output={
                        "step": step.key.value,
                        "data": {
                            "storage_path": f"{prefix}/audio/voiceover.mp3",
                            "sha256": audio_sha,
                        },
                    },
                )
            )
        elif step.key is StepKey.ASSEMBLE_FINAL:
            steps.append(
                replace(
                    step,
                    status=VideoStepStatus.COMPLETED,
                    output={
                        "step": step.key.value,
                        "data": {
                            "storage_path": f"{prefix}/final.mp4",
                            "subtitle_path": f"{prefix}/subtitles/captions.srt",
                            "sha256": final_sha,
                            "duration_seconds": 5.0,
                            "quality": {"passed": True, "silence_ratio": 0.0},
                        },
                    },
                )
            )
        else:
            steps.append(step)

    source_asset = VideoProjectAsset(
        id=source_asset_id,
        project_id=project_id,
        kind=AssetKind.SOURCE_VIDEO,
        storage_path=f"{prefix}/assets/source.mp4",
        sha256=hashlib.sha256(payloads[f"{prefix}/assets/source.mp4"]).hexdigest(),
        mime_type="video/mp4",
        size_bytes=len(payloads[f"{prefix}/assets/source.mp4"]),
        duration_seconds=5.0,
        width=720,
        height=1280,
        video_codec="h264",
        has_audio=True,
        created_at=now,
    )
    project = replace(
        base,
        id=project_id,
        steps=tuple(steps),
        current_step_index=len(steps) - 1,
        assets=(source_asset,),
        created_at=now,
        updated_at=now,
    )
    await VideoProjectRepository(db_session).add(project)
    db_session.add(
        VideoProjectAssetRecord(
            id=source_asset_id,
            project_id=project_id,
            kind=AssetKind.SOURCE_VIDEO.value,
            storage_path=source_asset.storage_path,
            sha256=source_asset.sha256,
            mime_type=source_asset.mime_type,
            size_bytes=source_asset.size_bytes,
            duration_seconds=5.0,
            width=720,
            height=1280,
            video_codec="h264",
            has_audio=True,
            created_at=now,
        )
    )
    await db_session.flush()

    # 1. Node B executor helpers materialize every missing asset type.
    executor_b = VideoProjectStepExecutor(
        text_provider=None,  # type: ignore[arg-type]
        video_provider=None,  # type: ignore[arg-type]
        image_provider=None,  # type: ignore[arg-type]
        tts_provider=None,  # type: ignore[arg-type]
        intake=None,  # type: ignore[arg-type]
        probe=None,  # type: ignore[arg-type]
        assembler=None,  # type: ignore[arg-type]
        journal=_NoopJournal(),  # type: ignore[arg-type]
        output_root=node_b_root,
        object_store=node_b_store,
        budget_limits=BudgetLimits(),
        poll_interval_seconds=0.01,
        max_polls=1,
    )
    resolved_src = await executor_b._resolve_asset_path(source_asset, project_id=project_id)
    assert resolved_src is not None
    assert resolved_src.read_bytes() == payloads[f"{prefix}/assets/source.mp4"]

    resolved_clips = await executor_b._resolve_clip_paths(project)
    assert len(resolved_clips) == 1
    assert resolved_clips[0].read_bytes() == payloads[f"{prefix}/clips/clip_0.mp4"]

    resolved_audio = await executor_b._resolve_voiceover_path(project)
    assert resolved_audio is not None
    assert resolved_audio.read_bytes() == payloads[f"{prefix}/audio/voiceover.mp3"]

    image_uri = await executor_b._resolve_first_image_data_uri(project)
    assert image_uri is not None
    assert base64.b64decode(image_uri.split(",", 1)[1]) == payloads[f"{prefix}/images/keyframe_0.png"]

    # Remove voiceover locally on Node B to verify TTS receipt restore materializes again.
    resolved_audio.unlink()
    restored_tts = await executor_b._resolve_tts_output_from_receipt(
        {"storage_path": f"{prefix}/audio/voiceover.mp3", "sha256": audio_sha},
        fallback_text="hi",
        fallback_voice_id="v1",
        fallback_model="tts-l1-v3",
        project_id=project_id,
    )
    assert restored_tts is not None

    # 2. Node B Review service (get + bundle) materializes final.mp4 & captions.srt.
    review_service_b = VideoProjectReviewService(
        db_session,
        output_root=node_b_root,
        thresholds=ReviewThresholds(max_duration_deviation_seconds=2.0, warn_silence_ratio=0.5),
        contact_sheet=_DummyContactSheet(),
        object_store=node_b_store,
    )
    review_b = await review_service_b.get(project_id)
    assert review_b.artifact_present is True
    assert review_b.facts.artifact_sha256_matches is True
    assert review_b.subtitle_present is True

    bundle_path = await review_service_b.bundle(project_id)
    try:
        with zipfile.ZipFile(bundle_path, "r") as zf:
            assert zf.read("final.mp4") == payloads[f"{prefix}/final.mp4"]
            assert b"Hello" in zf.read("captions.srt")
    finally:
        bundle_path.unlink(missing_ok=True)

    # 3. Node B HTTP download routes materialize with 0 404s from a fresh empty Node C dir.
    node_c_root = tmp_path / "node_c"
    node_c_root.mkdir()
    node_c_store = DualWriteObjectStore(node_c_root, remote=shared_remote)  # type: ignore[arg-type]
    monkeypatch.setattr(settings, "video_project_output_dir", str(node_c_root))
    monkeypatch.setattr(video_project_routes, "_object_store", lambda _root: node_c_store)

    async def _fake_sheet(_self: FfmpegContactSheet, _video: Path, out: Path) -> Path:
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_bytes(b"\xff\xd8\xff\xe0sheet")
        return out

    monkeypatch.setattr(FfmpegContactSheet, "create", _fake_sheet)

    dl_asset = await client.get(f"/api/v1/video-projects/{project_id}/assets/{source_asset_id}/file")
    assert dl_asset.status_code == 200
    assert dl_asset.content == payloads[f"{prefix}/assets/source.mp4"]

    dl_artifact = await client.get(f"/api/v1/video-projects/{project_id}/artifact")
    assert dl_artifact.status_code == 200
    assert dl_artifact.content == payloads[f"{prefix}/final.mp4"]

    dl_motion = await client.get("/api/v1/video-projects/motion-references/ref-1.mp4")
    assert dl_motion.status_code == 200
    assert dl_motion.content == payloads[f"tenants/{tenant_id}/motion-references/ref-1.mp4"]

    # Every asset key was actually pulled from the shared remote store.
    for key in payloads:
        assert key in shared_remote.get_calls, f"{key} was never materialized from shared store"
