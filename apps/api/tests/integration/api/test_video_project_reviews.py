import hashlib
import io
import zipfile
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path
from uuid import UUID

import pytest
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from app.adapters.db.video_project_repository import VideoProjectRepository
from app.adapters.media.ffmpeg_contact_sheet import FfmpegContactSheet
from app.api.routes import video_projects as video_project_routes
from app.domain.video.projects import (
    VideoProjectStatus,
    VideoProjectStep,
    VideoStepStatus,
)
from app.domain.video.scenes import GateKey, StepKey


async def _review_project(
    client: AsyncClient,
    session: AsyncSession,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    *,
    black_seconds: float = 0.0,
    task_id: str | None = None,
) -> UUID:
    monkeypatch.setattr(
        video_project_routes.settings,
        "video_project_output_dir",
        str(tmp_path),
    )
    response = await client.post(
        "/api/v1/video-projects",
        json={
            "scene_key": "product_direct",
            "title": "Review project",
            "brief": {
                "product_name": "Bottle warmer",
                "selling_points": ["fast heating"],
                "usage_scene": "night feed",
                "tone": "warm",
                "duration_seconds": 4,
            },
        },
    )
    assert response.status_code == 201
    project_id = UUID(response.json()["id"])
    repository = VideoProjectRepository(session)
    project = await repository.get(project_id)
    assert project is not None

    artifact = tmp_path / str(project_id) / "final.mp4"
    artifact.parent.mkdir(parents=True)
    artifact.write_bytes(b"final-video")
    digest = hashlib.sha256(b"final-video").hexdigest()
    subtitle = tmp_path / str(project_id) / "subtitles" / "assemble_final.srt"
    subtitle.parent.mkdir(parents=True)
    subtitle.write_text("1\n00:00:00,000 --> 00:00:01,000\nHello\n", encoding="utf-8")

    assemble = VideoProjectStep(
        key=StepKey.ASSEMBLE_FINAL,
        label="Assemble",
        gate_after=GateKey.FINAL,
        status=VideoStepStatus.COMPLETED,
        output={
            "data": {
                "storage_path": f"{project_id}/final.mp4",
                "sha256": digest,
                "duration_seconds": 4.0,
                "voiceover_duration_seconds": 1.0,
                "video_duration_seconds": 4.0,
                "audio_truncated": False,
                "has_audio": True,
                "has_subtitles": True,
                "subtitle_path": f"{project_id}/subtitles/assemble_final.srt",
                "subtitle_cue_count": 1,
                "quality": {
                    "available": True,
                    "mean_volume_db": -20.0,
                    "max_volume_db": -1.0,
                    "silence_seconds": 0.5,
                    "black_seconds": black_seconds,
                    "has_audio": True,
                },
            }
        },
    )
    now = datetime.now(UTC)
    updated = replace(
        project,
        status=VideoProjectStatus.COMPLETED,
        steps=(assemble,),
        current_step_index=1,
        revision=project.revision + 1,
        updated_at=now,
    )
    await repository.save(updated)
    await repository.append_event(
        project_id,
        "video.project.provider_completed",
        {
            "operation": "tts",
            "provider": "tencent_mps",
            "model": "tts-l1-v3",
            "status": "succeeded",
            **({"task_id": task_id} if task_id is not None else {}),
        },
    )
    await session.flush()
    return project_id


