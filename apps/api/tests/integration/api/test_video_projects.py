from collections.abc import Iterator
from pathlib import Path
from uuid import UUID

import pytest
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.adapters.db.video_project_repository import VideoProjectRepository
from app.adapters.media.ffprobe import FfprobeMediaProbe
from app.api.routes import video_projects as video_project_routes
from app.application.video_project_journal import DbVideoProjectStepJournal
from app.domain.video.projects import VideoProject
from app.ports.image_provider import ImageSubmission
from app.ports.media_intake import DownloadedMedia, MediaProbeResult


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
        "required": False,
    }


async def test_create_rejects_missing_scene_inputs(client: AsyncClient) -> None:
    response = await client.post(
        "/api/v1/video-projects",
        json={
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
    created = await client.post(
        "/api/v1/video-projects",
        json={
            "scene_key": "influencer_remix",
            "title": "Remix",
            "brief": {
                "product_to_feature": "Bottle warmer",
                "influencer_name": "Creator",
                "product_url": "https://example.com/bottle-warmer",
                "cta_text": "Shop the warmer",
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


class _FailingDispatcher:
    def delay(self, _project_id: str) -> None:
        raise RuntimeError("redis unavailable")


async def _project_failed_at_first_step(
    client: AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
) -> UUID:
    monkeypatch.setattr(video_project_routes, "run_video_project_step", _FailingDispatcher())
    created = await _create_project(client)
    project_id = UUID(str(created["id"]))

    response = await client.post(f"/api/v1/video-projects/{project_id}/run-next")

    assert response.status_code == 503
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
    project_id = await _project_failed_at_first_step(client, monkeypatch)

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
    project_id = await _project_failed_at_first_step(client, monkeypatch)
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
    project_id = await _project_failed_at_first_step(client, monkeypatch)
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
    try:
        created = await client.post(
            "/api/v1/video-projects",
            json={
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
