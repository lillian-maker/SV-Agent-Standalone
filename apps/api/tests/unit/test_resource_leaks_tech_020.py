from __future__ import annotations

import hashlib
import os
import sys
import tempfile
import zipfile
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from unittest.mock import patch
from uuid import uuid4

import httpx
import pytest

from app.adapters.db.tenant_guard import tenant_scope
from app.adapters.storage.object_store import CosHttpObjectStore
from app.application.video_project_reviews import VideoProjectReviewService
from app.domain.video.projects import (
    FactBindingMode,
    VideoProject,
    VideoProjectStep,
    VideoStepStatus,
)
from app.domain.video.review import ReviewThresholds
from app.domain.video.scenes import SceneKey, StepKey
from app.ports.object_store import ObjectStoreError

_REPO_ROOT = Path(__file__).resolve().parents[4]
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))


class _DummyContactSheet:
    async def create(self, _video_path: Path, output_path: Path) -> Path:
        output_path.parent.mkdir(parents=True, exist_ok=True)
        output_path.write_bytes(b"\xff\xd8\xff\xe0jpeg")
        return output_path


class _FakeRepo:
    def __init__(self, project: VideoProject) -> None:
        self._project = project

    async def get(self, project_id: Any) -> VideoProject | None:
        return self._project if project_id == self._project.id else None

    async def get_for_update(self, project_id: Any) -> VideoProject | None:
        return await self.get(project_id)

    async def list_provider_events(self, _project_id: Any) -> list[Any]:
        return []

    async def list_events(self, _project_id: Any, **_kwargs: Any) -> list[Any]:
        return []


def _project_with_artifact(project_id: Any, rel_video: str, sha256: str) -> VideoProject:
    base = VideoProject.create(
        scene=SceneKey.S1_PRODUCT_DIRECT,
        title="Leak bundle project",
        brief={
            "product_name": "Bottle Warmer",
            "selling_points": ["fast heating"],
            "usage_scene": "night feed",
            "tone": "calm",
            "duration_seconds": 5,
        },
        fact_binding_mode=FactBindingMode.LEGACY_UNBOUND,
    )
    steps: list[VideoProjectStep] = []
    for step in base.steps:
        if step.key is StepKey.ASSEMBLE_FINAL:
            steps.append(
                replace(
                    step,
                    status=VideoStepStatus.COMPLETED,
                    output={
                        "step": "assemble_final",
                        "data": {
                            "storage_path": rel_video,
                            "sha256": sha256,
                            "duration_seconds": 5.0,
                            "quality": {"passed": True, "silence_ratio": 0.0},
                        },
                    },
                )
            )
        else:
            steps.append(step)
    return VideoProject(
        id=project_id,
        scene=base.scene,
        title=base.title,
        brief=base.brief,
        status=base.status,
        steps=tuple(steps),
        current_step_index=base.current_step_index,
        revision=base.revision,
        created_at=datetime.now(UTC),
        updated_at=datetime.now(UTC),
        fact_binding_mode=FactBindingMode.LEGACY_UNBOUND,
    )


async def test_review_bundle_cleans_up_temp_zip_and_contact_cache_on_error(
    tmp_path: Path,
) -> None:
    tenant_id = uuid4()
    output_root = tmp_path / "outputs"
    scratch_tmp = tmp_path / "tmp"
    scratch_tmp.mkdir(parents=True, exist_ok=True)
    video_bytes = b"\x00\x00\x00\x18ftypmp42bundle"
    project_id = uuid4()
    rel_video = f"tenants/{tenant_id}/{project_id}/final.mp4"
    project = _project_with_artifact(project_id, rel_video, hashlib.sha256(video_bytes).hexdigest())
    video_path = output_root / rel_video
    video_path.parent.mkdir(parents=True, exist_ok=True)
    video_path.write_bytes(video_bytes)

    stub_session = type("_StubSession", (), {"info": {"tenant_id": tenant_id}})()
    service = VideoProjectReviewService(
        session=stub_session,  # type: ignore[arg-type]
        output_root=output_root,
        thresholds=ReviewThresholds(
            max_duration_deviation_seconds=2.0,
            warn_silence_ratio=0.5,
        ),
        contact_sheet=_DummyContactSheet(),
    )
    service._repository = _FakeRepo(project)  # type: ignore[assignment]

    real_replace = Path.replace

    def _failing_replace(self_path: Path, target: Any) -> Path:
        if self_path.name.startswith(".contact-sheet-") and self_path.suffix == ".tmp":
            raise OSError("disk full during contact sheet replace")
        return real_replace(self_path, target)

    def _failing_zip_write(self_zf: zipfile.ZipFile, *_args: Any, **_kwargs: Any) -> None:
        raise RuntimeError("injected zip write error")

    old_tempdir = tempfile.tempdir
    tempfile.tempdir = str(scratch_tmp)
    try:
        with (
            tenant_scope(tenant_id),
            patch(
                "app.application.video_project_reviews.resolve_session_tenant",
                return_value=tenant_id,
            ),
            patch.object(Path, "replace", _failing_replace),
            patch.object(zipfile.ZipFile, "write", _failing_zip_write),
            pytest.raises(RuntimeError, match="injected zip write error"),
        ):
            await service.bundle(project.id)
    finally:
        tempfile.tempdir = old_tempdir

    assert list(scratch_tmp.glob("review-*.zip")) == []
    assert list(video_path.parent.glob(".contact-sheet-*.tmp")) == []


