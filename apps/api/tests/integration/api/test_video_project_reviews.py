import hashlib
import io
import zipfile
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path
from uuid import UUID

import pytest
from httpx import AsyncClient
from sqlalchemy import update
from sqlalchemy.ext.asyncio import AsyncSession

from app.adapters.db.video_project_models import VideoProjectRecord
from app.adapters.db.video_project_repository import VideoProjectRepository
from app.adapters.media.ffmpeg_contact_sheet import FfmpegContactSheet
from app.api.routes import video_projects as video_project_routes
from app.domain.video.projects import (
    VideoProjectStatus,
    VideoProjectStep,
    VideoStepStatus,
)
from app.domain.video.scenes import GateKey, StepKey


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


async def _review_project(
    client: AsyncClient,
    session: AsyncSession,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    *,
    black_seconds: float = 0.0,
    task_id: str | None = None,
    created_by_user_id: str = "usr-synthetic-creator",
) -> UUID:
    monkeypatch.setattr(
        video_project_routes.settings,
        "video_project_output_dir",
        str(tmp_path),
    )
    binding = await _seed_bound_fact(client)
    response = await client.post(
        "/api/v1/video-projects",
        json={
            **binding,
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
    await session.execute(
        update(VideoProjectRecord)
        .where(VideoProjectRecord.id == project_id)
        .values(created_by_user_id=created_by_user_id)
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
    assert len(body["checks"]) == 14
    assert body["fact_binding_mode"] == "bound"
    assert body["fact_snapshot_id"] is not None
    assert body["fact_traceability"]["all_bound_facts_valid"] is True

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
    assert decided.json()["human_review"]["reviewer"] == "usr-synthetic-api-test"

    fetched = await client.get(f"/api/v1/video-projects/{project_id}/review")
    assert fetched.json()["human_review"]["decision"] == "pass"


async def test_review_blocks_self_review_and_ignores_free_text_reviewer(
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
        created_by_user_id="usr-synthetic-api-test",
    )
    attempt = await client.post(
        f"/api/v1/video-projects/{project_id}/review",
        json={
            "reviewer": "forged-other-reviewer",
            "decision": "pass",
            "notes": "Self-approval attempt.",
        },
    )
    assert attempt.status_code == 409
    assert attempt.json()["code"] == "SEPARATION_OF_DUTIES_VIOLATION"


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


async def test_review_bundle_redacts_all_cloud_presigned_params_and_enforces_whitelist(
    client: AsyncClient,
    db_session: AsyncSession,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import json

    from app.adapters.connectors.ssrf import SsrfGuard
    from app.api.routes.product_imports import get_ssrf_guard
    from app.application.video_project_reviews import (
        REVIEW_BUNDLE_BRIEF_KEYS,
        REVIEW_BUNDLE_PROJECT_KEYS,
        REVIEW_BUNDLE_STEP_KEYS,
    )
    from app.main import app

    class _PublicResolver:
        async def resolve(self, host: str) -> tuple[str, ...]:
            return ("93.184.216.34",)

    cos_query = (
        "q-sign-algorithm=sha1&q-ak=AKIDTESTSECRET&q-sign-time=1700000000%3B1700000900"
        "&q-key-time=1700000000%3B1700000900&q-header-list=host&q-url-param-list="
        "&q-signature=cossig999&x-cos-security-token=costok999"
    )
    oss_query = (
        "OSSAccessKeyId=LTAITESTSECRET&Expires=1700000900&Signature=osssig999"
        "&security-token=osstok999&x-oss-signature-version=OSS4-HMAC-SHA256"
    )
    gcs_query = (
        "GoogleAccessId=sa%40proj.iam.gserviceaccount.com"
        "&X-Goog-Algorithm=GOOG4-RSA-SHA256&X-Goog-Signature=googsig999"
    )
    s3_query = (
        "AWSAccessKeyId=AKIATESTSECRET&X-Amz-Algorithm=AWS4-HMAC-SHA256"
        "&X-Amz-Signature=amzsig999&X-Amz-Security-Token=amztok999"
    )
    cos_url = f"https://demo-1250000000.cos.ap-singapore.myqcloud.com/motion/ref.mp4?{cos_query}"
    oss_url = f"https://demo.oss-cn-hangzhou.aliyuncs.com/ref.png?{oss_query}"
    gcs_url = f"https://storage.googleapis.com/demo/ref.mp4?{gcs_query}"
    s3_url = f"https://demo.s3.amazonaws.com/ref.mp4?{s3_query}"

    monkeypatch.setattr(
        video_project_routes.settings,
        "video_project_output_dir",
        str(tmp_path),
    )
    app.dependency_overrides[get_ssrf_guard] = lambda: SsrfGuard(_PublicResolver())
    binding = await _seed_bound_fact(client)
    try:
        response = await client.post(
            "/api/v1/video-projects",
            json={
                **binding,
                "scene_key": "product_direct",
                "title": f"Review {cos_url}",
                "brief": {
                    "product_name": "Bottle warmer",
                    "selling_points": ["fast heating", f"see {gcs_url}"],
                    "usage_scene": "night feed",
                    "tone": "warm",
                    "duration_seconds": 4,
                    "motion_video_url": cos_url,
                    "product_url": s3_url,
                    "reference_images": [oss_url],
                    "brand_package": {
                        "name": "Demo",
                        "logo_url": oss_url,
                        "unlisted_nested_key": "LEAKED_NESTED_FIELD",
                    },
                    "prompt": f"Prompt referencing {s3_url}",
                    "unlisted_brief_key": "LEAKED_BRIEF_FIELD",
                },
            },
        )
    finally:
        app.dependency_overrides.pop(get_ssrf_guard, None)
    assert response.status_code == 201
    project_id = UUID(response.json()["id"])
    repository = VideoProjectRepository(session=db_session)
    project = await repository.get(project_id)
    assert project is not None

    artifact = tmp_path / str(project_id) / "final.mp4"
    artifact.parent.mkdir(parents=True)
    artifact.write_bytes(b"final-video")
    digest = hashlib.sha256(b"final-video").hexdigest()
    subtitle = tmp_path / str(project_id) / "subtitles" / "assemble_final.srt"
    subtitle.parent.mkdir(parents=True)
    subtitle.write_text(
        f"1\n00:00:00,000 --> 00:00:01,000\nCheck {cos_url}\n",
        encoding="utf-8",
    )

    assemble = VideoProjectStep(
        key=StepKey.ASSEMBLE_FINAL,
        label="Assemble",
        gate_after=GateKey.FINAL,
        status=VideoStepStatus.COMPLETED,
        output={
            "step": "assemble_final",
            "unlisted_output_key": "LEAKED_OUTPUT_FIELD",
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
                "prompt": f"Raw prompt {cos_url}",
                "unlisted_data_key": "LEAKED_DATA_FIELD",
                "quality": {
                    "available": True,
                    "mean_volume_db": -20.0,
                    "max_volume_db": -1.0,
                    "silence_seconds": 0.5,
                    "black_seconds": 0.0,
                    "has_audio": True,
                    "unlisted_quality_key": "LEAKED_QUALITY_FIELD",
                },
            },
        },
        error_message=f"error with {gcs_url}",
    )
    updated = replace(
        project,
        status=VideoProjectStatus.COMPLETED,
        steps=(assemble,),
        current_step_index=1,
        revision=project.revision + 1,
        updated_at=datetime.now(UTC),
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
            "task_id": "private-task-id",
            "raw_url": oss_url,
            "unlisted_receipt_key": "LEAKED_RECEIPT_FIELD",
        },
    )
    await repository.append_event(
        project_id,
        "video.project.human_reviewed",
        {
            "reviewer": "reviewer-1",
            "decision": "pass",
            "notes": f"Verified against {s3_url}",
            "technical_verdict": "pass",
            "unlisted_human_review_key": "LEAKED_HUMAN_FIELD",
        },
    )
    await db_session.flush()

    calls = 0

    async def fake_contact_sheet(
        self: FfmpegContactSheet,
        video: Path,
        output_path: Path,
    ) -> Path:
        nonlocal calls
        calls += 1
        output_path.parent.mkdir(parents=True, exist_ok=True)
        output_path.write_bytes(b"jpeg")
        return output_path

    monkeypatch.setattr(FfmpegContactSheet, "create", fake_contact_sheet)
    bundle = await client.get(f"/api/v1/video-projects/{project_id}/review/bundle")
    second_bundle = await client.get(f"/api/v1/video-projects/{project_id}/review/bundle")
    assert bundle.status_code == 200
    assert second_bundle.status_code == 200
    assert calls == 1

    forbidden_substrings = (
        "q-sign-algorithm",
        "q-ak",
        "q-sign-time",
        "q-key-time",
        "q-header-list",
        "q-url-param-list",
        "q-signature",
        "x-cos-security-token",
        "ossaccesskeyid",
        "security-token",
        "x-oss-",
        "googleaccessid",
        "x-goog-",
        "awsaccesskeyid",
        "x-amz-",
        "akidtestsecret",
        "ltaitestsecret",
        "akiatestsecret",
        "cossig999",
        "osssig999",
        "googsig999",
        "amzsig999",
        "costok999",
        "osstok999",
        "amztok999",
        "leaked_brief_field",
        "leaked_nested_field",
        "leaked_output_field",
        "leaked_data_field",
        "leaked_quality_field",
        "leaked_receipt_field",
        "leaked_human_field",
        "private-task-id",
        "https://",
        "http://",
        cos_query.casefold(),
        oss_query.casefold(),
        gcs_query.casefold(),
        s3_query.casefold(),
    )

    for candidate in (bundle, second_bundle):
        with zipfile.ZipFile(io.BytesIO(candidate.content)) as archive:
            assert "contact-sheet.jpg" in archive.namelist()
            for member in archive.namelist():
                content = archive.read(member).decode("latin-1").casefold()
                for token in forbidden_substrings:
                    assert token not in content, f"found forbidden token {token!r} in {member}"

            project_json = json.loads(archive.read("project.json").decode("utf-8"))
            assert set(project_json.keys()) == REVIEW_BUNDLE_PROJECT_KEYS
            assert set(project_json["brief"].keys()) <= REVIEW_BUNDLE_BRIEF_KEYS
            for step in project_json["steps"]:
                assert set(step.keys()) == REVIEW_BUNDLE_STEP_KEYS
            assert project_json["steps"][0]["output"]["data"]["artifact_ref"] == "final.mp4"
            assert project_json["steps"][0]["output"]["data"]["subtitle_ref"] == "captions.srt"
