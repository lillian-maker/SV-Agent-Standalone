from collections.abc import Iterator
from pathlib import Path
from typing import Any
from uuid import UUID

import pytest
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from app.adapters.db.video_generation_repository import VideoGenerationRepository
from app.api.routes import video_generations as video_routes
from app.domain.video.generation import VideoGenerationArtifact


class NoopDispatcher:
    def __init__(self) -> None:
        self.ids: list[str] = []

    def delay(self, generation_id: str) -> None:
        self.ids.append(generation_id)


@pytest.fixture(autouse=True)
def noop_video_dispatch(monkeypatch: pytest.MonkeyPatch) -> Iterator[NoopDispatcher]:
    dispatcher = NoopDispatcher()
    monkeypatch.setattr(video_routes, "generate_video", dispatcher)
    yield dispatcher


def _payload(**overrides: Any) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "scene_key": "product_direct",
        "prompt": "A white baby bottle on a clean kitchen counter.",
        "duration_seconds": 5,
        "resolution": "768P",
        "aspect_ratio": "9:16",
        "audio": False,
    }
    payload.update(overrides)
    return payload


async def test_create_video_generation_queues_and_dispatches(
    client: AsyncClient, noop_video_dispatch: NoopDispatcher
) -> None:
    response = await client.post(
        "/api/v1/video-generations",
        headers={"Idempotency-Key": "video-api-001"},
        json=_payload(),
    )

    assert response.status_code == 202
    body = response.json()
    assert body["model"] == "minimax-video-h3"
    assert body["fallback_model"] == "kling-video-v4"
    assert body["status"] == "queued"
    assert response.headers["Location"] == f"/api/v1/video-generations/{body['id']}"
    assert noop_video_dispatch.ids == [body["id"]]

    fetched = await client.get(f"/api/v1/video-generations/{body['id']}")
    assert fetched.status_code == 200
    assert fetched.json()["id"] == body["id"]


async def test_replaying_the_same_key_returns_the_same_generation(
    client: AsyncClient,
) -> None:
    first = await client.post(
        "/api/v1/video-generations",
        headers={"Idempotency-Key": "video-api-002"},
        json=_payload(),
    )
    second = await client.post(
        "/api/v1/video-generations",
        headers={"Idempotency-Key": "video-api-002"},
        json=_payload(),
    )

    assert first.status_code == 202
    assert second.status_code == 202
    assert first.json()["id"] == second.json()["id"]


async def test_reusing_a_key_with_a_different_prompt_conflicts(
    client: AsyncClient,
) -> None:
    await client.post(
        "/api/v1/video-generations",
        headers={"Idempotency-Key": "video-api-003"},
        json=_payload(),
    )

    conflict = await client.post(
        "/api/v1/video-generations",
        headers={"Idempotency-Key": "video-api-003"},
        json=_payload(prompt="A different prompt."),
    )

    assert conflict.status_code == 409
    assert conflict.json()["code"] == "IDEMPOTENCY_CONFLICT"


async def test_unsupported_resolution_is_rejected_at_queue_time(
    client: AsyncClient,
) -> None:
    response = await client.post(
        "/api/v1/video-generations",
        headers={"Idempotency-Key": "video-api-004"},
        json=_payload(resolution="1080p"),
    )

    assert response.status_code == 422
    assert response.json()["code"] == "VIDEO_INPUT_UNSUPPORTED"


async def test_artifact_is_served_from_the_controlled_output_root(
    client: AsyncClient, db_session: AsyncSession, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    created = await client.post(
        "/api/v1/video-generations",
        headers={"Idempotency-Key": "video-api-005"},
        json=_payload(),
    )
    generation_id = created.json()["id"]
    repository = VideoGenerationRepository(db_session)
    generation = await repository.get_for_update(UUID(generation_id))
    assert generation is not None
    submitted = generation.mark_submitted(
        provider="tokenhub",
        provider_task_id="task-1",
        model="minimax-video-h3",
    )
    await repository.save(submitted)
    artifact_path = tmp_path / generation_id / "clip.mp4"
    artifact_path.parent.mkdir(parents=True)
    artifact_path.write_bytes(b"fake-mp4")
    succeeded = submitted.mark_succeeded(
        VideoGenerationArtifact(
            storage_path=f"{generation_id}/clip.mp4",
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
    monkeypatch.setattr(video_routes.settings, "video_output_dir", str(tmp_path))

    response = await client.get(f"/api/v1/video-generations/{generation_id}/artifact")

    assert response.status_code == 200
    assert response.headers["content-type"] == "video/mp4"
    assert response.content == b"fake-mp4"
