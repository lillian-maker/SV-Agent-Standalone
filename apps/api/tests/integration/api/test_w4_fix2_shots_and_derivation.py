"""TDD tests for W4-FIX2 item 1 (ShotOutput B9 fields) & item 4 (derivation filtering)."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path
from uuid import UUID, uuid4

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import text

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
from app.domain.video.shots import ShotStatus, TransitionType, VideoShot
from app.settings import settings
from tests.integration.api.test_studio_b3_features import (
    HTTPS_ORIGIN,
    _csrf,
    _seed_and_login_tenant,
    _setup_committed_app,
)


async def _seed_talent_assets(factory) -> tuple[UUID, UUID]:
    suffix = uuid4().hex[:6]
    async with factory() as s, s.begin():
        avatar = await upsert_platform_talent_asset(
            s,
            asset_code=f"w4f2-av-{suffix}",
            subject_type="avatar_likeness",
            source_kind="platform_stock_licensed",
            provider_catalog_ref=f"fake-av-{suffix}",
            display_label="Licensed Presenter",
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
            asset_code=f"w4f2-vc-{suffix}",
            subject_type="voice",
            source_kind="platform_stock_licensed",
            provider_catalog_ref=f"fake-vc-{suffix}",
            display_label="Licensed Voice",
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


async def _seed_completed_source_project(
    factory,
    tenant_id: UUID,
    output_root: Path,
    *,
    title: str = "Source Project",
) -> UUID:
    now = datetime.now(UTC)
    pid_dir = output_root / "tenants" / str(tenant_id)
    proj = VideoProject.create(
        scene=SceneKey.FAST_MODE,
        title=title,
        brief={
            "prompt": title,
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
    clip_dir = pid_dir / str(proj.id) / "clips"
    clip_dir.mkdir(parents=True, exist_ok=True)
    clip_file = clip_dir / "shot-1.mp4"
    clip_file.write_bytes(b"fake-mp4-bytes")
    rel_clip = str(clip_file.relative_to(output_root))

    final_file = pid_dir / str(proj.id) / "final.mp4"
    final_file.write_bytes(b"fake-final-bytes")
    rel_final = str(final_file.relative_to(output_root))

    steps = tuple(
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
        for s in proj.steps
    )
    completed = proj.__class__(
        **{
            **{f: getattr(proj, f) for f in proj.__dataclass_fields__},
            "status": VideoProjectStatus.COMPLETED,
            "steps": steps,
        }
    )
    shot_id = uuid4()
    ver_id = uuid4()
    shot = VideoShot(
        id=shot_id,
        project_id=proj.id,
        position=1,
        visual_prompt="Bottle on clean desk",
        voiceover_text="温和舒适",
        caption_text="温和舒适",
        duration_seconds=15,
        transition_type=TransitionType.NONE,
        transition_duration_seconds=0.0,
        bound_fact_ids=(),
        status=ShotStatus.SUCCEEDED,
        current_version_id=None,
        current_version_number=0,
        invalidated_downstream=False,
        created_at=now,
        updated_at=now,
        clip_storage_path=rel_clip,
    )
    from app.domain.video.shots import VideoShotVersion

    ver = VideoShotVersion(
        id=ver_id,
        shot_id=shot_id,
        project_id=proj.id,
        version_number=1,
        status=ShotStatus.SUCCEEDED,
        prompt_snapshot=shot.visual_prompt,
        voiceover_snapshot=shot.voiceover_text,
        caption_snapshot=shot.caption_text,
        duration_seconds=15,
        requested_provider_duration_seconds=15,
        bound_fact_ids_snapshot=(),
        model="fake-video-v1",
        resolution="720p",
        aspect_ratio="9:16",
        seed=None,
        consistency_mode="text_only",
        degraded_fields=(),
        input_digest="a" * 64,
        idempotency_key=f"src-ver-{uuid4().hex}",
        keyframe_storage_path=None,
        keyframe_sha256=None,
        clip_storage_path=rel_clip,
        clip_sha256="b" * 64,
        clip_duration_seconds=15.0,
        tts_storage_path=None,
        tts_sha256=None,
        tts_duration_seconds=None,
        credits_reserved=0,
        credits_settled=0,
        credits_released=0,
        error_code=None,
        error_detail=None,
        regenerate_reason=None,
        created_at=now,
        updated_at=now,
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
            await VideoProjectRepository(s, tenant_id=tenant_id).add(completed)
            s_repo = VideoShotRepository(s, tenant_id=tenant_id)
            await s_repo.add_shot(shot)
            await s_repo.create_shot_version(ver)
            await s_repo.update_shot(
                proj.id,
                shot_id,
                values={"current_version_id": ver_id, "current_version_number": 1},
            )
    return proj.id


async def test_shot_output_returns_b9_fields_across_all_shot_endpoints_and_defaults_for_legacy(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    app, factory, engine, provider = await _setup_committed_app(monkeypatch)
    monkeypatch.setattr(settings, "studio_feature_avatar_dubbing", True)
    try:
        tid, _bid, _sub, sid, csrf = await _seed_and_login_tenant(
            app, factory, provider, label="w4f2shot"
        )
        async with factory() as s, s.begin():
            await s.execute(
                text(
                    "INSERT INTO tenant_points_accounts "
                    "(tenant_id, synthetic_credit_limit, updated_at) "
                    "VALUES (:tid, 50000, :now) "
                    "ON CONFLICT (tenant_id) DO UPDATE SET synthetic_credit_limit = 50000"
                ),
                {"tid": tid, "now": datetime.now(UTC)},
            )
        avatar_id, voice_id = await _seed_talent_assets(factory)

        async with AsyncClient(transport=ASGITransport(app=app), base_url=HTTPS_ORIGIN) as client:
            client.cookies.set(WEB_SESSION_COOKIE_NAME, sid)
            r_proj = await client.post(
                "/api/v1/studio/video-projects",
                headers=_csrf(csrf, idem=f"p-{uuid4().hex}"),
                json={
                    "title": "B9 Shot Echo Project",
                    "target_duration_seconds": 15,
                    "aspect_ratio": "9:16",
                    "fast_mode": True,
                },
            )
            assert r_proj.status_code == 201, r_proj.text
            project_id = r_proj.json()["id"]

            # 1. Legacy standard_gen shot without B9 fields.
            r_std = await client.post(
                f"/api/v1/video-projects/{project_id}/shots",
                headers=_csrf(csrf),
                json={
                    "visual_prompt": "Standard bottle shot",
                    "voiceover_text": "",
                    "duration_seconds": 5,
                },
            )
            assert r_std.status_code == 201, r_std.text
            std_body = r_std.json()
            assert std_body["shot_kind"] == "standard_gen"
            assert std_body["avatar_asset_id"] is None
            assert std_body["avatar_owner_scope"] is None
            assert std_body["voice_asset_id"] is None
            assert std_body["voice_owner_scope"] is None
            assert std_body["locale"] == "zh-CN"
            assert std_body["target_region"] is None
            assert std_body["lip_sync_enabled"] is False

            # 2. Avatar shot with all 8 B9 fields.
            r_av = await client.post(
                f"/api/v1/video-projects/{project_id}/shots",
                headers=_csrf(csrf),
                json={
                    "visual_prompt": "Presenter talking head",
                    "voiceover_text": "温和舒适",
                    "duration_seconds": 5,
                    "shot_kind": "avatar_talking_head",
                    "avatar_asset_id": str(avatar_id),
                    "avatar_owner_scope": "platform",
                    "voice_asset_id": str(voice_id),
                    "voice_owner_scope": "platform",
                    "locale": "zh-CN",
                    "target_region": "CN",
                    "lip_sync_enabled": True,
                },
            )
            assert r_av.status_code == 201, r_av.text
            av_body = r_av.json()
            av_shot_id = av_body["id"]

            expected_b9 = {
                "shot_kind": "avatar_talking_head",
                "avatar_asset_id": str(avatar_id),
                "avatar_owner_scope": "platform",
                "voice_asset_id": str(voice_id),
                "voice_owner_scope": "platform",
                "locale": "zh-CN",
                "target_region": "CN",
                "lip_sync_enabled": True,
            }
            for k, v in expected_b9.items():
                assert av_body[k] == v, f"create shot mismatch {k}: {av_body.get(k)!r} != {v!r}"

            # 3. GET list echoes both.
            r_list = await client.get(f"/api/v1/video-projects/{project_id}/shots")
            assert r_list.status_code == 200
            items_by_id = {it["id"]: it for it in r_list.json()["items"]}
            for k, v in expected_b9.items():
                assert items_by_id[av_shot_id][k] == v
            assert items_by_id[std_body["id"]]["shot_kind"] == "standard_gen"
            assert items_by_id[std_body["id"]]["lip_sync_enabled"] is False
            assert items_by_id[std_body["id"]]["avatar_asset_id"] is None

            # 4. PATCH echoes all 8 fields.
            r_patch = await client.patch(
                f"/api/v1/video-projects/{project_id}/shots/{av_shot_id}",
                headers=_csrf(csrf),
                json={"visual_prompt": "Presenter talking head updated"},
            )
            assert r_patch.status_code == 200, r_patch.text
            for k, v in expected_b9.items():
                assert r_patch.json()[k] == v

            # 5. PUT order echoes all 8 fields.
            r_order = await client.put(
                f"/api/v1/video-projects/{project_id}/shots/order",
                headers=_csrf(csrf),
                json={"shot_ids": [av_shot_id, std_body["id"]]},
            )
            assert r_order.status_code == 200, r_order.text
            ordered_by_id = {it["id"]: it for it in r_order.json()["items"]}
            for k, v in expected_b9.items():
                assert ordered_by_id[av_shot_id][k] == v

            # 6. generate & regenerate carry B9 fields.
            r_gen = await client.post(
                f"/api/v1/video-projects/{project_id}/shots/{av_shot_id}/generate",
                headers=_csrf(csrf, idem=f"gen-{uuid4().hex}"),
            )
            assert r_gen.status_code == 202, r_gen.text
            for k, v in expected_b9.items():
                assert r_gen.json()[k] == v

            r_regen = await client.post(
                f"/api/v1/video-projects/{project_id}/shots/{av_shot_id}/regenerate",
                headers=_csrf(csrf, idem=f"regen-{uuid4().hex}"),
                json={"reason": "better pacing"},
            )
            assert r_regen.status_code in (202, 409), r_regen.text
            if r_regen.status_code == 202:
                for k, v in expected_b9.items():
                    assert r_regen.json()[k] == v

            # 7. cancel echoes all 8 fields.
            r_cancel = await client.post(
                f"/api/v1/video-projects/{project_id}/shots/{av_shot_id}/cancel",
                headers=_csrf(csrf),
            )
            assert r_cancel.status_code == 200, r_cancel.text
            for k, v in expected_b9.items():
                assert r_cancel.json()[k] == v

            # 8. Project detail succeeds and shot list still returns all 8 fields.
            r_detail = await client.get(f"/api/v1/studio/video-projects/{project_id}")
            assert r_detail.status_code == 200
            r_list_after = await client.get(f"/api/v1/video-projects/{project_id}/shots")
            assert r_list_after.status_code == 200
            re_av = next(it for it in r_list_after.json()["items"] if it["id"] == av_shot_id)
            for k, v in expected_b9.items():
                assert re_av[k] == v
    finally:
        await engine.dispose()


async def test_project_derivation_filtering_and_cross_tenant_isolation(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    app, factory, engine, provider = await _setup_committed_app(monkeypatch)
    monkeypatch.setattr(settings, "studio_feature_avatar_dubbing", True)
    monkeypatch.setattr(settings, "studio_feature_multi_aspect_ratio", True)
    monkeypatch.setattr(settings, "video_project_output_dir", str(tmp_path))
    try:
        tid_a, _ba, _suba, sid_a, csrf_a = await _seed_and_login_tenant(
            app, factory, provider, label="w4f2dera"
        )
        _tid_b, _bb, _subb, sid_b, _csrf_b = await _seed_and_login_tenant(
            app, factory, provider, label="w4f2derb"
        )
        avatar_id, voice_id = await _seed_talent_assets(factory)
        source_id = await _seed_completed_source_project(
            factory, tid_a, tmp_path, title="Main Source 9x16"
        )

        async with AsyncClient(transport=ASGITransport(app=app), base_url=HTTPS_ORIGIN) as client:
            client.cookies.set(WEB_SESSION_COOKIE_NAME, sid_a)

            # Source project has null derivation fields.
            r_src = await client.get(f"/api/v1/studio/video-projects/{source_id}")
            assert r_src.status_code == 200
            assert r_src.json()["parent_project_id"] is None
            assert r_src.json()["derivation_kind"] is None

            # Derive aspect_ratio child.
            r_ar = await client.post(
                f"/api/v1/studio/video-projects/{source_id}/derive-aspect-ratios",
                headers=_csrf(csrf_a, idem=f"ar-{uuid4().hex}"),
                json={"target_aspect_ratios": ["16:9"], "mode": "crop_reframe"},
            )
            assert r_ar.status_code == 201, r_ar.text
            ar_child_id = r_ar.json()["derived"][0]["project_id"]

            # Derive locale child (voice only -> avatar_asset_id echoed as None).
            r_loc1 = await client.post(
                f"/api/v1/studio/video-projects/{source_id}/derive-locales",
                headers=_csrf(csrf_a, idem=f"loc1-{uuid4().hex}"),
                json={
                    "target_locale": "en-US",
                    "target_region": "US",
                    "derivation_mode": "dub_only",
                    "voice_asset_id": str(voice_id),
                    "voice_owner_scope": "platform",
                },
            )
            assert r_loc1.status_code == 201, r_loc1.text
            loc1_body = r_loc1.json()
            assert loc1_body["voice_asset_id"] == str(voice_id)
            assert loc1_body["avatar_asset_id"] is None
            assert loc1_body["derivation_kind"] == "multilingual_dub"
            loc1_child_id = loc1_body["project_id"]

            # Derive locale child with both voice and avatar echoed.
            r_loc2 = await client.post(
                f"/api/v1/studio/video-projects/{source_id}/derive-locales",
                headers=_csrf(csrf_a, idem=f"loc2-{uuid4().hex}"),
                json={
                    "target_locale": "en-US",
                    "target_region": "US",
                    "derivation_mode": "dub_and_lipsync",
                    "voice_asset_id": str(voice_id),
                    "voice_owner_scope": "platform",
                    "avatar_asset_id": str(avatar_id),
                    "avatar_owner_scope": "platform",
                },
            )
            assert r_loc2.status_code == 201, r_loc2.text
            loc2_body = r_loc2.json()
            assert loc2_body["voice_asset_id"] == str(voice_id)
            assert loc2_body["avatar_asset_id"] == str(avatar_id)
            assert loc2_body["derivation_kind"] == "multilingual_dub"
            loc2_child_id = loc2_body["project_id"]

            # DB column video_projects.derivation_kind MUST also store "multilingual_dub".
            async with factory() as s:
                db_kind_1 = await s.scalar(
                    text("SELECT derivation_kind FROM video_projects WHERE id = :id"),
                    {"id": UUID(loc1_child_id)},
                )
                db_kind_2 = await s.scalar(
                    text("SELECT derivation_kind FROM video_projects WHERE id = :id"),
                    {"id": UUID(loc2_child_id)},
                )
            assert db_kind_1 == "multilingual_dub"
            assert db_kind_2 == "multilingual_dub"

            # List filtered by parent_project_id returns children only with derivation_kind.
            r_filtered = await client.get(
                "/api/v1/studio/video-projects",
                params={"parent_project_id": str(source_id)},
            )
            assert r_filtered.status_code == 200
            items_by_id = {it["id"]: it for it in r_filtered.json()["items"]}
            assert set(items_by_id.keys()) == {ar_child_id, loc1_child_id, loc2_child_id}
            assert items_by_id[ar_child_id]["parent_project_id"] == str(source_id)
            assert items_by_id[ar_child_id]["derivation_kind"] == "aspect_ratio"
            assert items_by_id[loc1_child_id]["parent_project_id"] == str(source_id)
            assert items_by_id[loc1_child_id]["derivation_kind"] == "multilingual_dub"
            assert items_by_id[loc2_child_id]["parent_project_id"] == str(source_id)
            assert items_by_id[loc2_child_id]["derivation_kind"] == "multilingual_dub"

            # Detail matches summary.
            r_ar_det = await client.get(f"/api/v1/studio/video-projects/{ar_child_id}")
            assert r_ar_det.status_code == 200
            assert r_ar_det.json()["parent_project_id"] == str(source_id)
            assert r_ar_det.json()["derivation_kind"] == "aspect_ratio"

            r_loc_det = await client.get(f"/api/v1/studio/video-projects/{loc1_child_id}")
            assert r_loc_det.status_code == 200
            assert r_loc_det.json()["parent_project_id"] == str(source_id)
            assert r_loc_det.json()["derivation_kind"] == "multilingual_dub"

            # Cross-tenant filter returns empty list with no leak.
            client.cookies.set(WEB_SESSION_COOKIE_NAME, sid_b)
            r_cross = await client.get(
                "/api/v1/studio/video-projects",
                params={"parent_project_id": str(source_id)},
            )
            assert r_cross.status_code == 200
            assert r_cross.json()["items"] == []
            assert r_cross.json()["has_more"] is False
            assert r_cross.json()["next_cursor"] is None
    finally:
        await engine.dispose()
