import logging
from pathlib import Path
from uuid import UUID

import pytest
from httpx import AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.adapters.db.video_project_models import VideoProjectEventRecord
from app.api.routes import video_projects as video_project_routes
from app.ports.media_intake import DownloadedMedia, MediaProbeResult
from app.ports.object_store import ObjectStoreError, StoredObject


class _FailingObjectStore:
    remote_enabled = True

    async def put_file(
        self,
        relative_path: str,
        source_path: Path,
        *,
        content_type: str = "application/octet-stream",
    ) -> StoredObject:
        raise ObjectStoreError("COS_UPLOAD_FAILED", "simulated COS outage")

    async def put_bytes(
        self,
        relative_path: str,
        data: bytes,
        *,
        content_type: str = "application/octet-stream",
    ) -> StoredObject:
        raise ObjectStoreError("COS_UPLOAD_FAILED", "simulated COS outage")

    async def materialize(self, relative_path: str) -> Path | None:
        return None

    def presign_get(self, relative_path: str, *, ttl_seconds: int | None = None) -> str | None:
        return None

    def presign_raw_key(self, raw_key: str, *, ttl_seconds: int | None = None) -> str | None:
        return None


class _FakeProbe:
    async def probe(self, _media: DownloadedMedia) -> MediaProbeResult:
        return MediaProbeResult(
            duration_seconds=5.0,
            width=720,
            height=1280,
            video_codec="h264",
            has_audio=True,
        )


def _valid_mp4_bytes() -> bytes:
    return b"\x00\x00\x00\x18ftypisom\x00\x00\x02\x00isomiso2mp41" + b"\x00" * 64


async def test_asset_upload_surfaces_local_only_degraded_on_cos_error(
    client: AsyncClient,
    db_session: AsyncSession,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    monkeypatch.setattr(video_project_routes.settings, "video_project_output_dir", str(tmp_path))
    monkeypatch.setattr(video_project_routes, "_object_store", lambda _root: _FailingObjectStore())
    monkeypatch.setattr(video_project_routes, "FfprobeMediaProbe", lambda: _FakeProbe())

    prod = await client.post(
        "/api/v1/products",
        json={
            "title": "Bottle",
            "description": "Fast bottle warmer",
            "facts": [
                {
                    "claim_type": "feature",
                    "claim": "fast heating",
                    "value": {"seconds": 90},
                    "evidence_excerpt": "Spec sheet",
                }
            ],
        },
    )
    assert prod.status_code == 201
    prod_body = prod.json()
    confirmed = await client.patch(
        f"/api/v1/products/{prod_body['product_id']}/facts/{prod_body['facts'][0]['id']}",
        json={"status": "confirmed"},
    )
    assert confirmed.status_code == 200

    created = await client.post(
        "/api/v1/video-projects",
        json={
            "product_id": prod_body["product_id"],
            "fact_snapshot_id": prod_body["snapshot"]["id"],
            "scene_key": "product_direct",
            "title": "Degraded upload test",
            "brief": {
                "product_name": "Bottle",
                "selling_points": ["fast heating"],
                "usage_scene": "night feed",
                "tone": "warm",
            },
        },
    )
    assert created.status_code == 201
    project_id = created.json()["id"]

    with caplog.at_level(logging.WARNING):
        uploaded = await client.post(
            f"/api/v1/video-projects/{project_id}/assets",
            data={"kind": "source_video"},
            files={"file": ("clip.mp4", _valid_mp4_bytes(), "video/mp4")},
        )

    assert uploaded.status_code == 201
    assert uploaded.json()["storage_sync"] == "local_only_degraded"

    events = (
        await db_session.scalars(
            select(VideoProjectEventRecord)
            .where(VideoProjectEventRecord.project_id == UUID(project_id))
            .order_by(VideoProjectEventRecord.sequence)
        )
    ).all()
    event_types = [e.event_type for e in events]
    assert "video.project.storage_degraded" in event_types
    asset_added = [e for e in events if e.event_type == "video.project.asset_added"][-1]
    assert asset_added.payload["storage_sync"] == "local_only_degraded"
    assert any(
        getattr(r, "storage_sync", None) == "local_only_degraded"
        for r in caplog.records
        if r.levelno >= logging.WARNING
    )


async def test_motion_reference_upload_surfaces_local_only_degraded_on_cos_error(
    client: AsyncClient,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    monkeypatch.setattr(video_project_routes.settings, "video_project_output_dir", str(tmp_path))
    monkeypatch.setattr(video_project_routes, "_object_store", lambda _root: _FailingObjectStore())
    monkeypatch.setattr(video_project_routes, "FfprobeMediaProbe", lambda: _FakeProbe())

    with caplog.at_level(logging.WARNING):
        uploaded = await client.post(
            "/api/v1/video-projects/motion-references",
            files={"file": ("ref.mp4", _valid_mp4_bytes(), "video/mp4")},
        )

    assert uploaded.status_code == 201
    assert uploaded.json()["storage_backend"] == "local_only_degraded"
    assert any(
        getattr(r, "storage_sync", None) == "local_only_degraded"
        for r in caplog.records
        if r.levelno >= logging.WARNING
    )