async def test_review_projection_and_human_decision(
    client: AsyncClient,
    db_session: AsyncSession,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    project_id = await _review_project(client, db_session, tmp_path, monkeypatch)

    review = await client.get(f"/api/v1/video-projects/{project_id}/review")

    assert review.status_code == 200
    body = review.json()
    assert body["verdict"] == "pass"
    assert body["human_review"] is None
    assert body["facts"]["artifact_sha256_matches"] is True
    assert len(body["checks"]) == 13

    decided = await client.post(
        f"/api/v1/video-projects/{project_id}/review",
        json={
            "reviewer": "local-reviewer",
            "decision": "pass",
            "notes": "Looks acceptable.",
        },
    )

    assert decided.status_code == 200
    assert decided.json()["human_review"]["decision"] == "pass"
    assert decided.json()["human_review"]["reviewer"] == "local-reviewer"

    fetched = await client.get(f"/api/v1/video-projects/{project_id}/review")
    assert fetched.json()["human_review"]["decision"] == "pass"


async def test_review_fails_on_black_frames_and_blocks_pass(
    client: AsyncClient,
    db_session: AsyncSession,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    project_id = await _review_project(
        client,
        db_session,
        tmp_path,
        monkeypatch,
        black_seconds=2.0,
    )

    review = await client.get(f"/api/v1/video-projects/{project_id}/review")
    assert review.json()["verdict"] == "fail"

    blocked = await client.post(
        f"/api/v1/video-projects/{project_id}/review",
        json={"reviewer": "local-reviewer", "decision": "pass"},
    )

    assert blocked.status_code == 409
    assert blocked.json()["code"] == "REVIEW_GATE_BLOCKED"

    revise = await client.post(
        f"/api/v1/video-projects/{project_id}/review",
        json={"reviewer": "local-reviewer", "decision": "revise"},
    )
    assert revise.status_code == 200
    assert revise.json()["human_review"]["decision"] == "revise"


async def test_review_redacts_provider_task_ids_from_projection_and_bundle(
    client: AsyncClient,
    db_session: AsyncSession,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    project_id = await _review_project(
        client,
        db_session,
        tmp_path,
        monkeypatch,
        task_id="private-task",
    )

    review = await client.get(f"/api/v1/video-projects/{project_id}/review")

    assert review.json()["verdict"] == "pass"
    check = next(
        item
        for item in review.json()["checks"]
        if item["key"] == "receipts_redacted"
    )
    assert check["status"] == "pass"
    assert "private-task" not in review.text

    async def fake_contact_sheet(
        self: FfmpegContactSheet,
        video: Path,
        output_path: Path,
    ) -> Path:
        output_path.parent.mkdir(parents=True, exist_ok=True)
        output_path.write_bytes(b"jpeg")
        return output_path

    monkeypatch.setattr(FfmpegContactSheet, "create", fake_contact_sheet)
    bundle = await client.get(f"/api/v1/video-projects/{project_id}/review/bundle")
    assert bundle.status_code == 200
    with zipfile.ZipFile(io.BytesIO(bundle.content)) as archive:
        assert "private-task" not in archive.read("receipts.json").decode("utf-8")


async def test_review_bundle_contains_artifact_captions_and_facts(
    client: AsyncClient,
    db_session: AsyncSession,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    project_id = await _review_project(client, db_session, tmp_path, monkeypatch)

    async def fake_contact_sheet(
        self: FfmpegContactSheet,
        video: Path,
        output_path: Path,
    ) -> Path:
        output_path.parent.mkdir(parents=True, exist_ok=True)
        output_path.write_bytes(b"jpeg")
        return output_path

    monkeypatch.setattr(FfmpegContactSheet, "create", fake_contact_sheet)
    bundle = await client.get(f"/api/v1/video-projects/{project_id}/review/bundle")

    assert bundle.status_code == 200
    with zipfile.ZipFile(io.BytesIO(bundle.content)) as archive:
        assert set(archive.namelist()) == {
            "final.mp4",
            "captions.srt",
            "contact-sheet.jpg",
            "review.json",
            "receipts.json",
            "project.json",
        }


async def test_review_bundle_caches_contact_sheet_per_artifact_digest(
    client: AsyncClient,
    db_session: AsyncSession,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    project_id = await _review_project(client, db_session, tmp_path, monkeypatch)
    calls = 0

    async def counting_contact_sheet(
        self: FfmpegContactSheet,
        video: Path,
        output_path: Path,
    ) -> Path:
        nonlocal calls
        calls += 1
        output_path.parent.mkdir(parents=True, exist_ok=True)
        output_path.write_bytes(b"jpeg-cached")
        return output_path

    monkeypatch.setattr(FfmpegContactSheet, "create", counting_contact_sheet)
    first = await client.get(f"/api/v1/video-projects/{project_id}/review/bundle")
    second = await client.get(f"/api/v1/video-projects/{project_id}/review/bundle")

    assert first.status_code == 200
    assert second.status_code == 200
    assert calls == 1