class _SpyAsyncClient(httpx.AsyncClient):
    created = 0
    closed = 0
    transport_override: httpx.AsyncBaseTransport | None = None

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        if self.transport_override is not None and "transport" not in kwargs:
            kwargs["transport"] = self.transport_override
        self._counted_close = False
        type(self).created += 1
        super().__init__(*args, **kwargs)

    def _record_closed(self) -> None:
        if not self._counted_close and self.is_closed:
            self._counted_close = True
            type(self).closed += 1

    async def aclose(self) -> None:
        await super().aclose()
        self._record_closed()

    async def __aexit__(self, *args: object) -> None:
        await super().__aexit__(*args)
        self._record_closed()


class _FailingStream(httpx.AsyncByteStream):
    async def __aiter__(self):
        yield b"partial-"
        raise httpx.ReadError("stream dropped mid-body")

    async def aclose(self) -> None:
        return None


@pytest.mark.parametrize("case", ["ok", "not_found", "http_500", "stream_error"])
async def test_cos_get_to_file_closes_temporary_async_client_and_cleans_tmp(
    tmp_path: Path,
    case: str,
) -> None:
    def handler(_request: httpx.Request) -> httpx.Response:
        if case == "ok":
            return httpx.Response(200, content=b"complete-payload")
        if case == "not_found":
            return httpx.Response(404)
        if case == "http_500":
            return httpx.Response(500, text="server error")
        return httpx.Response(200, stream=_FailingStream())

    _SpyAsyncClient.created = 0
    _SpyAsyncClient.closed = 0
    _SpyAsyncClient.transport_override = httpx.MockTransport(handler)
    store = CosHttpObjectStore(
        bucket="synthetic-bucket",
        region="ap-singapore",
        secret_id="AKIDsynthetic",
        secret_key="synthetic-secret",
        prefix="product-video-workbench/media",
        client=None,
    )
    dest = tmp_path / "dl" / "file.bin"
    try:
        with patch("app.adapters.storage.object_store.httpx.AsyncClient", _SpyAsyncClient):
            if case == "ok":
                result = await store.get_to_file("p/file.bin", dest)
                assert result is not None
                assert dest.read_bytes() == b"complete-payload"
            elif case == "not_found":
                result = await store.get_to_file("p/file.bin", dest)
                assert result is None
            elif case == "http_500":
                with pytest.raises(ObjectStoreError, match="HTTP 500"):
                    await store.get_to_file("p/file.bin", dest)
            else:
                with pytest.raises(httpx.ReadError, match="stream dropped"):
                    await store.get_to_file("p/file.bin", dest)
    finally:
        _SpyAsyncClient.transport_override = None

    assert _SpyAsyncClient.created == 1
    assert _SpyAsyncClient.closed == 1
    assert list((tmp_path / "dl").glob(".tmp-*")) == []


async def test_short_leak_detection_script_passes() -> None:
    from tools.ops.check_resource_leaks import run_leak_check

    report = await run_leak_check(iterations=10, max_fd_delta=5, max_temp_delta=0)
    assert report.ok is True
    assert report.http_clients_unclosed == 0
    assert report.temp_entries_delta == 0
    assert os.getpid() > 0
