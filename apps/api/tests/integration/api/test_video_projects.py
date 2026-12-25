from collections.abc import Iterator
from pathlib import Path
from uuid import UUID

import pytest
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.adapters.db.video_project_outbox_repository import VideoProjectOutboxRepository
from app.adapters.db.video_project_repository import VideoProjectRepository
from app.adapters.media.ffprobe import FfprobeMediaProbe
from app.api.routes import video_projects as video_project_routes
from app.application.outbox import publish_pending_video_project_outbox
from app.application.video_project_journal import DbVideoProjectStepJournal
from app.application.video_projects import VideoProjectRunner
from app.domain.video.projects import VideoProject
from app.ports.image_provider import ImageSubmission
from app.ports.media_intake import DownloadedMedia, MediaProbeResult


class NoopDispatcher:
    def __init__(self) -> None:
        self.ids: list[str] = []

    def __call__(self, _task_name: str, project_id: UUID) -> None:
        self.ids.append(str(project_id))


@pytest.fixture(autouse=True)
def noop_dispatch(
    monkeypatch: pytest.MonkeyPatch,
) -> Iterator[NoopDispatcher]:
    dispatcher = NoopDispatcher()
    monkeypatch.setattr(video_project_routes, "dispatch_video_project_step", dispatcher)
    yield dispatcher


async def _seed_bound_fact(client: AsyncClient) -> dict[str, str]:
    created = await client.post(
        "/api/v1/products",
        json={
            "title": "Bottle warmer",
            "description": "Fast bottle warmer",
            "facts": [
                {
                    "claim_type": "feature",
                    "claim": "fast heating",
                    "value": {"seconds": 90},
                    "evidence_excerpt": "Product spec",
                }
            ],
        },
    )
    assert created.status_code == 201
    body = created.json()
    product_id = body["product_id"]
    fact_id = body["facts"][0]["id"]
    confirmed = await client.patch(
        f"/api/v1/products/{product_id}/facts/{fact_id}",
        json={"status": "confirmed"},
    )
    assert confirmed.status_code == 200
    return {
        "product_id": product_id,
        "fact_snapshot_id": body["snapshot"]["id"],
    }


async def _create_project(client: AsyncClient) -> dict[str, object]:
    binding = await _seed_bound_fact(client)
    response = await client.post(
        "/api/v1/video-projects",
        json={
            **binding,
            "scene_key": "product_direct",
            "title": "Bottle warmer launch",
            "brief": {
                "product_name": "Bottle warmer",
                "selling_points": ["fast heating"],
                "usage_scene": "night feed",
                "tone": "warm",
                "prompt": "A bottle warmer on a kitchen counter",
            },
        },
    )
    assert response.status_code == 201
    return response.json()


async def test_scene_catalog_exposes_required_inputs(client: AsyncClient) -> None:
    response = await client.get("/api/v1/video-scenes")

    assert response.status_code == 200
    scenes = {scene["key"]: scene for scene in response.json()}
    assert scenes["brand_campaign"]["inputs"] == [
        {
            "key": "brand_package",
            "label": "品牌资料",
            "kind": "text",
            "asset_kind": None,
            "required": True,
        },
        {
            "key": "campaign_theme",
            "label": "活动主题",
            "kind": "text",
            "asset_kind": None,
            "required": True,
        },
        {
            "key": "key_message",
            "label": "核心信息",
            "kind": "text",
            "asset_kind": None,
            "required": True,
        },
        {
            "key": "target_audience",
            "label": "目标受众",
            "kind": "text",
            "asset_kind": None,
            "required": True,
        },
    ]
    assert scenes["influencer_remix"]["inputs"][0] == {
        "key": "source_video",
        "label": "源视频",
        "kind": "asset",
        "asset_kind": "source_video",
        "required": True,
    }
    assert [item["key"] for item in scenes["influencer_remix"]["inputs"]] == [
        "source_video",
        "product_to_feature",
        "influencer_name",
        "product_url",
        "cta_text",
        "motion_video_url",
    ]
    assert scenes["influencer_remix"]["inputs"][-1] == {
        "key": "motion_video_url",
        "label": "动作参考视频 URL",
        "kind": "text",
        "asset_kind": None,
        "required": True,
    }


async def test_create_rejects_missing_scene_inputs(client: AsyncClient) -> None:
    binding = await _seed_bound_fact(client)
    response = await client.post(
        "/api/v1/video-projects",
        json={
            **binding,
            "scene_key": "brand_campaign",
            "title": "Campaign",
            "brief": {"brand_package": "Momcozy"},
        },
    )

    assert response.status_code == 422
    assert response.json()["code"] == "SCENE_INPUT_MISSING"
    assert "campaign_theme" in response.json()["detail"]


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


