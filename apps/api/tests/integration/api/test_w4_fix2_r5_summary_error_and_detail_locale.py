"""TDD tests for W4-FIX2 R5:
1. StudioProjectSummary.error_code matches StudioProjectDetailOutput.error_code without N+1 queries.
2. StudioProjectDetailOutput.language (normalized BCP-47, default 'zh-CN') & source_locale (multilingual_dub only).
"""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path
from uuid import UUID, uuid4

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import event, text

from app.adapters.db.tenant_guard import tenant_scope
from app.adapters.db.video_project_repository import VideoProjectRepository
from app.adapters.db.video_shot_repository import VideoShotRepository
from app.application.talent_rights import upsert_platform_talent_asset
from app.domain.identity.web_session import WEB_SESSION_COOKIE_NAME
from app.domain.video.projects import (
    FactBindingMode,
    VideoProject,
    VideoProjectStatus,
    VideoStepStatus,
)
from app.domain.video.scenes import SceneKey, StepKey
from app.domain.video.shots import ShotStatus, TransitionType, VideoShot, VideoShotVersion
from app.settings import settings
from tests.integration.api.test_studio_b3_features import (
    HTTPS_ORIGIN,
    _csrf,
    _seed_and_login_tenant,
    _setup_committed_app,
)


def _make_shot_and_version(
    *,
    project_id: UUID,
    position: int = 1,
    status: ShotStatus = ShotStatus.PENDING,
    duration_seconds: int = 5,
    error_code: str | None = None,
    clip_storage_path: str | None = None,
    locale: str = "zh-CN",
    target_region: str | None = None,
    now: datetime,
) -> tuple[VideoShot, VideoShotVersion]:
    shot_id = uuid4()
    ver_id = uuid4()
    shot = VideoShot(
        id=shot_id,
        project_id=project_id,
        position=position,
        visual_prompt="Bottle on clean desk",
        voiceover_text="恒温随行杯，全天保暖。",
        caption_text="恒温随行杯",
        duration_seconds=duration_seconds,
        transition_type=TransitionType.NONE,
        transition_duration_seconds=0.0,
        bound_fact_ids=(),
        status=status,
        current_version_id=None,
        current_version_number=0,
        invalidated_downstream=False,
        created_at=now,
        updated_at=now,
        clip_storage_path=clip_storage_path,
        locale=locale,
        target_region=target_region,
    )
    ver = VideoShotVersion(
        id=ver_id,
        shot_id=shot_id,
        project_id=project_id,
        version_number=1,
        status=status,
        prompt_snapshot=shot.visual_prompt,
        voiceover_snapshot=shot.voiceover_text,
        caption_snapshot=shot.caption_text,
        duration_seconds=duration_seconds,
        requested_provider_duration_seconds=duration_seconds,
        bound_fact_ids_snapshot=(),
        model="fake-video-v1",
        resolution="720p",
        aspect_ratio="9:16",
        seed=None,
        consistency_mode="text_only",
        degraded_fields=(),
        input_digest="a" * 64,
        idempotency_key=f"r5-ver-{uuid4().hex}",
        keyframe_storage_path=None,
        keyframe_sha256=None,
        clip_storage_path=clip_storage_path,
        clip_sha256="b" * 64 if clip_storage_path else None,
        clip_duration_seconds=float(duration_seconds) if clip_storage_path else None,
        tts_storage_path=None,
        tts_sha256=None,
        tts_duration_seconds=None,
        credits_reserved=0,
        credits_settled=0,
        credits_released=0,
        error_code=error_code,
        error_detail="blocked" if error_code else None,
        regenerate_reason=None,
        created_at=now,
        updated_at=now,
        locale=locale,
        target_region=target_region,
    )
    return shot, ver


async def _seed_talent_assets(factory) -> tuple[UUID, UUID]:
    suffix = uuid4().hex[:6]
    async with factory() as s, s.begin():
        avatar = await upsert_platform_talent_asset(
            s,
            asset_code=f"w4f2r5-av-{suffix}",
            subject_type="avatar_likeness",
            source_kind="platform_stock_licensed",
            provider_catalog_ref=f"fake-av-{suffix}",
            display_label="R5 Avatar",
            supported_locales=["zh-CN", "en-US"],
            allowed_shot_kinds=["avatar_talking_head", "product_holding_live"],
            allowed_regions=["CN", "US"],
            rights_status="authorized",
            review_status="approved",
            actor_age_verified_adult=True,
            actor_id="ops",
        )
        voice = await upsert_platform_talent_asset(
            s,
            asset_code=f"w4f2r5-vc-{suffix}",
            subject_type="voice",
            source_kind="platform_stock_licensed",
            provider_catalog_ref=f"fake-vc-{suffix}",
            display_label="R5 Voice",
            supported_locales=["zh-CN", "en-US"],
            allowed_shot_kinds=[
                "standard_gen",
                "avatar_talking_head",
                "product_holding_live",
            ],
            allowed_regions=["CN", "US"],
            rights_status="authorized",
            review_status="approved",
            actor_age_verified_adult=True,
            actor_id="ops",
        )
    return avatar.id, voice.id


