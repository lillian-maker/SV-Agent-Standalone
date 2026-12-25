from pathlib import Path
from uuid import UUID

import pytest
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from app.adapters.db.video_generation_repository import VideoGenerationRepository
from app.api.routes import video_generations as video_routes
from app.domain.video.generation import VideoGeneration, VideoGenerationArtifact
from app.domain.video.scenes import SceneKey


def _seed_generation(idempotency_key: str = "retired-read-001") -> VideoGeneration:
    return VideoGeneration.create(
        scene=SceneKey.S1_PRODUCT_DIRECT,
        prompt="A white baby bottle on a clean kitchen counter.",
        duration_seconds=5,
        resolution="768P",
        aspect_ratio="9:16",
        audio=False,
        idempotency_key=idempotency_key,
    )


async def test_post_video_generations_returns_410_gone_problem(
    client: AsyncClient,
) -> None:
    response = await client.post(
        "/api/v1/video-generations",
        headers={"Idempotency-Key": "video-api-retired-001"},
        json={
            "scene_key": "product_direct",
            "prompt": "A white baby bottle on a clean kitchen counter.",
            "duration_seconds": 5,
            "resolution": "768P",
            "aspect_ratio": "9:16",
            "audio": False,
        },
    )

    assert response.status_code == 410
    assert response.headers["content-type"].startswith("application/problem+json")
    body = response.json()
    assert body["code"] == "VIDEO_GENERATIONS_RETIRED"
    assert "fast_mode" in body["detail"]
    assert "/api/v1/video-projects" in body["detail"]


async def test_post_video_generations_returns_410_without_body_or_idempotency_key(
    client: AsyncClient,
) -> None:
    response = await client.post("/api/v1/video-generations")

    assert response.status_code == 410
    assert response.headers["content-type"].startswith("application/problem+json")
    assert response.json()["code"] == "VIDEO_GENERATIONS_RETIRED"


async def test_read_only_history_and_artifact_routes_remain_available(
    client: AsyncClient,
    db_session: AsyncSession,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    repository = VideoGenerationRepository(db_session)
    generation = _seed_generation("retired-read-002")
    await repository.add(generation)
    submitted = generation.mark_submitted(
        provider="tokenhub",
        provider_task_id="task-hist-1",
        model="minimax-video-h3",
    )
    await repository.save(submitted)
    artifact_path = tmp_path / str(generation.id) / "clip.mp4"
    artifact_path.parent.mkdir(parents=True)
    artifact_path.write_bytes(b"fake-mp4")
    succeeded = submitted.mark_succeeded(
        VideoGenerationArtifact(
            storage_path=f"{generation.id}/clip.mp4",
            sha256="a" * 64,
            mime_type="video/mp4",
            size_bytes=8,
            duration_seconds=5.0,
            width=720,
            height=1280,
            video_codec="h264",
            has_audio=False,
        )
    )
    await repository.save(succeeded)
    await db_session.flush()
    monkeypatch.setattr(video_routes.settings, "video_output_dir", str(tmp_path))

    listed = await client.get("/api/v1/video-generations")
    assert listed.status_code == 200
    assert any(UUID(item["id"]) == generation.id for item in listed.json())

    fetched = await client.get(f"/api/v1/video-generations/{generation.id}")
    assert fetched.status_code == 200
    assert fetched.json()["id"] == str(generation.id)

    artifact = await client.get(f"/api/v1/video-generations/{generation.id}/artifact")
    assert artifact.status_code == 200
    assert artifact.headers["content-type"] == "video/mp4"
    assert artifact.content == b"fake-mp4"
