"""Integration tests for W4-FIX1 Studio contract fields (C-01, C-02, C-04, C-05, C-06, C-07)."""

from __future__ import annotations

import re
from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import text

from app.adapters.db.media_asset_models import AssetRenditionRecord, MediaAssetRecord
from app.adapters.db.tenant_guard import tenant_scope
from app.adapters.db.video_project_repository import VideoProjectRepository
from app.adapters.db.video_shot_models import VideoProjectShotVersionRecord
from app.adapters.db.video_shot_repository import VideoShotRepository
from app.domain.identity.web_session import WEB_SESSION_COOKIE_NAME
from app.domain.video.projects import FactBindingMode, VideoProject
from app.domain.video.scenes import SceneKey
from app.domain.video.shots import ShotStatus, TransitionType, VideoShot
from tests.integration.api.test_studio_b3_features import (
    HTTPS_ORIGIN,
    _csrf,
    _seed_and_login_tenant,
    _setup_committed_app,
)

_FORBIDDEN_USER_MSG_RE = re.compile(
    r"(tokenhub|tencent|qcloud|elevenlabs|seedance|seedream|pixverse|kling|vidu|hunyuan|"
    r"estimated_cost_cny|cost_per_credit_cny|unit_price|\bcny\b)",
    re.IGNORECASE,
)


async def _seed_product_with_facts(
    factory,
    tenant_id: UUID,
    *,
    title: str,
    claims: list[tuple[str, str]],
) -> tuple[UUID, UUID, list[UUID]]:
    now = datetime.now(UTC)
    prod_id = uuid4()
    snap_id = uuid4()
    fact_ids: list[UUID] = []
    async with factory() as s, s.begin():
        await s.execute(
            text(
                "INSERT INTO product_sources (id, tenant_id, source_type, retrieved_at, "
                "content_digest, raw_payload, parse_status) "
                "VALUES (:id, :tid, 'manual', :now, :dig, '{}'::jsonb, 'parsed')"
            ),
            {"id": prod_id, "tid": tenant_id, "now": now, "dig": uuid4().hex * 2},
        )
        await s.execute(
            text(
                "INSERT INTO product_snapshots (id, source_id, title, category_path, images, "
                "canonical_digest, created_at) "
                "VALUES (:id, :pid, :title, '[]'::jsonb, '[]'::jsonb, :dig, :now)"
            ),
            {
                "id": snap_id,
                "pid": prod_id,
                "title": title,
                "dig": uuid4().hex * 2,
                "now": now,
            },
        )
        for claim, status in claims:
            fid = uuid4()
            fact_ids.append(fid)
            await s.execute(
                text(
                    "INSERT INTO product_facts "
                    "(id, snapshot_id, claim_type, claim, value, evidence_kind, "
                    "evidence_locator, evidence_excerpt, confidence, status, updated_at) "
                    "VALUES (:id, :snap, 'feature', :claim, '{}'::jsonb, "
                    "'user_assertion', 'manual', :claim, 1.0000, :status, :now)"
                ),
                {"id": fid, "snap": snap_id, "claim": claim, "status": status, "now": now},
            )
    return prod_id, snap_id, fact_ids


