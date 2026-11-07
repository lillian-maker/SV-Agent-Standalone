from collections.abc import Iterator
from uuid import UUID

import pytest
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.adapters.db.video_project_repository import VideoProjectRepository
from app.api.routes import video_projects as video_project_routes
from app.application.video_project_journal import DbVideoProjectStepJournal
from app.ports.image_provider import ImageSubmission


class NoopDispatcher:
    def __init__(self) -> None:
        self.ids: list[str] = []

    def delay(self, project_id: str) -> None:
        self.ids.append(project_id)


@pytest.fixture(autouse=True)
def noop_dispatch(
    monkeypatch: pytest.MonkeyPatch,
) -> Iterator[NoopDispatcher]:
    dispatcher = NoopDispatcher()
    monkeypatch.setattr(video_project_routes, "run_video_project_step", dispatcher)
    yield dispatcher


async def _create_project(client: AsyncClient) -> dict[str, object]:
    response = await client.post(
        "/api/v1/video-projects",
        json={
            "scene_key": "product_direct",
            "title": "Bottle warmer launch",
            "brief": {"prompt": "A bottle warmer on a kitchen counter"},
        },
    )
    assert response.status_code == 201
    return response.json()


async def test_create_list_and_get_project(client: AsyncClient) -> None:
    created = await _create_project(client)

    assert created["scene_key"] == "product_direct"
    assert created["status"] == "draft"
    assert created["current_step_index"] == 0
    assert len(created["steps"]) == 12
    assert created["steps"][0]["key"] == "strategy"

    listed = await client.get("/api/v1/video-projects")
    assert listed.status_code == 200
    assert any(item["id"] == created["id"] for item in listed.json())

    fetched = await client.get(f"/api/v1/video-projects/{created['id']}")
    assert fetched.status_code == 200
    assert fetched.json()["title"] == "Bottle warmer launch"


async def test_run_next_starts_the_step_and_dispatches(
    client: AsyncClient, noop_dispatch: NoopDispatcher
) -> None:
    created = await _create_project(client)
    project_id = created["id"]

    response = await client.post(f"/api/v1/video-projects/{project_id}/run-next")

    assert response.status_code == 202
    assert response.json()["steps"][0]["status"] == "running"
    assert response.json()["current_step_index"] == 0
    assert noop_dispatch.ids == [project_id]


async def test_dispatch_failure_marks_the_project_failed(
    client: AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    class FailingDispatcher:
        def delay(self, _project_id: str) -> None:
            raise RuntimeError("redis unavailable")

    monkeypatch.setattr(video_project_routes, "run_video_project_step", FailingDispatcher())
    created = await _create_project(client)
    project_id = created["id"]

    response = await client.post(f"/api/v1/video-projects/{project_id}/run-next")

    assert response.status_code == 503
    assert response.json()["code"] == "VIDEO_PROJECT_DISPATCH_UNAVAILABLE"
    fetched = await client.get(f"/api/v1/video-projects/{project_id}")
    assert fetched.json()["status"] == "failed"
    assert fetched.json()["steps"][0]["status"] == "failed"


async def test_skip_advances_without_execution(client: AsyncClient) -> None:
    created = await _create_project(client)
    project_id = created["id"]

    skipped = await client.post(
        f"/api/v1/video-projects/{project_id}/skip",
        json={"reason": "provider not available"},
    )

    assert skipped.status_code == 200
    assert skipped.json()["steps"][0]["status"] == "skipped"
    assert skipped.json()["current_step_index"] == 1


async def test_approving_outside_a_gate_conflicts(client: AsyncClient) -> None:
    created = await _create_project(client)

    response = await client.post(
        f"/api/v1/video-projects/{created['id']}/approve",
        json={"decision": "approved"},
    )

    assert response.status_code == 409
    assert response.json()["code"] == "INVALID_VIDEO_PROJECT_TRANSITION"


async def test_receipts_redact_provider_task_ids(
    client: AsyncClient,
    db_session: AsyncSession,
) -> None:
    created = await _create_project(client)
    project_id = UUID(str(created["id"]))
    await VideoProjectRepository(db_session).append_event(
        project_id,
        "video.project.provider_completed",
        {
            "step": "keyframe_images",
            "operation": "image",
            "provider": "tencent_vod_aigc",
            "model": "OG:image2_high",
            "task_id": "secret-provider-task",
            "units": {"images": 1},
            "status": "succeeded",
        },
    )
    await db_session.flush()

    response = await client.get(f"/api/v1/video-projects/{project_id}/receipts")

    assert response.status_code == 200
    body = response.json()
    assert len(body) == 1
    assert body[0]["event_type"] == "video.project.provider_completed"
    assert body[0]["payload"]["operation"] == "image"
    assert body[0]["payload"]["units"] == {"images": 1}
    assert "task_id" not in body[0]["payload"]
    assert "secret-provider-task" not in response.text


async def test_provider_journal_round_trips(
    client: AsyncClient,
    db_session: AsyncSession,
) -> None:
    created = await _create_project(client)
    project_id = UUID(str(created["id"]))
    factory = async_sessionmaker(
        bind=db_session.bind,
        expire_on_commit=False,
        join_transaction_mode="create_savepoint",
    )
    journal = DbVideoProjectStepJournal(factory)
    image_digest = "a" * 64
    tts_digest = "b" * 64

    assert await journal.image_submit_attempted(project_id, "keyframe_images") is False
    await journal.record_image_submit_attempted(
        project_id,
        "keyframe_images",
        input_digest=image_digest,
        provider="tencent_vod_aigc",
        model="OG:image2_high",
    )
    assert await journal.image_submit_attempted(project_id, "keyframe_images") is True

    submission = ImageSubmission(
        provider="tencent_vod_aigc",
        model="OG:image2_high",
        task_id="image-task-1",
    )
    await journal.record_image_submitted(
        project_id,
        "keyframe_images",
        submission,
        input_digest=image_digest,
        units={"images": 1},
    )
    assert await journal.image_submitted_task(project_id, "keyframe_images") == submission

    await journal.record_tts_attempted(
        project_id,
        "tts_audio",
        input_digest=tts_digest,
        provider="tencent_mps",
        model="tts-l1-v3",
    )
    assert await journal.tts_attempted(project_id, "tts_audio") is True
    await journal.record_tts_completed(
        project_id,
        "tts_audio",
        tts_digest,
        {"storage_path": "audio.mp3", "sha256": "c" * 64},
    )
    completed = await journal.tts_completed(project_id, "tts_audio", tts_digest)
    assert completed is not None
    assert completed["storage_path"] == "audio.mp3"
    assert completed["sha256"] == "c" * 64

    await journal.record_provider_completed(
        project_id,
        "tts_audio",
        {"operation": "tts", "status": "succeeded"},
    )
    events = await VideoProjectRepository(db_session).list_provider_events(project_id)
    assert any(event.event_type == "video.project.provider_completed" for event in events)
