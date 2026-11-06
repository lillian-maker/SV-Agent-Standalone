from collections.abc import Iterator

import pytest
from httpx import AsyncClient

from app.api.routes import video_projects as video_project_routes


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
    monkeypatch.setattr(
        video_project_routes, "run_video_project_step", dispatcher
    )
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

    response = await client.post(
        f"/api/v1/video-projects/{project_id}/run-next"
    )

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

    monkeypatch.setattr(
        video_project_routes, "run_video_project_step", FailingDispatcher()
    )
    created = await _create_project(client)
    project_id = created["id"]

    response = await client.post(
        f"/api/v1/video-projects/{project_id}/run-next"
    )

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