async def _seed_project(
    factory,
    tenant_id: UUID,
    *,
    title: str,
    scene: SceneKey = SceneKey.S1_PRODUCT_DIRECT,
    brief_extra: dict | None = None,
    product_id: UUID | None = None,
    snapshot_id: UUID | None = None,
    selected_fact_ids: tuple[UUID, ...] = (),
    updated_at: datetime | None = None,
) -> VideoProject:
    ts = updated_at or datetime.now(UTC)
    if scene is SceneKey.FAST_MODE:
        brief = {"prompt": title, "aspect_ratio": "9:16", "duration_seconds": 15}
    else:
        brief = {
            "product_name": title,
            "selling_points": [title],
            "usage_scene": "日常展示",
            "tone": "简洁",
            "aspect_ratio": "9:16",
            "duration_seconds": 15,
        }
    if brief_extra:
        brief.update(brief_extra)
    bound = product_id is not None and snapshot_id is not None and bool(selected_fact_ids)
    project = VideoProject.create(
        scene=scene,
        title=title,
        brief=brief,
        now=ts,
        product_id=product_id if bound else None,
        fact_snapshot_id=snapshot_id if bound else None,
        fact_binding_mode=FactBindingMode.BOUND if bound else FactBindingMode.EXEMPT,
        selected_fact_ids=selected_fact_ids if bound else (),
        target_duration_seconds=15,
    )
    async with factory() as s, s.begin():
        with tenant_scope(tenant_id):
            await VideoProjectRepository(s, tenant_id=tenant_id).add(project)
            if updated_at is not None:
                await s.execute(
                    text("UPDATE video_projects SET updated_at = :ts WHERE id = :pid"),
                    {"ts": updated_at, "pid": project.id},
                )
    return project