def _clone_project(proj: VideoProject, **updates) -> VideoProject:
    return proj.__class__(
        **{**{f: getattr(proj, f) for f in proj.__dataclass_fields__}, **updates}
    )


async def test_project_list_summary_error_code_matches_detail_and_avoids_n_plus_1(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    app, factory, engine, provider = await _setup_committed_app(monkeypatch)
    try:
        tenant_id, _bid, _sub, sid, _csrf_tok = await _seed_and_login_tenant(
            app, factory, provider, label="w4f2r5list"
        )
        now = datetime.now(UTC)

        # Project A: healthy project -> error_code is None
        proj_ok = VideoProject.create(
            scene=SceneKey.FAST_MODE,
            title="R5 Healthy Project",
            brief={"prompt": "ok", "aspect_ratio": "9:16", "duration_seconds": 15},
            now=now,
            fact_binding_mode=FactBindingMode.EXEMPT,
            target_duration_seconds=15,
        )

        # Project B: current_step failed with MEDIA_ASSEMBLY_ERROR
        proj_step_fail = VideoProject.create(
            scene=SceneKey.FAST_MODE,
            title="R5 Failed Step Project",
            brief={"prompt": "fail", "aspect_ratio": "9:16", "duration_seconds": 15},
            now=now,
            fact_binding_mode=FactBindingMode.EXEMPT,
            target_duration_seconds=15,
        )
        failed_steps = tuple(
            s.__class__(
                key=s.key,
                label=s.label,
                gate_after=s.gate_after,
                status=VideoStepStatus.FAILED if i == 0 else s.status,
                output=s.output,
                error_code="MEDIA_ASSEMBLY_ERROR" if i == 0 else None,
                error_message="assembly failed" if i == 0 else None,
                started_at=now if i == 0 else None,
                finished_at=now if i == 0 else None,
            )
            for i, s in enumerate(proj_step_fail.steps)
        )
        proj_step_fail = _clone_project(
            proj_step_fail,
            status=VideoProjectStatus.FAILED,
            current_step_index=0,
            steps=failed_steps,
        )

        # Project C: pending shot whose current version has error_code=INSUFFICIENT_CREDITS
        proj_shot_block_1 = VideoProject.create(
            scene=SceneKey.FAST_MODE,
            title="R5 Shot Blocked Credits 1",
            brief={"prompt": "blocked1", "aspect_ratio": "9:16", "duration_seconds": 15},
            now=now,
            fact_binding_mode=FactBindingMode.EXEMPT,
            target_duration_seconds=15,
        )
        shot_1, ver_1 = _make_shot_and_version(
            project_id=proj_shot_block_1.id,
            status=ShotStatus.PENDING,
            error_code="INSUFFICIENT_CREDITS",
            now=now,
        )

        # Project D: second pending shot blocked with QUOTA_CONCURRENT_SHOTS (verifies <=1 batch query)
        proj_shot_block_2 = VideoProject.create(
            scene=SceneKey.FAST_MODE,
            title="R5 Shot Blocked Quota 2",
            brief={"prompt": "blocked2", "aspect_ratio": "9:16", "duration_seconds": 15},
            now=now,
            fact_binding_mode=FactBindingMode.EXEMPT,
            target_duration_seconds=15,
        )
        shot_2, ver_2 = _make_shot_and_version(
            project_id=proj_shot_block_2.id,
            status=ShotStatus.PENDING,
            error_code="QUOTA_CONCURRENT_SHOTS",
            now=now,
        )

        async with factory() as s, s.begin():
            with tenant_scope(tenant_id):
                proj_repo = VideoProjectRepository(s, tenant_id=tenant_id)
                shot_repo = VideoShotRepository(s, tenant_id=tenant_id)
                for p in (proj_ok, proj_step_fail, proj_shot_block_1, proj_shot_block_2):
                    await proj_repo.add(p)
                for p, sh, ver in (
                    (proj_shot_block_1, shot_1, ver_1),
                    (proj_shot_block_2, shot_2, ver_2),
                ):
                    await shot_repo.add_shot(sh)
                    await shot_repo.create_shot_version(ver)
                    await shot_repo.update_shot(
                        p.id,
                        sh.id,
                        values={"current_version_id": ver.id, "current_version_number": 1},
                    )

        shot_version_queries = 0

        def _count_shot_ver_sql(_conn, _cursor, statement: str, _params, _ctx, _many) -> None:
            nonlocal shot_version_queries
            if "video_project_shot_versions" in statement.lower():
                shot_version_queries += 1

        event.listen(engine.sync_engine, "before_cursor_execute", _count_shot_ver_sql)
        try:
            async with AsyncClient(
                transport=ASGITransport(app=app),
                base_url=HTTPS_ORIGIN,
                cookies={WEB_SESSION_COOKIE_NAME: sid},
            ) as client:
                list_resp = await client.get("/api/v1/studio/video-projects?limit=20")
                assert list_resp.status_code == 200, list_resp.text
                list_queries = shot_version_queries
                items = {row["id"]: row for row in list_resp.json()["items"]}

                event.remove(engine.sync_engine, "before_cursor_execute", _count_shot_ver_sql)

                assert list_queries <= 1, (
                    f"Expected at most 1 batched query to video_project_shot_versions, got {list_queries}"
                )

                for pid, expected_error in (
                    (str(proj_ok.id), None),
                    (str(proj_step_fail.id), "MEDIA_ASSEMBLY_ERROR"),
                    (str(proj_shot_block_1.id), "INSUFFICIENT_CREDITS"),
                    (str(proj_shot_block_2.id), "QUOTA_CONCURRENT_SHOTS"),
                ):
                    assert pid in items, f"Missing project {pid} in list"
                    detail_resp = await client.get(f"/api/v1/studio/video-projects/{pid}")
                    assert detail_resp.status_code == 200, detail_resp.text
                    detail = detail_resp.json()
                    assert items[pid]["error_code"] == expected_error
                    assert items[pid]["error_code"] == detail["error_code"]
                    assert items[pid]["status"] == detail["status"]
        finally:
            if event.contains(engine.sync_engine, "before_cursor_execute", _count_shot_ver_sql):
                event.remove(engine.sync_engine, "before_cursor_execute", _count_shot_ver_sql)
    finally:
        await engine.dispose()


async def test_project_detail_returns_normalized_language_and_source_locale(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    app, factory, engine, provider = await _setup_committed_app(monkeypatch)
    monkeypatch.setattr(settings, "studio_feature_avatar_dubbing", True)
    monkeypatch.setattr(settings, "video_project_output_dir", str(tmp_path))
    monkeypatch.setattr(settings, "paid_calls_enabled", True)
    try:
        tenant_id, _bid, _sub, sid, csrf_tok = await _seed_and_login_tenant(
            app, factory, provider, label="w4f2r5loc"
        )
        _avatar_id, voice_id = await _seed_talent_assets(factory)
        now = datetime.now(UTC)

        # 1. Default project without brief.language -> language="zh-CN", source_locale=None
        proj_default = VideoProject.create(
            scene=SceneKey.FAST_MODE,
            title="R5 Default Lang",
            brief={"prompt": "default", "aspect_ratio": "9:16", "duration_seconds": 15},
            now=now,
            fact_binding_mode=FactBindingMode.EXEMPT,
            target_duration_seconds=15,
        )

        # 2. Project with brief.language="en" (non-multilingual) -> language="en-US", source_locale=None
        proj_en = VideoProject.create(
            scene=SceneKey.FAST_MODE,
            title="R5 English Root",
            brief={
                "prompt": "en",
                "aspect_ratio": "9:16",
                "duration_seconds": 15,
                "language": "en",
                "source_locale": "zh-CN",
            },
            now=now,
            fact_binding_mode=FactBindingMode.EXEMPT,
            target_duration_seconds=15,
        )

        # 3. Completed zh-CN source project for derive-locales
        proj_src = VideoProject.create(
            scene=SceneKey.FAST_MODE,
            title="R5 Dubbing Source",
            brief={
                "prompt": "src",
                "aspect_ratio": "9:16",
                "duration_seconds": 15,
                "language": "zh-CN",
                "target_region": "US",
            },
            now=now,
            fact_binding_mode=FactBindingMode.EXEMPT,
            target_duration_seconds=15,
            sell_price_card_version="sell-provisional-v3",
        )
        pid_dir = tmp_path / "tenants" / str(tenant_id) / str(proj_src.id)
        clip_dir = pid_dir / "clips"
        clip_dir.mkdir(parents=True, exist_ok=True)
        clip_file = clip_dir / "shot-1.mp4"
        clip_file.write_bytes(b"fake-mp4")
        rel_clip = str(clip_file.relative_to(tmp_path))
        final_file = pid_dir / "final.mp4"
        final_file.write_bytes(b"fake-final")
        rel_final = str(final_file.relative_to(tmp_path))
        completed_steps = tuple(
            s.__class__(
                key=s.key,
                label=s.label,
                gate_after=s.gate_after,
                status=VideoStepStatus.COMPLETED,
                output=(
                    {"data": {"storage_path": rel_final, "duration_seconds": 15.0}}
                    if s.key is StepKey.ASSEMBLE_FINAL
                    else {"ok": True}
                ),
                error_code=None,
                error_message=None,
                started_at=now,
                finished_at=now,
            )
            for s in proj_src.steps
        )
        proj_src = _clone_project(
            proj_src,
            status=VideoProjectStatus.COMPLETED,
            steps=completed_steps,
        )
        src_shot, src_ver = _make_shot_and_version(
            project_id=proj_src.id,
            status=ShotStatus.SUCCEEDED,
            duration_seconds=15,
            clip_storage_path=rel_clip,
            locale="zh-CN",
            target_region="US",
            now=now,
        )

        # 4. Aspect-ratio child project with brief.language="en" -> source_locale=None
        proj_ar_child = VideoProject.create(
            scene=SceneKey.FAST_MODE,
            title="R5 AR Child",
            brief={
                "prompt": "ar",
                "aspect_ratio": "16:9",
                "duration_seconds": 15,
                "language": "en",
                "source_locale": "zh-CN",
            },
            now=now,
            fact_binding_mode=FactBindingMode.EXEMPT,
            target_duration_seconds=15,
            parent_project_id=proj_src.id,
            derivation_kind="aspect_ratio",
        )

        async with factory() as s, s.begin():
            await s.execute(
                text(
                    "INSERT INTO tenant_points_accounts "
                    "(tenant_id, synthetic_credit_limit, updated_at) "
                    "VALUES (:tid, 50000, :now) "
                    "ON CONFLICT (tenant_id) DO UPDATE SET synthetic_credit_limit = 50000"
                ),
                {"tid": tenant_id, "now": now},
            )
            with tenant_scope(tenant_id):
                proj_repo = VideoProjectRepository(s, tenant_id=tenant_id)
                shot_repo = VideoShotRepository(s, tenant_id=tenant_id)
                for p in (proj_default, proj_en, proj_src, proj_ar_child):
                    await proj_repo.add(p)
                await shot_repo.add_shot(src_shot)
                await shot_repo.create_shot_version(src_ver)
                await shot_repo.update_shot(
                    proj_src.id,
                    src_shot.id,
                    values={"current_version_id": src_ver.id, "current_version_number": 1},
                )

        async with AsyncClient(
            transport=ASGITransport(app=app),
            base_url=HTTPS_ORIGIN,
            cookies={WEB_SESSION_COOKIE_NAME: sid},
        ) as client:
            r_def = await client.get(f"/api/v1/studio/video-projects/{proj_default.id}")
            assert r_def.status_code == 200, r_def.text
            assert r_def.json()["language"] == "zh-CN"
            assert r_def.json()["source_locale"] is None

            r_en = await client.get(f"/api/v1/studio/video-projects/{proj_en.id}")
            assert r_en.status_code == 200, r_en.text
            assert r_en.json()["language"] == "en-US"
            assert r_en.json()["source_locale"] is None

            r_ar = await client.get(f"/api/v1/studio/video-projects/{proj_ar_child.id}")
            assert r_ar.status_code == 200, r_ar.text
            assert r_ar.json()["language"] == "en-US"
            assert r_ar.json()["source_locale"] is None

            derive_resp = await client.post(
                f"/api/v1/studio/video-projects/{proj_src.id}/derive-locales",
                headers=_csrf(csrf_tok, idem=f"r5-dub-{uuid4().hex}"),
                json={
                    "target_locale": "en-US",
                    "target_region": "US",
                    "derivation_mode": "dub_only",
                    "voice_asset_id": str(voice_id),
                    "voice_owner_scope": "platform",
                    "acknowledge_disclosure_responsibility": True,
                },
            )
            assert derive_resp.status_code == 201, derive_resp.text
            child_id = derive_resp.json()["project_id"]

            r_child = await client.get(f"/api/v1/studio/video-projects/{child_id}")
            assert r_child.status_code == 200, r_child.text
            child = r_child.json()
            assert child["derivation_kind"] == "multilingual_dub"
            assert child["language"] == "en-US"
            assert child["source_locale"] == "zh-CN"
    finally:
        await engine.dispose()