async def test_dispatch_failure_defers_to_outbox_reconciler(
    client: AsyncClient,
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def failing_dispatcher(_task_name: str, _project_id: UUID) -> None:
        raise OSError("redis unavailable")

    monkeypatch.setattr(video_project_routes, "dispatch_video_project_step", failing_dispatcher)
    created = await _create_project(client)
    project_id = created["id"]

    response = await client.post(f"/api/v1/video-projects/{project_id}/run-next")

    assert response.status_code == 202
    fetched = await client.get(f"/api/v1/video-projects/{project_id}")
    assert fetched.json()["status"] == "running"
    assert fetched.json()["steps"][0]["status"] == "running"

    outbox_row = await VideoProjectOutboxRepository(db_session).latest_for_project(
        UUID(str(project_id))
    )
    assert outbox_row is not None
    assert outbox_row.delivery_state == "pending"
    assert outbox_row.last_error_code == "BROKER_UNAVAILABLE"

    # When broker recovers, reconciler publishes the deferred dispatch.
    dispatched: list[UUID] = []
    outbox_row.available_at = outbox_row.created_at
    await db_session.flush()
    reconciled = await publish_pending_video_project_outbox(
        db_session,
        lambda _name, pid: dispatched.append(pid),
        outbox_id=outbox_row.id,
    )
    assert reconciled.published == 1
    assert dispatched == [UUID(str(project_id))]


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


async def test_project_budget_sums_provider_events(
    client: AsyncClient,
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        video_project_routes.settings,
        "video_project_budget_max_images",
        2,
    )
    monkeypatch.setattr(
        video_project_routes.settings,
        "video_project_budget_max_video_seconds",
        10.0,
    )
    monkeypatch.setattr(
        video_project_routes.settings,
        "video_project_budget_max_tts_characters",
        20,
    )
    monkeypatch.setattr(
        video_project_routes.settings,
        "video_project_budget_max_paid_submits",
        3,
    )
    created = await _create_project(client)
    project_id = UUID(str(created["id"]))
    repository = VideoProjectRepository(db_session)
    await repository.append_event(
        project_id,
        "video.project.image_submit_attempted",
        {"step": "keyframe_images"},
    )
    await repository.append_event(
        project_id,
        "video.project.provider_completed",
        {"operation": "image", "units": {"images": 1}},
    )
    await repository.append_event(
        project_id,
        "video.project.video_submit_attempted",
        {"step": "seedance_clips"},
    )
    await repository.append_event(
        project_id,
        "video.project.provider_completed",
        {"operation": "video", "units": {"seconds": 3}},
    )
    await repository.append_event(
        project_id,
        "video.project.tts_submit_attempted",
        {"step": "tts_audio"},
    )
    await repository.append_event(
        project_id,
        "video.project.provider_completed",
        {"operation": "tts", "units": {"characters": 10}},
    )
    await db_session.flush()

    response = await client.get(f"/api/v1/video-projects/{project_id}/budget")

    assert response.status_code == 200
    body = response.json()
    assert body["usage"] == {
        "images": 1,
        "video_seconds": 3.0,
        "tts_characters": 10,
        "paid_submits": 3,
    }
    assert body["limits"] == {
        "images": 2,
        "video_seconds": 10.0,
        "tts_characters": 20,
        "paid_submits": 3,
    }
    assert body["remaining"] == {
        "images": 1.0,
        "video_seconds": 7.0,
        "tts_characters": 10.0,
        "paid_submits": 0.0,
    }
    assert body["exhausted"] is True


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


async def test_asset_upload_probes_persists_and_serves(
    client: AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    mp4_bytes = b"\x00\x00\x00\x18ftypisom\x00\x00\x02\x00isomiso2source-video"
    monkeypatch.setattr(
        video_project_routes.settings,
        "video_project_output_dir",
        str(tmp_path),
    )

    async def fake_probe(
        self: FfprobeMediaProbe,
        media: DownloadedMedia,
    ) -> MediaProbeResult:
        assert media.path.read_bytes() == mp4_bytes
        return MediaProbeResult(
            duration_seconds=3.5,
            width=720,
            height=1280,
            video_codec="h264",
            has_audio=True,
        )

    monkeypatch.setattr(FfprobeMediaProbe, "probe", fake_probe)
    binding = await _seed_bound_fact(client)
    created = await client.post(
        "/api/v1/video-projects",
        json={
            **binding,
            "scene_key": "influencer_remix",
            "title": "Remix",
            "brief": {
                "product_to_feature": "Bottle warmer",
                "influencer_name": "Creator",
                "product_url": "https://example.com/bottle-warmer",
                "cta_text": "Shop the warmer",
                "motion_video_url": "https://example.com/motion.mp4",
            },
        },
    )
    project_id = created.json()["id"]

    uploaded = await client.post(
        f"/api/v1/video-projects/{project_id}/assets",
        data={"kind": "source_video"},
        files={"file": ("source.mp4", mp4_bytes, "video/mp4")},
    )

    assert uploaded.status_code == 201
    asset = uploaded.json()
    assert asset["kind"] == "source_video"
    assert asset["duration_seconds"] == 3.5
    assert asset["width"] == 720
    assert asset["sha256"]

    fetched = await client.get(f"/api/v1/video-projects/{project_id}")
    assert fetched.json()["assets"] == [asset]

    duplicate = await client.post(
        f"/api/v1/video-projects/{project_id}/assets",
        data={"kind": "source_video"},
        files={"file": ("source.mp4", mp4_bytes, "video/mp4")},
    )
    assert duplicate.status_code == 201
    assert duplicate.json()["id"] == asset["id"]

    downloaded = await client.get(f"/api/v1/video-projects/{project_id}/assets/{asset['id']}/file")
    assert downloaded.status_code == 200
    assert downloaded.content == mp4_bytes


async def test_asset_upload_rejects_non_video_files(
    client: AsyncClient,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        video_project_routes.settings,
        "video_project_output_dir",
        str(tmp_path),
    )
    created = await _create_project(client)

    response = await client.post(
        f"/api/v1/video-projects/{created['id']}/assets",
        data={"kind": "source_video"},
        files={"file": ("notes.txt", b"not a video", "text/plain")},
    )

    assert response.status_code == 422
    assert response.json()["code"] == "MEDIA_ASSET_TYPE_UNSUPPORTED"


async def test_motion_reference_presets_and_upload_round_trip(
    client: AsyncClient,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    mp4_bytes = b"\x00\x00\x00\x18ftypisom\x00\x00\x02\x00isomiso2motion-video"
    monkeypatch.setattr(
        video_project_routes.settings,
        "video_project_output_dir",
        str(tmp_path),
    )

    async def fake_probe(
        self: FfprobeMediaProbe,
        media: DownloadedMedia,
    ) -> MediaProbeResult:
        assert media.path.read_bytes() == mp4_bytes
        return MediaProbeResult(
            duration_seconds=8.0,
            width=720,
            height=1280,
            video_codec="h264",
            has_audio=True,
        )

    monkeypatch.setattr(FfprobeMediaProbe, "probe", fake_probe)
    presets = await client.get("/api/v1/video-projects/motion-references/presets")
    assert presets.status_code == 200
    items = presets.json()
    assert len(items) == 1
    assert items[0]["key"] == "m5_day_in_life_10s"
    assert items[0]["motion_video_url"].startswith("https://")

    uploaded = await client.post(
        "/api/v1/video-projects/motion-references",
        files={"file": ("motion.mp4", mp4_bytes, "video/mp4")},
    )
    assert uploaded.status_code == 201
    payload = uploaded.json()
    assert payload["duration_seconds"] == 8.0
    assert payload["width"] == 720
    assert payload["motion_video_url"].endswith(payload["filename"])

    downloaded = await client.get(f"/api/v1/video-projects/motion-references/{payload['filename']}")
    assert downloaded.status_code == 200
    assert downloaded.content == mp4_bytes


async def test_upload_rejects_disguised_hls_before_ffprobe(
    client: AsyncClient,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        video_project_routes.settings,
        "video_project_output_dir",
        str(tmp_path),
    )
    probe_called = False

    async def fail_if_called(
        self: FfprobeMediaProbe,
        media: DownloadedMedia,
    ) -> MediaProbeResult:
        nonlocal probe_called
        probe_called = True
        raise AssertionError("ffprobe must not run on spoofed HLS payload")

    monkeypatch.setattr(FfprobeMediaProbe, "probe", fail_if_called)
    hls = b"#EXTM3U\n#EXT-X-VERSION:3\n#EXTINF:10.0,\nhttp://169.254.169.254/latest/meta-data/\n"
    created = await _create_project(client)

    asset_resp = await client.post(
        f"/api/v1/video-projects/{created['id']}/assets",
        data={"kind": "source_video"},
        files={"file": ("evil.mp4", hls, "video/mp4")},
    )
    motion_resp = await client.post(
        "/api/v1/video-projects/motion-references",
        files={"file": ("evil.mp4", hls, "video/mp4")},
    )

    assert asset_resp.status_code == 422
    assert asset_resp.json()["code"] == "MEDIA_ASSET_INVALID"
    assert motion_resp.status_code == 422
    assert motion_resp.json()["code"] == "MEDIA_ASSET_INVALID"
    assert probe_called is False


@pytest.mark.parametrize(
    "bad_url",
    [
        "http://example.com/motion.mp4",
        "https://127.0.0.1/motion.mp4",
        "https://169.254.169.254/latest/meta-data/",
        "https://user:pass@example.com/motion.mp4",
    ],
)
async def test_create_project_rejects_non_public_motion_video_url(
    client: AsyncClient,
    bad_url: str,
) -> None:
    response = await client.post(
        "/api/v1/video-projects",
        json={
            "scene_key": "influencer_remix",
            "title": "Unsafe motion URL",
            "brief": {
                "product_to_feature": "Bottle warmer",
                "influencer_name": "Creator",
                "product_url": "https://example.com/bottle-warmer",
                "cta_text": "Shop now",
                "motion_video_url": bad_url,
            },
        },
    )

    assert response.status_code == 422
    assert response.json()["code"] == "MOTION_URL_INVALID"


async def _project_failed_at_first_step(
    client: AsyncClient,
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch | None = None,
) -> UUID:
    del monkeypatch
    created = await _create_project(client)
    project_id = UUID(str(created["id"]))
    runner = VideoProjectRunner(db_session)
    await runner.start_next(project_id)
    await runner.fail_current(
        project_id,
        error_code="PROVIDER_UNAVAILABLE",
        error_message="simulated failure",
    )
    await db_session.flush()
    return project_id


async def _project_awaiting_approval(
    client: AsyncClient,
    db_session: AsyncSession,
) -> UUID:
    created = await _create_project(client)
    project_id = UUID(str(created["id"]))
    repository = VideoProjectRepository(db_session)
    project = await repository.get(project_id)
    assert project is not None
    for transition in (
        VideoProject.start_current_step,
        lambda current: current.complete_current_step({}),
        VideoProject.start_current_step,
        lambda current: current.complete_current_step({}),
    ):
        project = transition(project)
        await repository.save(project)
        await db_session.flush()
    return project_id


async def test_retry_failed_recovers_the_failed_step(
    client: AsyncClient,
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    project_id = await _project_failed_at_first_step(client, db_session, monkeypatch)

    response = await client.post(f"/api/v1/video-projects/{project_id}/retry-failed")

    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "running"
    assert body["steps"][0]["status"] == "pending"
    assert body["steps"][0]["error_code"] is None
    assert body["steps"][0]["error_message"] is None
    events = await VideoProjectRepository(db_session).list_events(
        project_id,
        event_types=("video.project.step_retry_requested",),
    )
    assert [event.event_type for event in events] == ["video.project.step_retry_requested"]
    assert events[0].payload == {"step": "strategy"}


async def test_retry_failed_conflicts_when_project_is_not_failed(
    client: AsyncClient,
) -> None:
    created = await _create_project(client)

    response = await client.post(f"/api/v1/video-projects/{created['id']}/retry-failed")

    assert response.status_code == 409
    assert response.json()["code"] == "INVALID_VIDEO_PROJECT_TRANSITION"


async def test_retry_failed_conflicts_when_submit_is_unreconciled(
    client: AsyncClient,
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    project_id = await _project_failed_at_first_step(client, db_session, monkeypatch)
    repository = VideoProjectRepository(db_session)
    await repository.append_event(
        project_id,
        "video.project.video_submit_attempted",
        {"step": "strategy"},
    )
    await db_session.flush()

    response = await client.post(f"/api/v1/video-projects/{project_id}/retry-failed")

    assert response.status_code == 409
    assert response.json()["code"] == "VIDEO_SUBMIT_UNRECONCILED"


async def test_retry_failed_recovers_when_submit_was_recorded(
    client: AsyncClient,
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    project_id = await _project_failed_at_first_step(client, db_session, monkeypatch)
    repository = VideoProjectRepository(db_session)
    await repository.append_event(
        project_id,
        "video.project.video_submit_attempted",
        {"step": "strategy"},
    )
    await repository.append_event(
        project_id,
        "video.project.video_submitted",
        {
            "step": "strategy",
            "provider": "seedance",
            "model": "seedance-1",
            "task_id": "task-1",
        },
    )
    await db_session.flush()

    response = await client.post(f"/api/v1/video-projects/{project_id}/retry-failed")

    assert response.status_code == 200
    assert response.json()["status"] == "running"


async def test_revise_returns_the_gate_step_to_running(
    client: AsyncClient,
    db_session: AsyncSession,
) -> None:
    project_id = await _project_awaiting_approval(client, db_session)

    response = await client.post(
        f"/api/v1/video-projects/{project_id}/approve",
        json={"decision": "revise", "rationale": "change the hook"},
    )

    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "running"
    assert body["current_step_index"] == 1
    assert body["steps"][0]["status"] == "completed"
    assert body["steps"][1]["status"] == "pending"
    events = await VideoProjectRepository(db_session).list_events(
        project_id,
        event_types=("video.project.gate_revise_requested",),
    )
    assert len(events) == 1
    assert events[0].payload == {"step": "scripts", "rationale": "change the hook"}


async def test_revise_without_rationale_is_unprocessable(
    client: AsyncClient,
    db_session: AsyncSession,
) -> None:
    project_id = await _project_awaiting_approval(client, db_session)

    response = await client.post(
        f"/api/v1/video-projects/{project_id}/approve",
        json={"decision": "revise", "rationale": "   "},
    )

    assert response.status_code == 422


async def test_create_s3_returns_422_without_motion_video_url(client: AsyncClient) -> None:
    binding = await _seed_bound_fact(client)
    response = await client.post(
        "/api/v1/video-projects",
        json={
            **binding,
            "scene_key": "influencer_remix",
            "title": "Remix missing motion",
            "brief": {
                "product_to_feature": "Bottle warmer",
                "influencer_name": "Creator",
                "product_url": "https://example.com/bottle-warmer",
                "cta_text": "Shop the warmer",
            },
        },
    )

    assert response.status_code == 422
    assert response.json()["code"] == "MOTION_INPUT_REQUIRED"


async def test_create_s3_optional_motion_video_when_primary_model_does_not_require_it(
    client: AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        "app.domain.video.projects.scene_requires_motion_video",
        lambda _scene: False,
    )
    monkeypatch.setattr(
        "app.api.schemas.video_projects.scene_requires_motion_video",
        lambda _scene: False,
    )

    scenes_response = await client.get("/api/v1/video-scenes")
    assert scenes_response.status_code == 200
    s3 = next(item for item in scenes_response.json() if item["key"] == "influencer_remix")
    motion_input = next(item for item in s3["inputs"] if item["key"] == "motion_video_url")
    assert motion_input["required"] is False

    binding = await _seed_bound_fact(client)
    created = await client.post(
        "/api/v1/video-projects",
        json={
            **binding,
            "scene_key": "influencer_remix",
            "title": "Remix without motion",
            "brief": {
                "product_to_feature": "Bottle warmer",
                "influencer_name": "Creator",
                "product_url": "https://example.com/bottle-warmer",
                "cta_text": "Shop the warmer",
            },
        },
    )
    assert created.status_code == 201


async def test_revise_preserves_budget_usage_and_events_across_rerun(
    client: AsyncClient,
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        video_project_routes.settings,
        "video_project_budget_max_images",
        3,
    )
    monkeypatch.setattr(
        video_project_routes.settings,
        "video_project_budget_max_paid_submits",
        2,
    )
    project_id = await _project_awaiting_approval(client, db_session)
    repository = VideoProjectRepository(db_session)
    await repository.append_event(
        project_id,
        "video.project.image_submit_attempted",
        {"step": "scripts", "attempt_id": "attempt-1"},
    )
    await repository.append_event(
        project_id,
        "video.project.provider_completed",
        {"operation": "image", "units": {"images": 2}},
    )
    await db_session.flush()

    before = await client.get(f"/api/v1/video-projects/{project_id}/budget")
    assert before.status_code == 200
    assert before.json()["usage"]["images"] == 2
    assert before.json()["usage"]["paid_submits"] == 1
    assert before.json()["exhausted"] is False

    revised = await client.post(
        f"/api/v1/video-projects/{project_id}/approve",
        json={"decision": "revise", "rationale": "adjust script hook"},
    )
    assert revised.status_code == 200
    assert revised.json()["status"] == "running"

    after_revise = await client.get(f"/api/v1/video-projects/{project_id}/budget")
    assert after_revise.status_code == 200
    assert after_revise.json()["usage"]["images"] == 2
    assert after_revise.json()["usage"]["paid_submits"] == 1
    assert after_revise.json()["remaining"]["paid_submits"] == 1

    # Rerun consumes the remaining budget rather than resetting it.
    await repository.append_event(
        project_id,
        "video.project.image_submit_attempted",
        {"step": "scripts", "attempt_id": "attempt-2"},
    )
    await repository.append_event(
        project_id,
        "video.project.provider_completed",
        {"operation": "image", "units": {"images": 1}},
    )
    await db_session.flush()

    after_rerun = await client.get(f"/api/v1/video-projects/{project_id}/budget")
    assert after_rerun.status_code == 200
    assert after_rerun.json()["usage"]["images"] == 3
    assert after_rerun.json()["usage"]["paid_submits"] == 2
    assert after_rerun.json()["exhausted"] is True

    events = await repository.list_events(project_id)
    event_types = [event.event_type for event in events]
    assert "video.project.gate_revise_requested" in event_types
    assert event_types.count("video.project.image_submit_attempted") == 2


async def test_duplicate_from_gate_rejected_project_leaves_original_terminal(
    client: AsyncClient,
    db_session: AsyncSession,
) -> None:
    project_id = await _project_awaiting_approval(client, db_session)
    rejected = await client.post(
        f"/api/v1/video-projects/{project_id}/approve",
        json={"decision": "rejected", "rationale": "archived for compliance"},
    )
    assert rejected.status_code == 200
    assert rejected.json()["status"] == "failed"

    retry = await client.post(f"/api/v1/video-projects/{project_id}/retry-failed")
    assert retry.status_code == 409
    assert "archived" in retry.json()["detail"].lower()

    duplicated = await client.post(f"/api/v1/video-projects/{project_id}/duplicate")
    assert duplicated.status_code == 201
    new_project = duplicated.json()
    assert new_project["id"] != str(project_id)
    assert new_project["status"] == "draft"
    assert new_project["current_step_index"] == 0
    assert new_project["revision"] == 1
    assert new_project["brief"] == rejected.json()["brief"]
    assert all(step["status"] == "pending" for step in new_project["steps"])

    original = await client.get(f"/api/v1/video-projects/{project_id}")
    assert original.status_code == 200
    assert original.json()["status"] == "failed"

    new_events = await VideoProjectRepository(db_session).list_events(
        UUID(str(new_project["id"])),
        event_types=("video.project.created",),
    )
    assert len(new_events) == 1
    assert new_events[0].payload["duplicated_from"] == str(project_id)


async def test_update_brief_allowed_after_revise_and_blocked_when_terminal(
    client: AsyncClient,
    db_session: AsyncSession,
) -> None:
    project_id = await _project_awaiting_approval(client, db_session)
    blocked = await client.patch(
        f"/api/v1/video-projects/{project_id}/brief",
        json={"brief": {"prompt": "new direction"}},
    )
    assert blocked.status_code == 409
    assert blocked.json()["code"] == "INVALID_VIDEO_PROJECT_TRANSITION"

    revised = await client.post(
        f"/api/v1/video-projects/{project_id}/approve",
        json={"decision": "revise", "rationale": "tweak prompt"},
    )
    assert revised.status_code == 200

    updated = await client.patch(
        f"/api/v1/video-projects/{project_id}/brief",
        json={"brief": {"prompt": "updated direction"}, "title": "Revised launch"},
    )
    assert updated.status_code == 200
    assert updated.json()["brief"]["prompt"] == "updated direction"
    assert updated.json()["title"] == "Revised launch"

    events = await VideoProjectRepository(db_session).list_events(
        project_id,
        event_types=("video.project.brief_updated",),
    )
    assert len(events) == 1
    assert events[0].payload["updated_keys"] == ["prompt"]


async def test_motion_reference_presign_uses_configured_ttl(
    client: AsyncClient,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from pydantic import SecretStr

    from app.adapters.storage.object_store import DualWriteObjectStore
    from app.ports.object_store import StoredObject

    monkeypatch.setattr(video_project_routes.settings, "video_project_output_dir", str(tmp_path))
    monkeypatch.setattr(video_project_routes.settings, "cos_bucket", "demo-1250000000")
    monkeypatch.setattr(video_project_routes.settings, "cos_region", "ap-singapore")
    monkeypatch.setattr(video_project_routes.settings, "cos_secret_id", SecretStr("AKIDtest"))
    monkeypatch.setattr(video_project_routes.settings, "cos_secret_key", SecretStr("secret-key"))
    assert video_project_routes.settings.cos_motion_reference_presign_ttl_seconds == 86400

    recorded_ttls: list[tuple[str, int | None]] = []
    orig_presign_raw = DualWriteObjectStore.presign_raw_key
    orig_presign_get = DualWriteObjectStore.presign_get

    def spy_presign_raw(
        self: DualWriteObjectStore,
        raw_key: str,
        *,
        ttl_seconds: int | None = None,
    ) -> str | None:
        recorded_ttls.append(("raw", ttl_seconds))
        return orig_presign_raw(self, raw_key, ttl_seconds=ttl_seconds)

    def spy_presign_get(
        self: DualWriteObjectStore,
        relative_path: str,
        *,
        ttl_seconds: int | None = None,
    ) -> str | None:
        recorded_ttls.append(("get", ttl_seconds))
        return orig_presign_get(self, relative_path, ttl_seconds=ttl_seconds)

    async def fake_put_file(
        self: DualWriteObjectStore,
        relative_path: str,
        source_path: Path,
        *,
        content_type: str = "application/octet-stream",
    ) -> StoredObject:
        return StoredObject(
            key=relative_path,
            sha256="a" * 64,
            size_bytes=source_path.stat().st_size,
            content_type=content_type,
        )

    async def fake_probe(
        self: FfprobeMediaProbe,
        media: DownloadedMedia,
    ) -> MediaProbeResult:
        return MediaProbeResult(
            duration_seconds=8.0,
            width=720,
            height=1280,
            video_codec="h264",
            has_audio=True,
        )

    monkeypatch.setattr(DualWriteObjectStore, "presign_raw_key", spy_presign_raw)
    monkeypatch.setattr(DualWriteObjectStore, "presign_get", spy_presign_get)
    monkeypatch.setattr(DualWriteObjectStore, "put_file", fake_put_file)
    monkeypatch.setattr(FfprobeMediaProbe, "probe", fake_probe)

    presets = await client.get("/api/v1/video-projects/motion-references/presets")
    assert presets.status_code == 200
    assert "q-signature=" in presets.json()[0]["motion_video_url"]

    mp4_bytes = b"\x00\x00\x00\x18ftypisom\x00\x00\x02\x00isomiso2motion-video"
    uploaded = await client.post(
        "/api/v1/video-projects/motion-references",
        files={"file": ("motion.mp4", mp4_bytes, "video/mp4")},
    )
    assert uploaded.status_code == 201
    assert uploaded.json()["storage_backend"] == "cos"
    assert "q-signature=" in uploaded.json()["motion_video_url"]
    assert recorded_ttls == [("raw", 86400), ("get", 86400)]

    # Cross-behavior (d): the 86400s COS presigned URL passes M1-2 public URL validation.
    from app.adapters.connectors.ssrf import SsrfGuard, validate_motion_video_url
    from app.api.routes.product_imports import get_ssrf_guard
    from app.main import app

    class _PublicResolver:
        async def resolve(self, host: str) -> tuple[str, ...]:
            return ("93.184.216.34",)

    presigned_motion_url = uploaded.json()["motion_video_url"]
    validated_url = await validate_motion_video_url(
        presigned_motion_url,
        SsrfGuard(_PublicResolver()),
    )
    assert validated_url == presigned_motion_url
    app.dependency_overrides[get_ssrf_guard] = lambda: SsrfGuard(_PublicResolver())
    binding = await _seed_bound_fact(client)
    try:
        created = await client.post(
            "/api/v1/video-projects",
            json={
                **binding,
                "scene_key": "product_direct",
                "title": "Presigned motion URL project",
                "brief": {
                    "product_name": "Bottle warmer",
                    "selling_points": ["fast heating"],
                    "usage_scene": "night feed",
                    "tone": "warm",
                    "duration_seconds": 4,
                    "motion_video_url": presigned_motion_url,
                },
            },
        )
    finally:
        app.dependency_overrides.pop(get_ssrf_guard, None)
    assert created.status_code == 201

    recorded_ttls.clear()
    monkeypatch.setattr(
        video_project_routes.settings,
        "cos_motion_reference_presign_ttl_seconds",
        1800,
    )
    presets_override = await client.get("/api/v1/video-projects/motion-references/presets")
    assert presets_override.status_code == 200
    assert "q-signature=" in presets_override.json()[0]["motion_video_url"]

    uploaded_override = await client.post(
        "/api/v1/video-projects/motion-references",
        files={"file": ("motion.mp4", mp4_bytes, "video/mp4")},
    )
    assert uploaded_override.status_code == 201
    assert "q-signature=" in uploaded_override.json()["motion_video_url"]
    assert recorded_ttls == [("raw", 1800), ("get", 1800)]


async def test_private_motion_url_rejected_before_lease_or_submit_attempt(
    client: AsyncClient,
    db_session: AsyncSession,
) -> None:
    from sqlalchemy import select
    from sqlalchemy.ext.asyncio import async_sessionmaker

    from app.adapters.connectors.ssrf import SsrfGuard
    from app.adapters.db.video_project_models import (
        VideoProjectEventRecord,
        VideoProjectRecord,
        VideoProjectSubmitAttemptRecord,
    )
    from app.adapters.db.video_project_repository import VideoProjectRepository
    from app.api.routes.product_imports import get_ssrf_guard
    from app.application.video_project_executor import VideoProjectStepExecutor
    from app.application.video_project_journal import DbVideoProjectStepJournal
    from app.application.video_projects import VideoProjectRunner, VideoProjectWorker
    from app.domain.video.budget import BudgetLimits
    from app.domain.video.projects import VideoProjectStep, VideoStepStatus
    from app.domain.video.scenes import SceneKey, StepKey
    from app.main import app

    class _PrivateResolver:
        async def resolve(self, host: str) -> tuple[str, ...]:
            return ("169.254.169.254",) if host == "169.254.169.254" else ("93.184.216.34",)

    # 1. API ingress blocks private motion_video_url before creating any project/lease/submit.
    app.dependency_overrides[get_ssrf_guard] = lambda: SsrfGuard(_PrivateResolver())
    try:
        rejected = await client.post(
            "/api/v1/video-projects",
            json={
                "scene_key": "influencer_remix",
                "title": "Blocked motion URL",
                "brief": {
                    "motion_video_url": "https://169.254.169.254/latest/meta-data/",
                },
            },
        )
    finally:
        app.dependency_overrides.pop(get_ssrf_guard, None)
    assert rejected.status_code == 422
    assert rejected.json()["code"] == "MOTION_URL_INVALID"

    # 2. Even if a project row already holds a private URL in DB, execution rejects it
    # strictly before reserve_video_submit (no paid_submits, no submit_attempted, lease cleared).
    from datetime import UTC, datetime

    from app.domain.video.projects import VideoProject, VideoProjectStatus

    now = datetime.now(UTC)
    project = VideoProject(
        id=UUID("00000000-0000-4000-8000-000000000212"),
        scene=SceneKey.S3_INFLUENCER_REMIX,
        title="Existing bad motion URL",
        brief={"motion_video_url": "https://169.254.169.254/latest/meta-data/"},
        status=VideoProjectStatus.RUNNING,
        steps=(
            VideoProjectStep(
                key=StepKey.SEEDANCE_CLIPS,
                label="Clips",
                gate_after=None,
                status=VideoStepStatus.RUNNING,
            ),
        ),
        current_step_index=0,
        revision=2,
        created_at=now,
        updated_at=now,
    )
    repo = VideoProjectRepository(db_session)
    await repo.add(project)
    await db_session.flush()

    conn = await db_session.connection()
    session_factory = async_sessionmaker(
        bind=conn,
        expire_on_commit=False,
        join_transaction_mode="create_savepoint",
    )

    class _ExplodingProvider:
        provider_label = "tokenhub"

        async def submit(self, request: object) -> object:
            raise AssertionError("Paid provider submit must never be called")

        async def get_status(self, submission: object) -> object:
            raise AssertionError("Paid provider poll must never be called")

    from pathlib import Path
    from unittest.mock import MagicMock

    executor = VideoProjectStepExecutor(
        text_provider=MagicMock(),
        video_provider=_ExplodingProvider(),  # type: ignore[arg-type]
        intake=MagicMock(),
        probe=MagicMock(),
        assembler=MagicMock(),
        journal=DbVideoProjectStepJournal(session_factory),
        output_root=Path("/tmp/m1-2-motion-fence"),
        budget_limits=BudgetLimits(
            max_images=4,
            max_video_seconds=30.0,
            max_tts_characters=2000,
            max_paid_submits=6,
        ),
        ssrf_guard=SsrfGuard(_PrivateResolver()),
    )
    failed_project = await VideoProjectWorker(session_factory, executor).execute_current(
        project.id
    )
    assert failed_project.status is VideoProjectStatus.FAILED
    assert failed_project.current_step is not None
    assert failed_project.current_step.error_code == "MOTION_URL_INVALID"

    async with session_factory() as verify_session:
        row = await verify_session.get(VideoProjectRecord, project.id)
        assert row is not None
        assert row.execution_lease_token is None
        assert row.execution_lease_expires_at is None
        attempts = list(
            await verify_session.scalars(
                select(VideoProjectSubmitAttemptRecord).where(
                    VideoProjectSubmitAttemptRecord.project_id == project.id
                )
            )
        )
        assert attempts == []
        events = list(
            await verify_session.scalars(
                select(VideoProjectEventRecord).where(
                    VideoProjectEventRecord.project_id == project.id
                )
            )
        )
        assert not any("submit_attempted" in e.event_type for e in events)
    async with session_factory() as retry_session, retry_session.begin():
        retried = await VideoProjectRunner(retry_session).retry_failed(project.id)
        assert retried.status is VideoProjectStatus.RUNNING


async def test_m1_5_new_routes_require_access_token(
    client: AsyncClient,
    db_session: AsyncSession,
) -> None:
    created = await _create_project(client)
    project_id = created["id"]

    unauth_dup = await client.post(
        f"/api/v1/video-projects/{project_id}/duplicate",
        headers={"Authorization": ""},
    )
    assert unauth_dup.status_code == 401
    assert unauth_dup.json()["code"] == "desktop-bearer-required"

    unauth_brief = await client.patch(
        f"/api/v1/video-projects/{project_id}/brief",
        json={"brief": {"prompt": "unauthorized"}},
        headers={"Authorization": ""},
    )
    assert unauth_brief.status_code == 401
    assert unauth_brief.json()["code"] == "desktop-bearer-required"

    auth_dup = await client.post(f"/api/v1/video-projects/{project_id}/duplicate")
    assert auth_dup.status_code == 201

    auth_brief = await client.patch(
        f"/api/v1/video-projects/{project_id}/brief",
        json={"brief": {"prompt": "authorized"}},
    )
    assert auth_brief.status_code == 200
    assert auth_brief.json()["brief"]["prompt"] == "authorized"


async def test_s3_motion_url_error_ordering_and_patch_brief_ssrf_guard(
    client: AsyncClient,
) -> None:
    base_brief = {
        "product_to_feature": "Bottle warmer",
        "influencer_name": "Creator",
        "product_url": "https://example.com/bottle-warmer",
        "cta_text": "Shop now",
    }

    binding = await _seed_bound_fact(client)
    missing = await client.post(
        "/api/v1/video-projects",
        json={**binding, "scene_key": "influencer_remix", "title": "Missing", "brief": base_brief},
    )
    assert missing.status_code == 422
    assert missing.json()["code"] == "MOTION_INPUT_REQUIRED"

    blank = await client.post(
        "/api/v1/video-projects",
        json={
            **binding,
            "scene_key": "influencer_remix",
            "title": "Blank",
            "brief": {**base_brief, "motion_video_url": "   "},
        },
    )
    assert blank.status_code == 422
    assert blank.json()["code"] == "MOTION_INPUT_REQUIRED"

    private_ip = await client.post(
        "/api/v1/video-projects",
        json={
            **binding,
            "scene_key": "influencer_remix",
            "title": "Private IP",
            "brief": {
                **base_brief,
                "motion_video_url": "https://169.254.169.254/latest/meta-data/",
            },
        },
    )
    assert private_ip.status_code == 422
    assert private_ip.json()["code"] == "MOTION_URL_INVALID"

    valid = await client.post(
        "/api/v1/video-projects",
        json={
            **binding,
            "scene_key": "influencer_remix",
            "title": "Public IP literal",
            "brief": {
                **base_brief,
                "motion_video_url": "https://93.184.216.34/motion.mp4",
            },
        },
    )
    assert valid.status_code == 201
    project_id = valid.json()["id"]

    bad_patch = await client.patch(
        f"/api/v1/video-projects/{project_id}/brief",
        json={"brief": {"motion_video_url": "https://127.0.0.1/evil.mp4"}},
    )
    assert bad_patch.status_code == 422
    assert bad_patch.json()["code"] == "MOTION_URL_INVALID"


async def test_duplicate_resets_lease_attempts_and_reconciliations(
    client: AsyncClient,
    db_session: AsyncSession,
) -> None:
    from datetime import UTC, datetime, timedelta

    from sqlalchemy import select, update

    from app.adapters.db.video_project_models import (
        VideoProjectRecord,
        VideoProjectSubmitAttemptRecord,
    )
    from app.adapters.db.video_project_submit_repository import (
        VideoProjectSubmitRepository,
    )

    created = await _create_project(client)
    source_id = UUID(str(created["id"]))

    await db_session.execute(
        update(VideoProjectRecord)
        .where(VideoProjectRecord.id == source_id)
        .values(
            execution_lease_token=UUID("00000000-0000-4000-8000-000000000999"),
            execution_lease_expires_at=datetime.now(UTC) + timedelta(minutes=5),
            execution_attempt_no=3,
        )
    )
    await VideoProjectRepository(db_session).append_event(
        source_id,
        "video.project.video_submit_attempted",
        {
            "step": "seedance_clips",
            "operation": "video",
            "attempt_id": "00000000-0000-4000-8000-000000000888",
        },
    )
    await VideoProjectSubmitRepository(db_session).add_attempt(
        attempt_id=UUID("00000000-0000-4000-8000-000000000888"),
        project_id=source_id,
        step_key="seedance_clips",
        operation="video",
        input_digest="a" * 64,
        idempotency_key="idem-source-1",
        provider="tokenhub",
        model="seedance-2.0",
    )
    await VideoProjectSubmitRepository(db_session).update_attempt(
        UUID("00000000-0000-4000-8000-000000000888"),
        status="unreconciled",
        error_code="VIDEO_SUBMIT_UNRECONCILED",
    )
    await db_session.flush()

    source_budget = await client.get(f"/api/v1/video-projects/{source_id}/budget")
    assert source_budget.status_code == 200
    assert source_budget.json()["usage"]["paid_submits"] == 1

    duplicated = await client.post(f"/api/v1/video-projects/{source_id}/duplicate")
    assert duplicated.status_code == 201
    dup_id = UUID(str(duplicated.json()["id"]))
    assert dup_id != source_id

    dup_row = await db_session.get(VideoProjectRecord, dup_id)
    assert dup_row is not None
    assert dup_row.execution_lease_token is None
    assert dup_row.execution_lease_expires_at is None
    assert dup_row.execution_attempt_no == 0

    dup_attempts = list(
        await db_session.scalars(
            select(VideoProjectSubmitAttemptRecord).where(
                VideoProjectSubmitAttemptRecord.project_id == dup_id
            )
        )
    )
    assert dup_attempts == []

    dup_reconciliations = await client.get(
        f"/api/v1/video-projects/{dup_id}/reconciliations"
    )
    assert dup_reconciliations.status_code == 200
    assert dup_reconciliations.json()["pending"] == []

    dup_budget = await client.get(f"/api/v1/video-projects/{dup_id}/budget")
    assert dup_budget.status_code == 200
    assert dup_budget.json()["usage"]["paid_submits"] == 0


async def test_archived_gate_rejected_project_still_allows_reconciliation(
    client: AsyncClient,
    db_session: AsyncSession,
) -> None:
    from app.adapters.db.video_project_submit_repository import (
        VideoProjectSubmitRepository,
    )

    project_id = await _project_awaiting_approval(client, db_session)
    attempt_id = UUID("00000000-0000-4000-8000-000000000777")
    await VideoProjectRepository(db_session).append_event(
        project_id,
        "video.project.video_submit_attempted",
        {
            "step": "seedance_clips",
            "operation": "video",
            "attempt_id": str(attempt_id),
        },
    )
    await VideoProjectSubmitRepository(db_session).add_attempt(
        attempt_id=attempt_id,
        project_id=project_id,
        step_key="seedance_clips",
        operation="video",
        input_digest="b" * 64,
        idempotency_key="idem-archived-1",
        provider="tokenhub",
        model="seedance-2.0",
    )
    await VideoProjectSubmitRepository(db_session).update_attempt(
        attempt_id,
        status="unreconciled",
        error_code="VIDEO_SUBMIT_UNRECONCILED",
    )
    await db_session.flush()

    rejected = await client.post(
        f"/api/v1/video-projects/{project_id}/approve",
        json={"decision": "rejected", "rationale": "archive with pending billing"},
    )
    assert rejected.status_code == 200
    assert rejected.json()["status"] == "failed"

    pending = await client.get(f"/api/v1/video-projects/{project_id}/reconciliations")
    assert pending.status_code == 200
    assert len(pending.json()["pending"]) == 1
    assert pending.json()["pending"][0]["attempt_id"] == str(attempt_id)

    reconciled = await client.post(
        f"/api/v1/video-projects/{project_id}/reconciliations",
        json={
            "attempt_id": str(attempt_id),
            "resolution": "confirm_not_charged",
            "operator": "ops-integration",
            "evidence": "Provider dashboard confirmed no charge.",
        },
        headers={"Idempotency-Key": "reconcile-archived-1"},
    )
    assert reconciled.status_code == 200

    after = await client.get(f"/api/v1/video-projects/{project_id}")
    assert after.status_code == 200
    assert after.json()["status"] == "failed"
    step_index = after.json()["current_step_index"]
    assert after.json()["steps"][step_index]["output"]["gate_decision"] == "rejected"

    budget = await client.get(f"/api/v1/video-projects/{project_id}/budget")
    assert budget.status_code == 200
    assert budget.json()["usage"]["paid_submits"] == 0