async def test_c01_c04_c06_project_detail_and_summary_fields(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    app, factory, engine, provider = await _setup_committed_app(monkeypatch)
    try:
        tid, _bid, _sub, sid, csrf = await _seed_and_login_tenant(
            app, factory, provider, label="w4f1proj"
        )
        prod_id, snap_id, fact_ids = await _seed_product_with_facts(
            factory, tid, title="恒温随行杯 Pro", claims=[("6 小时保温", "confirmed")]
        )
        bound_proj = await _seed_project(
            factory,
            tid,
            title="标准绑定项目",
            scene=SceneKey.S1_PRODUCT_DIRECT,
            product_id=prod_id,
            snapshot_id=snap_id,
            selected_fact_ids=(fact_ids[0],),
        )
        fast_proj = await _seed_project(
            factory,
            tid,
            title="极速模式项目",
            scene=SceneKey.FAST_MODE,
        )
        skip_gate_proj = await _seed_project(
            factory,
            tid,
            title="跳过脚本闸门项目",
            scene=SceneKey.S1_PRODUCT_DIRECT,
            brief_extra={"skip_script_gate": True},
        )
        async with AsyncClient(transport=ASGITransport(app=app), base_url=HTTPS_ORIGIN) as client:
            client.cookies.set(WEB_SESSION_COOKIE_NAME, sid)

            r_bound = await client.get(f"/api/v1/studio/video-projects/{bound_proj.id}")
            assert r_bound.status_code == 200
            d_bound = r_bound.json()
            assert d_bound["product_id"] == str(prod_id)
            assert d_bound["product_title"] == "恒温随行杯 Pro"
            assert d_bound["fast_mode"] is False
            assert d_bound["is_archived"] is False

            r_fast = await client.get(f"/api/v1/studio/video-projects/{fast_proj.id}")
            assert r_fast.status_code == 200
            d_fast = r_fast.json()
            assert d_fast["product_id"] is None
            assert d_fast["product_title"] is None
            assert d_fast["fast_mode"] is True
            assert d_fast["is_archived"] is False

            r_skip = await client.get(f"/api/v1/studio/video-projects/{skip_gate_proj.id}")
            assert r_skip.status_code == 200
            assert r_skip.json()["fast_mode"] is True

            r_arch = await client.post(
                f"/api/v1/video-projects/{bound_proj.id}/archive",
                headers=_csrf(csrf),
            )
            assert r_arch.status_code == 200
            assert r_arch.json()["is_archived"] is True

            r_list = await client.get(
                "/api/v1/studio/video-projects", params={"include_archived": "true"}
            )
            assert r_list.status_code == 200
            by_id = {item["id"]: item for item in r_list.json()["items"]}
            assert by_id[str(bound_proj.id)]["is_archived"] is True
            assert by_id[str(bound_proj.id)]["fast_mode"] is False
            assert by_id[str(bound_proj.id)]["product_title"] == "恒温随行杯 Pro"
            assert by_id[str(fast_proj.id)]["is_archived"] is False
            assert by_id[str(fast_proj.id)]["fast_mode"] is True
            assert by_id[str(fast_proj.id)]["product_title"] is None

            r_unarch = await client.post(
                f"/api/v1/video-projects/{bound_proj.id}/unarchive",
                headers=_csrf(csrf),
            )
            assert r_unarch.status_code == 200
            assert r_unarch.json()["is_archived"] is False
    finally:
        await engine.dispose()


async def test_c02_shot_output_errors_and_bound_facts(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    app, factory, engine, provider = await _setup_committed_app(monkeypatch)
    try:
        tid, _bid, _sub, sid, _csrf_tok = await _seed_and_login_tenant(
            app, factory, provider, label="w4f1shot"
        )
        prod_id, snap_id, fact_ids = await _seed_product_with_facts(
            factory,
            tid,
            title="双层密封杯",
            claims=[("卖点甲：食品级内胆", "locked"), ("卖点乙：一键开盖", "confirmed")],
        )
        proj = await _seed_project(
            factory,
            tid,
            title="镜头契约测试项目",
            product_id=prod_id,
            snapshot_id=snap_id,
            selected_fact_ids=tuple(fact_ids),
        )
        now = datetime.now(UTC)
        # Intentionally bind in reverse order [f2, f1] to prove order preservation.
        s1_id, s2_id, s3_id = uuid4(), uuid4(), uuid4()
        v1_fail_id, v2_fail_id, v2_pend_id, v3_ok_id = uuid4(), uuid4(), uuid4(), uuid4()
        async with factory() as s, s.begin():
            with tenant_scope(tid):
                shot_repo = VideoShotRepository(s, tenant_id=tid)
                await shot_repo.add_shots(
                    [
                        VideoShot(
                            id=s1_id,
                            project_id=proj.id,
                            position=1,
                            visual_prompt="镜头1",
                            voiceover_text="口播1",
                            caption_text="字幕1",
                            duration_seconds=5,
                            transition_type=TransitionType.NONE,
                            transition_duration_seconds=0.0,
                            bound_fact_ids=(fact_ids[1], fact_ids[0]),
                            status=ShotStatus.FAILED,
                            current_version_id=None,
                            current_version_number=1,
                            invalidated_downstream=False,
                            created_at=now,
                            updated_at=now,
                        ),
                        VideoShot(
                            id=s2_id,
                            project_id=proj.id,
                            position=2,
                            visual_prompt="镜头2",
                            voiceover_text="口播2",
                            caption_text="字幕2",
                            duration_seconds=5,
                            transition_type=TransitionType.NONE,
                            transition_duration_seconds=0.0,
                            bound_fact_ids=(fact_ids[0],),
                            status=ShotStatus.PENDING,
                            current_version_id=None,
                            current_version_number=2,
                            invalidated_downstream=False,
                            created_at=now,
                            updated_at=now,
                        ),
                        VideoShot(
                            id=s3_id,
                            project_id=proj.id,
                            position=3,
                            visual_prompt="镜头3",
                            voiceover_text="口播3",
                            caption_text="字幕3",
                            duration_seconds=5,
                            transition_type=TransitionType.NONE,
                            transition_duration_seconds=0.0,
                            bound_fact_ids=(),
                            status=ShotStatus.SUCCEEDED,
                            current_version_id=None,
                            current_version_number=1,
                            invalidated_downstream=False,
                            created_at=now,
                            updated_at=now,
                        ),
                    ]
                )
                s.add_all(
                    [
                        VideoProjectShotVersionRecord(
                            id=v1_fail_id,
                            shot_id=s1_id,
                            project_id=proj.id,
                            version_number=1,
                            status=ShotStatus.FAILED.value,
                            prompt_snapshot="镜头1",
                            voiceover_snapshot="口播1",
                            caption_snapshot="字幕1",
                            duration_seconds=5,
                            bound_fact_ids_snapshot=[str(fact_ids[1]), str(fact_ids[0])],
                            input_digest="a" * 64,
                            idempotency_key=f"k-{v1_fail_id.hex}",
                            error_code="VIDEO_PROVIDER_RATE_LIMITED",
                            error_detail="tokenhub seedance 429 cny cost=0.99",
                            created_at=now,
                            updated_at=now,
                        ),
                        VideoProjectShotVersionRecord(
                            id=v2_fail_id,
                            shot_id=s2_id,
                            project_id=proj.id,
                            version_number=1,
                            status=ShotStatus.FAILED.value,
                            prompt_snapshot="镜头2",
                            voiceover_snapshot="口播2",
                            caption_snapshot="字幕2",
                            duration_seconds=5,
                            bound_fact_ids_snapshot=[str(fact_ids[0])],
                            input_digest="b" * 64,
                            idempotency_key=f"k-{v2_fail_id.hex}",
                            error_code="UNKNOWN_CUSTOM_SHOT_ERROR",
                            error_detail="tencent pixverse unit_price leak",
                            created_at=now - timedelta(minutes=2),
                            updated_at=now - timedelta(minutes=2),
                        ),
                        VideoProjectShotVersionRecord(
                            id=v2_pend_id,
                            shot_id=s2_id,
                            project_id=proj.id,
                            version_number=2,
                            status=ShotStatus.PENDING.value,
                            prompt_snapshot="镜头2",
                            voiceover_snapshot="口播2",
                            caption_snapshot="字幕2",
                            duration_seconds=5,
                            bound_fact_ids_snapshot=[str(fact_ids[0])],
                            input_digest="c" * 64,
                            idempotency_key=f"k-{v2_pend_id.hex}",
                            error_code=None,
                            error_detail=None,
                            created_at=now,
                            updated_at=now,
                        ),
                        VideoProjectShotVersionRecord(
                            id=v3_ok_id,
                            shot_id=s3_id,
                            project_id=proj.id,
                            version_number=1,
                            status=ShotStatus.SUCCEEDED.value,
                            prompt_snapshot="镜头3",
                            voiceover_snapshot="口播3",
                            caption_snapshot="字幕3",
                            duration_seconds=5,
                            bound_fact_ids_snapshot=[],
                            input_digest="d" * 64,
                            idempotency_key=f"k-{v3_ok_id.hex}",
                            error_code=None,
                            error_detail=None,
                            created_at=now,
                            updated_at=now,
                        ),
                    ]
                )
                await s.flush()
                await s.execute(
                    text("UPDATE video_project_shots SET current_version_id = :vid WHERE id = :sid"),
                    {"vid": v1_fail_id, "sid": s1_id},
                )
                await s.execute(
                    text("UPDATE video_project_shots SET current_version_id = :vid WHERE id = :sid"),
                    {"vid": v2_pend_id, "sid": s2_id},
                )
                await s.execute(
                    text("UPDATE video_project_shots SET current_version_id = :vid WHERE id = :sid"),
                    {"vid": v3_ok_id, "sid": s3_id},
                )

        async with AsyncClient(transport=ASGITransport(app=app), base_url=HTTPS_ORIGIN) as client:
            client.cookies.set(WEB_SESSION_COOKIE_NAME, sid)
            resp = await client.get(f"/api/v1/video-projects/{proj.id}/shots")
            assert resp.status_code == 200
            items = {i["id"]: i for i in resp.json()["items"]}

            shot1 = items[str(s1_id)]
            assert "quality_tier" not in shot1
            assert shot1["latest_error_code"] == "VIDEO_PROVIDER_RATE_LIMITED"
            assert shot1["latest_user_message"]
            assert not _FORBIDDEN_USER_MSG_RE.search(shot1["latest_user_message"])
            assert shot1["bound_facts"] == [
                {"fact_id": str(fact_ids[1]), "claim": "卖点乙：一键开盖", "status": "confirmed"},
                {"fact_id": str(fact_ids[0]), "claim": "卖点甲：食品级内胆", "status": "locked"},
            ]

            shot2 = items[str(s2_id)]
            assert shot2["latest_error_code"] == "UNKNOWN_CUSTOM_SHOT_ERROR"
            assert shot2["latest_user_message"]
            assert not _FORBIDDEN_USER_MSG_RE.search(shot2["latest_user_message"])
            assert shot2["bound_facts"] == [
                {"fact_id": str(fact_ids[0]), "claim": "卖点甲：食品级内胆", "status": "locked"},
            ]

            shot3 = items[str(s3_id)]
            assert shot3["latest_error_code"] is None
            assert shot3["latest_user_message"] is None
            assert shot3["bound_facts"] == []
    finally:
        await engine.dispose()


async def test_c05_product_fact_referenced_projects_capped_and_tenant_isolated(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    app, factory, engine, provider = await _setup_committed_app(monkeypatch)
    try:
        tid_a, _bid_a, _sub_a, sid_a, _csrf_a = await _seed_and_login_tenant(
            app, factory, provider, label="w4f1prodA"
        )
        tid_b, _bid_b, _sub_b, _sid_b, _csrf_b = await _seed_and_login_tenant(
            app, factory, provider, label="w4f1prodB"
        )
        prod_a, snap_a, facts_a = await _seed_product_with_facts(
            factory,
            tid_a,
            title="租户A商品",
            claims=[("核心卖点1", "confirmed"), ("镜头卖点2", "confirmed")],
        )
        base_ts = datetime.now(UTC)
        created_projects: list[VideoProject] = []
        for idx in range(7):
            p = await _seed_project(
                factory,
                tid_a,
                title=f"项目-{idx}",
                product_id=prod_a,
                snapshot_id=snap_a,
                selected_fact_ids=(facts_a[0],),
                updated_at=base_ts - timedelta(minutes=10 - idx),
            )
            created_projects.append(p)

        # Project referencing facts_a[1] only via shot bound_fact_ids (no selected_fact_ids[1]).
        shot_ref_proj = await _seed_project(
            factory,
            tid_a,
            title="镜头级引用项目",
            product_id=prod_a,
            snapshot_id=snap_a,
            selected_fact_ids=(facts_a[0],),
            updated_at=base_ts - timedelta(minutes=20),
        )
        async with factory() as s, s.begin():
            with tenant_scope(tid_a):
                await VideoShotRepository(s, tenant_id=tid_a).add_shot(
                    VideoShot(
                        id=uuid4(),
                        project_id=shot_ref_proj.id,
                        position=1,
                        visual_prompt="镜头引用",
                        voiceover_text="口播",
                        caption_text="字幕",
                        duration_seconds=5,
                        transition_type=TransitionType.NONE,
                        transition_duration_seconds=0.0,
                        bound_fact_ids=(facts_a[1],),
                        status=ShotStatus.PENDING,
                        current_version_id=None,
                        current_version_number=0,
                        invalidated_downstream=False,
                        created_at=base_ts,
                        updated_at=base_ts,
                    )
                )

        # Cross-tenant project in tenant B must never appear in tenant A's counts or list.
        prod_b, snap_b, facts_b = await _seed_product_with_facts(
            factory, tid_b, title="租户B商品", claims=[("B卖点", "confirmed")]
        )
        proj_b = await _seed_project(
            factory,
            tid_b,
            title="租户B绝不可见项目",
            product_id=prod_b,
            snapshot_id=snap_b,
            selected_fact_ids=(facts_b[0],),
            updated_at=base_ts + timedelta(hours=1),
        )
        async with factory() as s, s.begin():
            with tenant_scope(tid_b):
                await VideoShotRepository(s, tenant_id=tid_b).add_shot(
                    VideoShot(
                        id=uuid4(),
                        project_id=proj_b.id,
                        position=1,
                        visual_prompt="B跨租户",
                        voiceover_text="B",
                        caption_text="B",
                        duration_seconds=5,
                        transition_type=TransitionType.NONE,
                        transition_duration_seconds=0.0,
                        bound_fact_ids=(facts_a[0],),
                        status=ShotStatus.PENDING,
                        current_version_id=None,
                        current_version_number=0,
                        invalidated_downstream=False,
                        created_at=base_ts,
                        updated_at=base_ts,
                    )
                )

        async with AsyncClient(transport=ASGITransport(app=app), base_url=HTTPS_ORIGIN) as client:
            client.cookies.set(WEB_SESSION_COOKIE_NAME, sid_a)
            resp = await client.get(f"/api/v1/studio/products/{prod_a}")
            assert resp.status_code == 200
            data = resp.json()
            assert "source_url" not in data
            by_fact = {f["id"]: f for f in data["facts"]}

            f0 = by_fact[str(facts_a[0])]
            assert f0["referenced_project_count"] == 8
            assert len(f0["referenced_projects"]) == 5
            assert [r["project_id"] for r in f0["referenced_projects"]] == [
                str(created_projects[i].id) for i in (6, 5, 4, 3, 2)
            ]
            assert [r["title"] for r in f0["referenced_projects"]] == [
                f"项目-{i}" for i in (6, 5, 4, 3, 2)
            ]
            assert all(r["project_id"] != str(proj_b.id) for r in f0["referenced_projects"])

            f1 = by_fact[str(facts_a[1])]
            assert f1["referenced_project_count"] == 1
            assert f1["referenced_projects"] == [
                {"project_id": str(shot_ref_proj.id), "title": "镜头级引用项目"}
            ]
    finally:
        await engine.dispose()


async def test_c07_media_asset_thumbnail_aspect_ratio_and_project_title(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    app, factory, engine, provider = await _setup_committed_app(monkeypatch)
    try:
        tid, _bid, _sub, sid, _csrf_tok = await _seed_and_login_tenant(
            app, factory, provider, label="w4f1asset"
        )
        proj = await _seed_project(
            factory,
            tid,
            title="资产来源项目 Alpha",
            scene=SceneKey.FAST_MODE,
            brief_extra={"aspect_ratio": "16:9"},
        )
        now = datetime.now(UTC)
        a_proxy_vid = uuid4()
        a_kf = uuid4()
        a_final_vid = uuid4()
        a_audio = uuid4()
        async with factory() as s, s.begin():
            with tenant_scope(tid):
                s.add_all(
                    [
                        MediaAssetRecord(
                            id=a_kf,
                            tenant_id=tid,
                            asset_kind="keyframe_image",
                            source_project_id=proj.id,
                            scene_key=SceneKey.FAST_MODE.value,
                            step_key="keyframe_images",
                            step_revision=1,
                            artifact_index=0,
                            sha256="1" * 64,
                            size_bytes=1234,
                            mime_type="image/png",
                            width=1080,
                            height=1080,
                            object_key=f"{tid}/{proj.id}/kf.png",
                            storage_status="available",
                            title="关键帧图片",
                            tags=[],
                            created_at=now - timedelta(seconds=3),
                            updated_at=now - timedelta(seconds=3),
                        ),
                        MediaAssetRecord(
                            id=a_proxy_vid,
                            tenant_id=tid,
                            asset_kind="video_clip",
                            source_project_id=proj.id,
                            scene_key=SceneKey.FAST_MODE.value,
                            step_key="seedance_clips",
                            step_revision=1,
                            artifact_index=0,
                            sha256="2" * 64,
                            size_bytes=4567,
                            mime_type="video/mp4",
                            duration_seconds=5.0,
                            width=1080,
                            height=1920,
                            object_key=f"{tid}/{proj.id}/clip.mp4",
                            storage_status="available",
                            title="带代理缩略图片段",
                            tags=[],
                            created_at=now - timedelta(seconds=2),
                            updated_at=now - timedelta(seconds=2),
                        ),
                        MediaAssetRecord(
                            id=a_final_vid,
                            tenant_id=tid,
                            asset_kind="final_video",
                            source_project_id=proj.id,
                            scene_key=SceneKey.FAST_MODE.value,
                            step_key="assemble_final",
                            step_revision=1,
                            artifact_index=0,
                            sha256="3" * 64,
                            size_bytes=7890,
                            mime_type="video/mp4",
                            duration_seconds=15.0,
                            width=None,
                            height=None,
                            object_key=f"{tid}/{proj.id}/final.mp4",
                            storage_status="available",
                            title="回退关键帧成片",
                            tags=[],
                            created_at=now - timedelta(seconds=1),
                            updated_at=now - timedelta(seconds=1),
                        ),
                        MediaAssetRecord(
                            id=a_audio,
                            tenant_id=tid,
                            asset_kind="voiceover_audio",
                            source_project_id=proj.id,
                            scene_key=SceneKey.FAST_MODE.value,
                            step_key="tts_audio",
                            step_revision=1,
                            artifact_index=0,
                            sha256="4" * 64,
                            size_bytes=999,
                            mime_type="audio/mpeg",
                            duration_seconds=12.0,
                            width=None,
                            height=None,
                            object_key=f"{tid}/{proj.id}/vo.mp3",
                            storage_status="available",
                            title="旁白音频",
                            tags=[],
                            created_at=now,
                            updated_at=now,
                        ),
                    ]
                )
                await s.flush()
                s.add(
                    AssetRenditionRecord(
                        id=uuid4(),
                        asset_id=a_proxy_vid,
                        rendition_role="proxy_thumbnail",
                        object_key=f"{tid}/{proj.id}/clip_thumb.jpg",
                        sha256="5" * 64,
                        size_bytes=512,
                        mime_type="image/jpeg",
                        storage_status="available",
                        is_primary=False,
                        created_at=now,
                    )
                )

        async with AsyncClient(transport=ASGITransport(app=app), base_url=HTTPS_ORIGIN) as client:
            client.cookies.set(WEB_SESSION_COOKIE_NAME, sid)
            r_list = await client.get("/api/v1/studio/media-assets")
            assert r_list.status_code == 200
            by_id = {item["id"]: item for item in r_list.json()["items"]}

            proxy_item = by_id[str(a_proxy_vid)]
            assert proxy_item["thumbnail_url"] == (
                f"/api/v1/media-assets/{a_proxy_vid}/file?rendition=proxy_thumbnail"
            )
            assert proxy_item["aspect_ratio"] == "9:16"
            assert proxy_item["source_project_title"] == "资产来源项目 Alpha"

            kf_item = by_id[str(a_kf)]
            assert kf_item["thumbnail_url"] == f"/api/v1/media-assets/{a_kf}/file"
            assert kf_item["aspect_ratio"] == "1:1"
            assert kf_item["source_project_title"] == "资产来源项目 Alpha"

            final_item = by_id[str(a_final_vid)]
            assert final_item["thumbnail_url"] == f"/api/v1/media-assets/{a_kf}/file"
            assert final_item["aspect_ratio"] == "16:9"
            assert final_item["source_project_title"] == "资产来源项目 Alpha"

            audio_item = by_id[str(a_audio)]
            assert audio_item["thumbnail_url"] is None
            assert audio_item["aspect_ratio"] is None
            assert audio_item["source_project_title"] == "资产来源项目 Alpha"

            for item in by_id.values():
                turl = item["thumbnail_url"]
                if turl is not None:
                    assert not turl.startswith(("http://", "https://", "cos://", "s3://"))
                    assert turl.startswith("/api/v1/media-assets/")
                    assert turl.endswith(("/file", "/file?rendition=proxy_thumbnail"))

            r_detail = await client.get(f"/api/v1/studio/media-assets/{a_proxy_vid}")
            assert r_detail.status_code == 200
            d = r_detail.json()
            assert d["thumbnail_url"] == (
                f"/api/v1/media-assets/{a_proxy_vid}/file?rendition=proxy_thumbnail"
            )
            assert d["aspect_ratio"] == "9:16"
            assert d["source_project_title"] == "资产来源项目 Alpha"

        # Unauthenticated request to derived thumbnail_url must be rejected (same auth as file_url).
        async with AsyncClient(transport=ASGITransport(app=app), base_url=HTTPS_ORIGIN) as unauth:
            r_unauth = await unauth.get(proxy_item["thumbnail_url"])
            assert r_unauth.status_code == 401
    finally:
        await engine.dispose()
